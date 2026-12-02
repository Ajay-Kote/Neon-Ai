"""Shared transport and native tool protocol for OpenAI-compatible chat APIs."""

import json
from collections.abc import Callable
from time import perf_counter, sleep
from typing import Any

import httpx
from neon.core.config import valid_api_key
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import ErrorCategory, LLMProvider, LLMRequest, LLMResponse, ProviderError, ToolCall, ToolDefinition
from neon.llm.error_details import retry_delay
from neon.llm.quota import account_http_dispatch
from neon.llm.request_budget import ProviderPolicy, check_http_response, provider_request, set_http_timeout
from neon.llm.token_usage import chat_usage, merge_usage
from neon.llm.voice_budget import transport_failure, voice_budget
from neon.utils.timing import measure, note

POLICY_CODES = {
    "content_filter", "content_policy_violation", "moderation", "moderation_blocked", "safety", "refusal",
}
QUOTA_CODES = {"insufficient_quota", "quota_exceeded", "quota_exhausted"}
UNSUPPORTED_CODES = {"tools_not_supported", "unsupported_response_format", "unsupported_capability"}


def _unique_arguments(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON argument keys.")
    return result


def _invalid_number(_value: str) -> None:
    raise ValueError("Non-finite JSON argument.")


def _choice_refused(choice: dict) -> bool:
    message = choice.get("message")
    finish = choice.get("finish_reason")
    native_finish = choice.get("native_finish_reason")
    return (
        (isinstance(message, dict) and bool(message.get("refusal")))
        or (isinstance(finish, str) and finish.lower() in POLICY_CODES)
        or (isinstance(native_finish, str) and native_finish.upper() in {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT"})
    )


class ChatAPIProvider(LLMProvider):
    accounts_generation_attempts = True
    name: str
    base_url: str
    parallel_tools: bool = False
    structured_outputs: bool = False
    token_limit_parameter = "max_completion_tokens"

    def __init__(self, model: str, key: str, policy: ProviderPolicy, *, credential_needles: tuple[str, ...]) -> None:
        if not valid_api_key(key):
            raise ProviderError(f"The {self.name} API key contains invalid characters.", "configuration")
        self.model = model
        self._policy = policy
        self._diagnostic_model = "(redacted)" if any(secret in model for secret in credential_needles) else model
        try:
            self._client = httpx.Client(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {key}"},
                timeout=httpx.Timeout(policy.attempt_seconds, connect=policy.connect_seconds),
                follow_redirects=False,
                event_hooks={"request": [set_http_timeout, account_http_dispatch, diagnostics.on_request],
                             "response": [diagnostics.on_response, check_http_response]},
            )
        except (ValueError, OSError):
            raise ProviderError(f"Could not initialize {self.name}.", "configuration") from None

    def close(self) -> None:
        self._client.close()

    def _error(self, status: int, body: object, retries: int, headers: httpx.Headers | None = None) -> ProviderError:
        headers = headers if headers is not None else httpx.Headers()
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {}
        metadata = error.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        moderated = bool(metadata.get("reasons"))
        source = metadata.get("limit_source") if self.name == "OpenRouter" else None
        codes = {str(error.get(key, "")).lower() for key in ("code", "type")}
        delay = retry_delay(headers, metadata) if status in {402, 408, 429, 500, 502, 503, 504, 529} else None
        if moderated or codes & POLICY_CODES:
            category: ErrorCategory = "safety"
            message = "restricted this response"
        elif status in {401, 403}:
            category, message = "authentication", "denied access"
        elif status == 402 and source == "openrouter_in_flight_budget":
            category, message = "personal_rate_limit", "account is at its in-flight budget limit; wait before trying again"
        elif status == 402:
            category, message = "billing", "reported a billing restriction; check the account or key limits"
        elif status == 404 or error.get("code") in ("model_not_found", "model_decommissioned"):
            category, message = "model_unavailable", "could not serve the configured model"
        elif status == 429 and source == "upstream_provider_shared_pool":
            category, message = "upstream_rate_limit", "hit a shared upstream rate limit; try later or use another free model"
        elif status == 429 and (
            source in ("openrouter_free_tier_per_day", "openrouter_free_tier_daily")
            or (self.name == "Groq" and headers.get("x-ratelimit-remaining-requests") == "0")
        ):
            category, message = "daily_quota", "exhausted the daily request quota; wait for it to reset"
        elif status == 429 and source == "openrouter_free_tier_per_minute":
            category, message = "personal_rate_limit", "hit the account request rate limit; wait before retrying"
        elif status == 429 and codes & QUOTA_CODES:
            category, message = "quota", "exhausted the account quota; wait for it to reset"
        elif status == 429:
            category, message = "rate_limit", "rate or quota limit reached; the provider gave no specific cause"
        elif status in {408, 504}:
            category, message = "timeout", "request timed out; try again later"
        elif status == 529 or (status in {500, 503} and error.get("code") == "overloaded"):
            category, message = "overload", "is temporarily overloaded; try again later"
        elif status in {500, 502, 503}:
            category, message = "transient", "is temporarily unavailable"
        elif status in {400, 422} and codes & UNSUPPORTED_CODES:
            category, message = "unsupported_capability", "does not support a capability required by this request"
        elif status in {400, 413, 422}:
            category, message = "invalid_request", "rejected the request; check the model and request settings"
        else:
            category, message = "request", "rejected the request; check the model and request settings"
        return ProviderError(f"{self.name} {message}.", category, retry_attempts=retries, retry_after=delay)

    def _request(self, method: str, path: str, **kwargs: Any) -> tuple[dict, int]:
        with provider_request(self._policy) as budget:
            return self._request_budgeted(method, path, budget, **kwargs)

    def _request_budgeted(self, method, path, budget, **kwargs):
        voice = voice_budget.get()
        for attempt in range(self._policy.retries + 1):
            timeout = budget.timeout()
            if voice is not None:
                note(f"{self.name} attempt timeout", seconds=timeout)
            with diagnostics.observe_attempt(
                self.name.lower(), getattr(self, "_diagnostic_model", None) or getattr(self, "model", None),
                "generate" if path == "chat/completions" else "validate", attempt + 1,
                timeout,
            ) as observed:
                try:
                    stage = "Model request" if path == "chat/completions" else "Provider API request"
                    with measure(stage, f"{self.name} / {getattr(self, 'model', None) or 'unknown'} · attempt {attempt + 1}"):
                        response = self._client.request(method, path, **kwargs)
                    budget.check()
                    if not response.is_success:
                        note("HTTP response status", str(response.status_code), failed=True)
                    try:
                        data = response.json()
                    except ValueError:
                        data = None
                    if isinstance(data, dict) and path == "chat/completions":
                        diagnostics.observe_token_usage(chat_usage(data.get("usage")))
                    if not response.is_success or (isinstance(data, dict) and data.get("error")):
                        status = response.status_code
                        if response.is_success:
                            error = data["error"]
                            code = error.get("code") if isinstance(error, dict) else None
                            status = code if isinstance(code, int) else 400
                        failure = self._error(status, data, attempt, response.headers)
                    elif isinstance(data, dict):
                        choices = data.get("choices")
                        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                        if _choice_refused(choice):
                            failure = ProviderError(
                                f"{self.name} restricted this response.", "safety", retry_attempts=attempt,
                            )
                        elif error := choice.get("error"):
                            code = error.get("code") if isinstance(error, dict) else None
                            failure = self._error(
                                code if isinstance(code, int) else 400, {"error": error}, attempt, response.headers,
                            )
                        else:
                            observed["outcome"] = "ok"
                            return data, attempt
                    else:
                        failure = ProviderError(
                            f"{self.name} returned invalid JSON.", "invalid_response", retry_attempts=attempt
                        )
                except httpx.TimeoutException as exc:
                    observed["transport_failure"] = transport_failure(exc)
                    diagnostics.observe_transport_error(exc)
                    if voice is not None:
                        note("Attempt transport failure", transport_failure(exc), failed=True)
                    failure = ProviderError(f"{self.name} request timed out.", "timeout", retry_attempts=attempt)
                except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.ProxyError) as exc:
                    diagnostics.observe_transport_error(exc)
                    observed["transport_failure"] = transport_failure(exc)
                    failure = ProviderError(
                        f"Could not reach {self.name}.", "network", retry_attempts=attempt
                    )
                except ProviderError as exc:
                    observed.update(outcome="failed", error_category=exc.category, retry_decision="stop")
                    raise
                except (httpx.HTTPError, ValueError):
                    observed.update(outcome="failed", error_category="request", retry_decision="stop")
                    raise ProviderError(
                        f"{self.name} could not submit the request.", "request", retry_attempts=attempt
                    ) from None
                if voice is not None:
                    note("Attempt failure category", failure.category, failed=True)
                    if failure.retry_after is not None:
                        note("Provider retry-after", seconds=failure.retry_after)
                permitted = failure.category in {"network", "transient", "overload", "timeout"} or (
                    failure.category in {"rate_limit", "personal_rate_limit", "upstream_rate_limit"}
                    and failure.retry_after is not None
                )
                pause, reason = budget.retry(failure.category, failure.retry_after, attempt,
                                             permitted=permitted, limit=self._policy.retries)
                observed.update(outcome="failed", error_category=failure.category,
                                retry_decision=reason, retry_after_seconds=failure.retry_after, retry_delay_seconds=pause)
                if pause is None:
                    raise failure
            with measure("Provider retry backoff", f"retry {attempt + 1} · scheduled {pause:g} s"):
                budget.wait(pause, sleep)
        raise AssertionError("Chat API retry loop exited unexpectedly.")

    def _options(self, request: LLMRequest) -> dict:
        return {}

    def _tool_definition(self, tool: ToolDefinition) -> dict:
        return {"type": "function", "function": tool.model_dump()}

    def _payload(self, request: LLMRequest) -> dict:
        messages = [{"role": message.role, "content": message.text} for message in request.messages]
        if request.system_instruction:
            messages.insert(0, {"role": "system", "content": request.system_instruction})
        for exchange in request.tool_exchanges:
            state = exchange.response.provider_state
            if not isinstance(state, dict) or state.get("owner") is not self or not exchange.is_paired():
                raise ProviderError(f"{self.name} tool continuation has incompatible state.")
            messages.append(state["message"])
            messages.extend({
                "role": "tool",
                "tool_call_id": result.id,
                "content": json.dumps(
                    result.provider_payload(compact=request.compact_tool_results),
                    ensure_ascii=False, allow_nan=False,
                    separators=(",", ":") if request.compact_tool_results else None,
                ),
            } for result in exchange.results)

        payload = {"model": self.model, "messages": messages, self.token_limit_parameter: request.output_token_limit or 1024}
        if request.tools:
            payload.update(
                tools=[self._tool_definition(tool) for tool in request.tools],
                tool_choice="auto" if request.allow_tool_calls else "none",
            )
            if self.parallel_tools:
                payload["parallel_tool_calls"] = request.allow_tool_calls
        if request.response_schema is not None:
            if not self.structured_outputs:
                raise ProviderError(f"{self.name} model does not advertise structured outputs.", "unsupported_capability")
            payload["response_format"] = {
                "type": "json_schema", "json_schema": {"name": "neon_response", "schema": request.response_schema},
            }
        payload.update(self._options(request))
        return payload

    def request_size(self, request, *, streaming=False):
        payload = self._payload(request)
        if streaming and not (request.tools or request.tool_exchanges or request.response_schema is not None):
            payload["stream"] = True
        wire = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        size = len(wire.encode())
        non_ascii = sum(len(char.encode()) for char in wire if not char.isascii())
        return size, (size + 3 * non_ascii + 3) // 4 + payload[self.token_limit_parameter]

    def generate(self, request: LLMRequest) -> LLMResponse:
        with (provider_request(self._policy, continuation=bool(request.tool_exchanges)) as budget,
              diagnostics.capture(None, request=request)):
            payload = self._payload(request)
            data, retries = self._request("POST", "chat/completions", json=payload)
            result = self._normalize(data, request.response_schema is not None, retries)
            budget.check()
            return result

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        if request.tools or request.tool_exchanges or request.response_schema is not None:
            return self.generate(request)
        with provider_request(self._policy) as budget, diagnostics.capture(None, request=request), diagnostics.observe_attempt(
            self.name.lower(), getattr(self, "_diagnostic_model", None) or getattr(self, "model", None), "stream", 1,
            budget.timeout(),
        ) as observed:
            try:
                result = self._generate_stream(request, on_text)
                budget.check()
            except ProviderError as exc:
                observed.update(outcome="failed", error_category=exc.category, retry_decision="stream_no_retry")
                raise
            observed["outcome"] = "ok"
            return result

    def _generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        budget = voice_budget.get()
        options = {"timeout": httpx.Timeout(budget.timeout())} if budget is not None else {}
        parts = []
        length = 0
        finished = None
        usage = None
        started = perf_counter()
        try:
            payload = {**self._payload(request), "stream": True}
            with measure("Model request", f"{self.name} / {self.model} · stream"), self._client.stream(
                "POST", "chat/completions", json=payload, **options,
            ) as response:
                if not response.is_success:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if len(body) + len(chunk) > 64 * 1024:
                            break
                        body.extend(chunk)
                    try:
                        error = json.loads(body)
                    except (ValueError, RecursionError):
                        error = {}
                    raise self._error(response.status_code, error, 0, response.headers)
                for data in self._stream_events(response):
                    if budget is not None:
                        budget.check()
                    if data == b"[DONE]":
                        break
                    chunk = json.loads(data)
                    snapshot = chat_usage(chunk.get("usage"))
                    usage = merge_usage(usage, snapshot)
                    diagnostics.observe_token_usage(snapshot)
                    if chunk.get("error"):
                        error = chunk["error"]
                        code = error.get("code") if isinstance(error, dict) else None
                        raise self._error(code if isinstance(code, int) else 500, chunk, 0)
                    choices = chunk.get("choices") or ()
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    if delta.get("refusal") or _choice_refused(choice):
                        raise ProviderError(f"{self.name} restricted this response.", "safety")
                    if delta.get("tool_calls") or delta.get("function_call") or choice.get("error"):
                        raise ValueError
                    if reason := choice.get("finish_reason"):
                        if reason not in ("stop", "length"):
                            raise ValueError
                        finished = reason
                    if text := delta.get("content"):
                        if not isinstance(text, str):
                            raise ValueError
                        length += len(text)
                        if length > 64 * 1024:
                            raise ValueError
                        if not parts:
                            diagnostics.observe_first_text()
                            note("LLM provider first text delta", self.name, seconds=perf_counter() - started)
                        parts.append(text)
                        on_text(text)
        except httpx.TimeoutException:
            raise ProviderError(f"{self.name} streaming request timed out.", "timeout") from None
        except httpx.HTTPError:
            raise ProviderError(f"{self.name} streaming connection failed.", "network") from None
        except (ValueError, AttributeError, TypeError, KeyError, IndexError, RecursionError):
            raise ProviderError(f"{self.name} returned an invalid text stream.", "invalid_response") from None
        if finished is None:
            raise ProviderError(f"{self.name} stream ended before completion.", "network")
        result = self._normalize({
            "choices": [{"message": {"content": "".join(parts)}, "finish_reason": finished}],
        }, False, 0)
        return result.model_copy(update={"usage": usage})

    @staticmethod
    def _stream_events(response):
        pending = b""
        data: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            lines = (pending + chunk).split(b"\n")
            pending = lines.pop()
            for line in lines:
                if len(line) > 64 * 1024:
                    raise ValueError
                line = line.rstrip(b"\r")
                if not line:
                    if data:
                        yield b"\n".join(data)
                        data, size = [], 0
                elif line.startswith(b"data:"):
                    value = line[5:].lstrip(b" ")
                    size += len(value) + 1
                    if size > 64 * 1024:
                        raise ValueError
                    data.append(value)
            if len(pending) > 64 * 1024:
                raise ValueError

    def _normalize(self, data: dict, structured: bool, retries: int) -> LLMResponse:
        try:
            choice = data["choices"][0]
            message = choice.get("message") or {}
            if _choice_refused(choice):
                raise ProviderError(f"{self.name} restricted this response.", "safety", retry_attempts=retries)
            if choice.get("error"):
                error = choice["error"]
                code = error.get("code") if isinstance(error, dict) else None
                raise self._error(code if isinstance(code, int) else 400, {"error": error}, retries)
            text = message.get("content")
            text = "" if text is None else text
            if not isinstance(text, str):
                raise ValueError
            raw_calls = message.get("tool_calls")
            raw_calls = [] if raw_calls is None else raw_calls
            finish = choice.get("finish_reason")
            if (not isinstance(raw_calls, list) or finish == "error"
                    or raw_calls and finish not in (None, "tool_calls", "stop")):
                raise ValueError
            calls = []
            for call in raw_calls:
                function = call["function"]
                if (call.get("type") != "function" or not isinstance(call.get("id"), str) or not call["id"].strip()
                        or not isinstance(function.get("name"), str) or not function["name"].strip()):
                    raise ValueError
                calls.append(ToolCall(
                    id=call["id"], name=function["name"],
                    arguments=json.loads(function["arguments"], object_pairs_hook=_unique_arguments,
                                         parse_constant=_invalid_number),
                ))
            if not text.strip() and not calls:
                raise ValueError
            metadata = chat_usage(data.get("usage"))
            state = None
            if calls:
                assistant = {"role": "assistant", "content": text or None, "tool_calls": raw_calls}
                if "reasoning_details" in message:
                    assistant["reasoning_details"] = message["reasoning_details"]
                state = {"owner": self, "message": assistant}
            return LLMResponse(
                text=text, tool_calls=tuple(calls), structured_data=json.loads(text) if structured and text else None,
                usage=metadata, provider_state=state, retry_attempts=retries,
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ProviderError(
                f"{self.name} returned an unusable chat response.", "invalid_response", retry_attempts=retries
            ) from None
