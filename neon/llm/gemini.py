"""Google Gemini adapter for the provider-independent LLM interface."""

import json
from collections.abc import Callable
from time import sleep
from typing import TypeVar

import httpx
from google import genai
from google.genai import errors, types

from neon.core.config import Settings
from neon.llm.base import ErrorCategory, LLMProvider, LLMRequest, LLMResponse, ProviderError, TokenUsage, ToolCall
from neon.llm.error_details import retry_delay, seconds

T = TypeVar("T")
RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}
AUTH_REASONS = {"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED"}
SAFETY_ERROR_REASONS = {"CONTENT_POLICY_VIOLATION", "PROHIBITED_CONTENT", "SAFETY_BLOCK"}
SAFETY_FINISH_REASONS = {
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
}


class ModelUnavailable(ProviderError):
    """The configured model cannot be used for content generation."""

    def __init__(self, message: str, *, retry_attempts: int = 0) -> None:
        super().__init__(message, "model_unavailable", retry_attempts=retry_attempts)

class GeminiProvider(LLMProvider):
    def __init__(self, settings: Settings) -> None:
        if settings.GEMINI_API_KEY is None or not settings.GEMINI_MODEL:
            raise ProviderError("Set GEMINI_API_KEY and GEMINI_MODEL for Gemini.")
        self.model = settings.GEMINI_MODEL
        try:
            self._http = httpx.Client()
        except (OSError, ValueError, httpx.HTTPError):
            raise ProviderError("Could not initialize the Gemini transport. Check network configuration.") from None
        try:
            self._client = genai.Client(
                vertexai=False,
                api_key=settings.GEMINI_API_KEY.get_secret_value(),
                http_options=types.HttpOptions(
                    timeout=20_000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                    httpx_client=self._http,
                ),
            )
        except (OSError, ValueError, httpx.HTTPError):
            self._http.close()
            raise ProviderError(
                "Could not initialize the Gemini client. Check your configuration."
            ) from None

    def close(self) -> None:
        try:
            self._client.close()
        finally:
            self._http.close()

    def _call(self, operation: Callable[[], T]) -> tuple[T, int]:
        for attempt in range(3):
            delay = None
            try:
                return operation(), attempt
            except errors.APIError as exc:
                code = exc.code
                body = exc.details if isinstance(exc.details, dict) else {}
                error = body.get("error", body)
                details = error.get("details") if isinstance(error, dict) else None
                details = [item for item in details if isinstance(item, dict)] if isinstance(details, list) else []
                reasons = {
                    detail["reason"]
                    for detail in details if isinstance(detail.get("reason"), str)
                }
                if reasons & SAFETY_ERROR_REASONS:
                    raise ProviderError(
                        "Gemini restricted this response.", "safety", retry_attempts=attempt
                    ) from None
                if code in {401, 403} or reasons & AUTH_REASONS:
                    raise ProviderError(
                        "Gemini denied access. Check your API key and project permissions.",
                        "authentication", retry_attempts=attempt,
                    ) from None
                if code == 404:
                    raise ModelUnavailable(
                        "The configured Gemini model is unavailable.", retry_attempts=attempt
                    ) from None
                retryable = code in RETRYABLE_STATUSES
                category: ErrorCategory = "request"
                if retryable:
                    delay = retry_delay(getattr(exc.response, "headers", {}))
                    for detail in details:
                        duration = detail.get("retryDelay")
                        if detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo" and isinstance(duration, str) and duration.endswith("s"):
                            hint = seconds(duration[:-1])
                            if hint is not None:
                                delay = max(delay or 0, hint)
                if code == 429:
                    category = "rate_limit"
                    message = "Gemini rate or quota limit reached. Check the project quota before retrying."
                    for detail in details:
                        violations = detail.get("violations")
                        for violation in violations if isinstance(violations, list) else ():
                            quota_id = violation.get("quotaId") if isinstance(violation, dict) else None
                            if isinstance(quota_id, str) and "perday" in quota_id.lower().replace("_", ""):
                                category = "daily_quota"
                                message = "Gemini exhausted the daily quota. Wait for the project quota to reset."
                    if category == "daily_quota":
                        retryable = False
                elif code == 402:
                    category, message = "billing", "Gemini reported a billing restriction. Check the project plan."
                elif code in {408, 504}:
                    category, message = "timeout", "Gemini request timed out. Try again later."
                elif code == 503:
                    category, message = "overload", "Gemini is temporarily overloaded. Try again later."
                elif retryable:
                    message = "Gemini is temporarily unavailable. Try again later."
                    category = "transient"
                else:
                    message = f"Gemini rejected the request (HTTP {code}). Check the model and request settings."
                    if code in {400, 413, 422}:
                        category = "invalid_request"
            except httpx.TimeoutException:
                retryable = True
                category, message = "timeout", "Gemini request timed out. Try again later."
            except httpx.TransportError:
                retryable = True
                message = "Could not reach Gemini. Check your internet connection and try again."
                category = "network"
            except (httpx.HTTPError, ValueError):
                raise ProviderError(
                    "Gemini returned an invalid response.", "invalid_response", retry_attempts=attempt
                ) from None
            if not retryable or attempt == 2 or delay is not None:
                raise ProviderError(message, category, retry_attempts=attempt, retry_after=delay)
            sleep(0.5 * 2**attempt)
        raise AssertionError("Retry loop exited unexpectedly.")

    @staticmethod
    def _supports_generation(model: types.Model) -> bool:
        return "generateContent" in (model.supported_actions or [])

    def _model_error(self, retries: int) -> ModelUnavailable:
        message = "The configured Gemini model is unavailable or does not support content generation."
        try:
            models, catalog_retries = self._call(lambda: list(self._client.models.list()))
        except ProviderError as exc:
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
        try:
            model, retries = self._call(lambda: self._client.models.get(model=self.model))
        except ModelUnavailable as exc:
            raise self._model_error(exc.retry_attempts) from None
        if not self._supports_generation(model):
            raise self._model_error(retries)
        return retries

    def generate(self, request: LLMRequest) -> LLMResponse:
        contents = [
            types.Content(
                role="user" if message.role == "user" else "model",
                parts=[types.Part(text=message.text)],
            )
            for message in request.messages
        ]
        for exchange in request.tool_exchanges:
            model_content = exchange.response.provider_state
            if not isinstance(model_content, types.Content):
                raise ProviderError("Gemini tool continuation is missing its original model content.")
            contents.extend((
                model_content,
                types.Content(role="user", parts=[
                    types.Part(function_response=types.FunctionResponse(
                        id=result.id,
                        name=result.name,
                        response={"output": result.value} if result.ok else {"error": result.error},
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
        )
        try:
            response, retries = self._call(lambda: self._client.models.generate_content(
                model=self.model, contents=contents, config=config
            ))
        except ModelUnavailable as exc:
            raise self._model_error(exc.retry_attempts) from None
        return self._normalize(response, structured=request.response_schema is not None, retries=retries)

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
        if any(not call.name or not call.name.strip() for call in native_calls):
            raise ProviderError(
                "Gemini returned malformed tool calls.", "invalid_response", retry_attempts=retries,
            )
        calls = tuple(ToolCall(name=call.name, arguments=call.args or {}, id=call.id) for call in native_calls)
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
        usage = response.usage_metadata
        return LLMResponse(
            text=text, tool_calls=calls, structured_data=data,
            provider_state=candidate.content if calls else None,
            retry_attempts=retries,
            usage=TokenUsage(
                input_tokens=usage.prompt_token_count,
                output_tokens=usage.candidates_token_count,
                total_tokens=usage.total_token_count,
            ) if usage else None,
        )
