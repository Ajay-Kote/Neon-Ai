"""Google Gemini adapter for the provider-independent LLM interface."""

import json
from collections.abc import Callable
from contextlib import closing
from math import ceil
from time import perf_counter, sleep
from typing import TypeVar

import httpx
from google import genai
from google.genai import errors, types

from neon.core.config import Settings, canonical_api_key, valid_api_key
from neon.llm.base import ErrorCategory, LLMProvider, LLMRequest, LLMResponse, ProviderError, ToolCall
from neon.llm.error_details import retry_delay, seconds
from neon.llm.quota import account_http_dispatch, charge_generation
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.request_budget import ProviderPolicy, check_http_response, provider_request, set_http_timeout
from neon.llm.token_usage import gemini_usage, merge_usage
from neon.llm.voice_budget import transport_failure, voice_budget
from neon.utils.timing import measure, note

T = TypeVar("T")
RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}
MIN_SERVER_TIMEOUT_SECONDS = 10
AUTH_REASONS = {"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED"}
SAFETY_ERROR_REASONS = {"CONTENT_POLICY_VIOLATION", "PROHIBITED_CONTENT", "SAFETY_BLOCK"}
QUOTA_REASONS = {"QUOTA_EXCEEDED", "QUOTA_EXHAUSTED", "INSUFFICIENT_QUOTA"}
UNSUPPORTED_REASONS = {"TOOLS_NOT_SUPPORTED", "UNSUPPORTED_RESPONSE_FORMAT", "UNSUPPORTED_CAPABILITY"}
SAFETY_FINISH_REASONS = {
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
}


class ModelUnavailable(ProviderError):
    """The configured model cannot be used for content generation."""

    def __init__(self, message: str, *, retry_attempts: int = 0) -> None:
        super().__init__(message, "model_unavailable", retry_attempts=retry_attempts)

class GeminiProvider(LLMProvider):
    _diagnostic_model = None
    accounts_generation_attempts = True

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        key = canonical_api_key(settings.GEMINI_API_KEY)
        if not key or not settings.GEMINI_MODEL:
            raise ProviderError("Set GEMINI_API_KEY and GEMINI_MODEL for Gemini.", "configuration")
        if not valid_api_key(key):
            raise ProviderError("GEMINI_API_KEY contains invalid characters.", "configuration")
        self.model = settings.GEMINI_MODEL
        self._policy = ProviderPolicy.from_settings(settings)
        self._credential_needles = settings.credential_needles()
        self._diagnostic_model = "(redacted)" if any(
            secret in self.model for secret in self._credential_needles
        ) else self.model
        try:
            self._http = httpx.Client(
                transport=transport, event_hooks={"request": [self._set_timeout, account_http_dispatch, diagnostics.on_request],
                                                  "response": [diagnostics.on_response, check_http_response]},
            )
        except (OSError, ValueError, httpx.HTTPError):
            raise ProviderError("Could not initialize the Gemini transport. Check network configuration.", "configuration") from None
        try:
            self._client = genai.Client(
                vertexai=False,
                api_key=key,
                http_options=types.HttpOptions(
                    timeout=int(self._policy.attempt_seconds * 1000),
                    headers=({"X-Server-Timeout": str(MIN_SERVER_TIMEOUT_SECONDS)}
                             if self._policy.attempt_seconds < MIN_SERVER_TIMEOUT_SECONDS else None),
                    retry_options=types.HttpRetryOptions(attempts=1),
                    httpx_client=self._http,
                ),
            )
        except (OSError, ValueError, httpx.HTTPError):
            self._http.close()
            raise ProviderError(
                "Could not initialize the Gemini client. Check your configuration.", "configuration"
            ) from None

    def close(self) -> None:
        try:
            self._client.close()
        finally:
            self._http.close()

    @staticmethod
    def _set_timeout(request):
        set_http_timeout(request)
        if "neon_attempt_deadline" in request.extensions:
            read = request.extensions["timeout"]["read"]
            request.headers["X-Server-Timeout"] = str(max(MIN_SERVER_TIMEOUT_SECONDS, ceil(read)))

    def _call(self, operation: Callable[[], T], *, phase: str) -> tuple[T, int]:
        with provider_request(self._policy) as budget:
            return self._call_budgeted(operation, phase, budget)

    def _call_budgeted(self, operation, phase, budget):
        for attempt in range(self._policy.retries + 1):
            delay = None
            with diagnostics.observe_attempt(
                "gemini", (self._diagnostic_model or self.model), phase, attempt + 1,
                budget.timeout(),
            ) as observed:
                try:
                    result = operation()
                    budget.check()
                    if isinstance(result, types.GenerateContentResponse):
                        diagnostics.observe_token_usage(gemini_usage(result.usage_metadata))
                    observed["outcome"] = "ok"
                    return result, attempt
                except errors.APIError as exc:
                    code = exc.code
                    observed["sdk_status"] = code
                    note("Gemini attempt failure", f"HTTP {code}", failed=True)
                    failure, minimum_rejected = self._api_failure(exc, attempt)
                    category, message, delay = failure.category, str(failure), failure.retry_after
                    retryable = code in RETRYABLE_STATUSES and category in {
                        "rate_limit", "timeout", "transient", "overload",
                    }
                    note("Gemini failure category", category.replace("_", " "), failed=True)
                    if minimum_rejected:
                        observed["error_detail"] = "server_deadline_below_minimum"
                        note("Gemini rejected parameter", "X-Server-Timeout below server minimum", failed=True)
                    if isinstance(failure, ModelUnavailable):
                        observed.update(outcome="failed", error_category=category, retry_decision="stop")
                        raise failure from None
                except httpx.TimeoutException as exc:
                    observed["transport_failure"] = transport_failure(exc)
                    diagnostics.observe_transport_error(exc)
                    note("Gemini attempt failure", transport_failure(exc), failed=True)
                    retryable = True
                    category, message = "timeout", "Gemini request timed out. Try again later."
                except httpx.TransportError as exc:
                    observed["transport_failure"] = transport_failure(exc)
                    diagnostics.observe_transport_error(exc)
                    note("Gemini attempt failure", transport_failure(exc), failed=True)
                    retryable = True
                    message = "Could not reach Gemini. Check your internet connection and try again."
                    category = "network"
                except ProviderError as exc:
                    observed.update(outcome="failed", error_category=exc.category, retry_decision="stop")
                    raise
                except (httpx.HTTPError, ValueError):
                    observed.update(outcome="failed", error_category="invalid_response", retry_decision="stop")
                    note("Gemini attempt failure", "invalid response", failed=True)
                    raise ProviderError(
                        "Gemini returned an invalid response.", "invalid_response", retry_attempts=attempt
                    ) from None
                if delay is not None:
                    note("Gemini retry-after", seconds=delay)
                pause, reason = budget.retry(category, delay, attempt, permitted=retryable, limit=self._policy.retries)
                observed.update(outcome="failed", error_category=category, retry_decision=reason,
                                retry_after_seconds=delay, retry_delay_seconds=pause if reason == "retry" else None)
                if pause is None:
                    raise ProviderError(message, category, retry_attempts=attempt, retry_after=delay)
            with measure("Gemini retry backoff", f"retry {attempt + 1} · scheduled {pause:g} s"):
                budget.wait(pause, sleep)
        raise AssertionError("Retry loop exited unexpectedly.")

    @staticmethod
    def _api_failure(exc: errors.APIError, attempt: int) -> tuple[ProviderError, bool]:
        code = exc.code
        body = exc.details if isinstance(exc.details, dict) else {}
        raw = body.get("error", body)
        error = raw if isinstance(raw, dict) else {}
        raw_details = error.get("details")
        details = [item for item in raw_details if isinstance(item, dict)] if isinstance(raw_details, list) else []
        reasons = {detail["reason"] for detail in details if isinstance(detail.get("reason"), str)}
        if reasons & SAFETY_ERROR_REASONS:
            return ProviderError("Gemini restricted this response.", "safety", retry_attempts=attempt), False
        if code in {401, 403} or reasons & AUTH_REASONS:
            return ProviderError("Gemini denied access. Check your API key and project permissions.",
                                 "authentication", retry_attempts=attempt), False
        if code == 404:
            return ModelUnavailable("The configured Gemini model is unavailable.", retry_attempts=attempt), False

        delay = retry_delay(getattr(exc.response, "headers", {})) if code in RETRYABLE_STATUSES else None
        for detail in details:
            duration = detail.get("retryDelay")
            if (detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo"
                    and isinstance(duration, str) and duration.endswith("s")):
                hint = seconds(duration[:-1])
                if hint is not None:
                    delay = max(delay or 0, hint)

        minimum_rejected = False
        if code == 429:
            category: ErrorCategory = "rate_limit"
            message = "Gemini rate or quota limit reached. Check the project quota before retrying."
            for detail in details:
                violations = detail.get("violations")
                for violation in violations if isinstance(violations, list) else ():
                    quota_id = violation.get("quotaId") if isinstance(violation, dict) else None
                    if isinstance(quota_id, str) and "perday" in quota_id.casefold().replace("_", ""):
                        category = "daily_quota"
                        message = "Gemini exhausted the daily quota. Wait for the project quota to reset."
            if category != "daily_quota" and reasons & QUOTA_REASONS:
                category, message = "quota", "Gemini exhausted the project quota. Wait for it to reset."
        elif code == 402:
            category, message = "billing", "Gemini reported a billing restriction. Check the project plan."
        elif code in {408, 504}:
            category, message = "timeout", "Gemini request timed out. Try again later."
        elif code == 503:
            category, message = "overload", "Gemini is temporarily overloaded. Try again later."
        elif code in RETRYABLE_STATUSES:
            category, message = "transient", "Gemini is temporarily unavailable. Try again later."
        else:
            category = "invalid_request" if code in {400, 413, 422} else "request"
            message = f"Gemini rejected the request (HTTP {code}). Check the model and request settings."
            if code in {400, 422} and reasons & UNSUPPORTED_REASONS:
                category = "unsupported_capability"
            detail = error.get("message")
            if code == 400 and isinstance(detail, str):
                detail = detail.casefold()
                minimum_rejected = "manually set deadline" in detail and "minimum allowed deadline" in detail
                if minimum_rejected:
                    message = "Gemini rejected X-Server-Timeout because the server deadline was too short."
        return ProviderError(message, category, retry_attempts=attempt, retry_after=delay), minimum_rejected

    @staticmethod
    def _supports_generation(model: types.Model) -> bool:
        return "generateContent" in (model.supported_actions or [])

    def _model_error(self, retries: int) -> ModelUnavailable:
        message = "The configured Gemini model is unavailable or does not support content generation."
        try:
            models, catalog_retries = self._call(lambda: list(self._client.models.list()), phase="model_catalog")
        except ProviderError as exc:
            if exc.category in {"authentication", "billing", "safety"}:
                raise
            return ModelUnavailable(
                f"{message} Gemini's model catalog could not be retrieved.",
                retry_attempts=retries + exc.retry_attempts,
            )
        retries += catalog_retries
        alternatives = sorted({
            model.name.removeprefix("models/")
            for model in models
            if model.name
            and model.name.removeprefix("models/").startswith("gemini-")
            and self._supports_generation(model)
            and not any(secret in model.name for secret in self._credential_needles)
            and not any(
                marker in model.name for marker in ("image", "tts", "audio", "live", "robotics")
            )
        })
        if alternatives:
            suggestions = ", ".join(alternatives[:5])
            return ModelUnavailable(
                f"{message} Set GEMINI_MODEL to an available model such as {suggestions}.", retry_attempts=retries
            )
        return ModelUnavailable(
            f"{message} No suitable alternatives were listed for this API key.", retry_attempts=retries
        )

    def validate_model(self) -> int:
        with provider_request(self._policy):
            return self._validate_model()

    def _validate_model(self) -> int:
        budget = voice_budget.get()

        def get_model():
            if budget is None:
                return self._client.models.get(model=self.model)
            with measure("Provider API request", f"Gemini model validation / {self._diagnostic_model or self.model}"):
                return self._client.models.get(
                    model=self.model, config=types.GetModelConfig(http_options=self._voice_http_options()),
                )

        try:
            model, retries = self._call(get_model, phase="validate")
        except ModelUnavailable as exc:
            if budget is not None:
                raise
            raise self._model_error(exc.retry_attempts) from None
        self.input_tokens_limit = getattr(model, "input_token_limit", None)
        returned_name = getattr(model, "name", None)
        if isinstance(returned_name, str) and returned_name.removeprefix("models/") != self.model.removeprefix("models/"):
            raise ModelUnavailable("Gemini returned a different model ID.", retry_attempts=retries)
        if not self._supports_generation(model):
            if budget is not None:
                raise ModelUnavailable("The configured Gemini model does not support content generation.", retry_attempts=retries)
            raise self._model_error(retries)
        return retries

    @staticmethod
    def _voice_http_options() -> types.HttpOptions:
        budget = voice_budget.get()
        assert budget is not None
        milliseconds = max(1, int(budget.timeout() * 1000))
        note("Gemini attempt timeout", seconds=milliseconds / 1000)
        # The SDK also converts timeout to X-Server-Timeout unless supplied explicitly.
        # Gemini requires at least ten seconds for that server header.
        server_seconds = max(MIN_SERVER_TIMEOUT_SECONDS, ceil(milliseconds / 1000))
        return types.HttpOptions(
            timeout=milliseconds, headers={"X-Server-Timeout": str(server_seconds)},
            retry_options=types.HttpRetryOptions(attempts=1),
        )

    def _generation_inputs(self, request: LLMRequest):
        contents = [
            types.Content(
                role="user" if message.role == "user" else "model",
                parts=[types.Part(text=message.text)],
            )
            for message in request.messages
        ]
        for exchange in request.tool_exchanges:
            model_content = exchange.response.provider_state
            if not isinstance(model_content, types.Content) or not exchange.is_paired():
                raise ProviderError("Gemini tool continuation is missing its original model content or paired results.")
            contents.extend((
                model_content,
                types.Content(role="user", parts=[
                    types.Part(function_response=types.FunctionResponse(
                        id=result.id,
                        name=result.name,
                        response=result.provider_payload(compact=request.compact_tool_results),
                    ))
                    for result in exchange.results
                ]),
            ))
        tools = [
            types.FunctionDeclaration(
                name=tool.name, description=tool.description, parameters_json_schema=tool.parameters
            )
            for tool in request.tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system_instruction,
            tools=[types.Tool(function_declarations=tools)] if tools else None,
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="NONE"),
            ) if tools and not request.allow_tool_calls else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            response_mime_type="application/json" if request.response_schema is not None else None,
            response_json_schema=request.response_schema,
            max_output_tokens=request.output_token_limit,
        )
        return contents, config

    def generate(self, request: LLMRequest) -> LLMResponse:
        with provider_request(self._policy, continuation=bool(request.tool_exchanges)), diagnostics.capture(None, request=request):
            return self._diagnose_generation(request, lambda: self._generate(request), "generate")

    def _diagnose_generation(self, request, operation, phase):
        if diagnostics.sink.get() is None:
            return operation()
        fields = {"provider": "gemini", "model": self._diagnostic_model or self.model, "turn_id": request.turn_id,
                  "operation": phase}
        started = perf_counter()
        diagnostics.emit("request_shape", **fields, **diagnostics.request_sizes(request),
                         mode="voice" if voice_budget.get() is not None else "typed")
        try:
            result = operation()
        except ProviderError as exc:
            diagnostics.emit("request_outcome", **fields, outcome="failed", error_category=exc.category,
                             duration_ms=round((perf_counter() - started) * 1000, 2))
            raise
        diagnostics.emit("request_outcome", **fields, outcome="ok",
                         token_usage=result.usage.model_dump() if result.usage else None,
                         duration_ms=round((perf_counter() - started) * 1000, 2))
        return result

    def _generate(self, request: LLMRequest) -> LLMResponse:
        contents, config = self._generation_inputs(request)
        budget = voice_budget.get()

        def generate():
            attempt_config = config
            if budget is not None:
                attempt_config = config.model_copy(update={"http_options": self._voice_http_options()})
            with measure("Model request", f"Gemini / {self._diagnostic_model or self.model}"):
                return self._client.models.generate_content(model=self.model, contents=contents, config=attempt_config)

        try:
            response, retries = self._call(generate, phase="generate")
        except ModelUnavailable as exc:
            if budget is not None or charge_generation.get() is not None:
                raise
            raise self._model_error(exc.retry_attempts) from None
        return self._normalize(response, structured=request.response_schema is not None, retries=retries)

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        if request.tools or request.tool_exchanges or request.response_schema is not None:
            return self.generate(request)
        with provider_request(self._policy) as budget, diagnostics.capture(None, request=request):
            with diagnostics.observe_attempt(
                "gemini", (self._diagnostic_model or self.model), "stream", 1,
                budget.timeout(),
            ) as observed:
                try:
                    result = self._diagnose_generation(request, lambda: self._generate_stream(request, on_text), "stream")
                except ProviderError as exc:
                    observed.update(outcome="failed", error_category=exc.category, retry_decision="stream_no_retry",
                                    retry_after_seconds=exc.retry_after)
                    raise
                observed["outcome"] = "ok"
                return result

    def _generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        contents, config = self._generation_inputs(request)
        budget = voice_budget.get()
        if budget is not None:
            config = config.model_copy(update={"http_options": self._voice_http_options()})
        parts: list[str] = []
        length = 0
        usage = None
        terminal = False
        started = perf_counter()
        try:
            with measure("Model request", f"Gemini / {self._diagnostic_model or self.model} · stream"), closing(
                self._client.models.generate_content_stream(model=self.model, contents=contents, config=config)
            ) as chunks:
                for chunk in chunks:
                    if budget is not None:
                        budget.check()
                    snapshot = gemini_usage(chunk.usage_metadata)
                    usage = merge_usage(usage, snapshot)
                    diagnostics.observe_token_usage(snapshot)
                    block = chunk.prompt_feedback.block_reason if chunk.prompt_feedback else None
                    if block and block != "BLOCKED_REASON_UNSPECIFIED":
                        raise ProviderError("Gemini restricted this response.", "safety")
                    if not chunk.candidates:
                        continue
                    candidate = chunk.candidates[0]
                    if candidate.finish_reason in SAFETY_FINISH_REASONS:
                        raise ProviderError("Gemini restricted this response.", "safety")
                    if candidate.finish_reason:
                        if candidate.finish_reason not in ("STOP", "MAX_TOKENS"):
                            raise ProviderError("Gemini returned an incomplete stream.", "invalid_response")
                        terminal = True
                    for part in (candidate.content.parts or ()) if candidate.content else ():
                        if part.function_call is not None:
                            raise ProviderError("Gemini returned a tool call in a text-only stream.", "invalid_response")
                        if part.text and not part.thought:
                            if not parts:
                                diagnostics.observe_first_text()
                                note("LLM provider first text delta", "Gemini", seconds=perf_counter() - started)
                            length += len(part.text)
                            if length > 64 * 1024:
                                raise ProviderError("Gemini stream exceeded the response limit.", "invalid_response")
                            parts.append(part.text)
                            on_text(part.text)
                    if terminal:
                        break
        except errors.APIError as exc:
            failure, _ = self._api_failure(exc, 0)
            raise failure from None
        except httpx.TimeoutException as exc:
            diagnostics.observe_transport_error(exc)
            note("Gemini attempt failure", transport_failure(exc), failed=True)
            raise ProviderError("Gemini streaming request timed out.", "timeout") from None
        except httpx.TransportError as exc:
            diagnostics.observe_transport_error(exc)
            raise ProviderError("Gemini streaming connection failed.", "network") from None
        except (TypeError, ValueError):
            raise ProviderError("Gemini returned an invalid stream.", "invalid_response") from None
        text = "".join(parts)
        if not terminal:
            raise ProviderError("Gemini stream ended before completion.", "network")
        if not text.strip():
            raise ProviderError("Gemini stream ended without a complete answer.", "invalid_response")
        if budget is not None:
            budget.check()
        return LLMResponse(text=text, usage=usage)

    @staticmethod
    def _normalize(response: types.GenerateContentResponse, structured: bool, retries: int = 0) -> LLMResponse:
        candidate = response.candidates[0] if response.candidates else None
        block_reason = response.prompt_feedback.block_reason if response.prompt_feedback else None
        if (block_reason and block_reason != "BLOCKED_REASON_UNSPECIFIED") or (
            candidate and candidate.finish_reason in SAFETY_FINISH_REASONS
        ):
            raise ProviderError(
                "Gemini restricted this response.", "safety", retry_attempts=retries
            )
        parts = candidate.content.parts if candidate and candidate.content else None
        if candidate and candidate.finish_reason == "MALFORMED_FUNCTION_CALL":
            raise ProviderError(
                "Gemini returned malformed tool calls.", "invalid_response", retry_attempts=retries,
            )
        text = "".join(part.text for part in parts or [] if part.text and not part.thought)
        native_calls = [part.function_call for part in parts or [] if part.function_call is not None]
        if (native_calls and candidate.finish_reason not in (None, "STOP")
                or any(not call.name or not call.name.strip() for call in native_calls)):
            raise ProviderError(
                "Gemini returned malformed tool calls.", "invalid_response", retry_attempts=retries,
            )
        def protobuf_numbers(value):
            # Gemini function arguments can come from protobuf Struct, whose
            # number representation is double even for JSON integer fields.
            if isinstance(value, dict):
                return {key: protobuf_numbers(item) for key, item in value.items()}
            if isinstance(value, list):
                return [protobuf_numbers(item) for item in value]
            if type(value) is float and value.is_integer():
                return int(value)
            return value

        calls = tuple(ToolCall(name=call.name, arguments=protobuf_numbers(call.args or {}), id=call.id)
                      for call in native_calls)
        if not text.strip() and not calls:
            raise ProviderError(
                "Gemini returned no usable response. Try rephrasing your message.",
                "invalid_response", retry_attempts=retries,
            )
        try:
            data = json.loads(text) if structured and text else None
        except ValueError:
            raise ProviderError(
                "Gemini returned invalid JSON for the requested structured response.",
                "invalid_response", retry_attempts=retries,
            ) from None
        return LLMResponse(
            text=text, tool_calls=calls, structured_data=data,
            provider_state=candidate.content if calls else None,
            retry_attempts=retries,
            usage=gemini_usage(response.usage_metadata),
        )
