"""GroqCloud chat completions restricted to documented Free-plan models."""

from neon.core.config import Settings, canonical_api_key
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import LLMRequest, ProviderError, ToolDefinition
from neon.llm.chat_api import ChatAPIProvider
from neon.llm.request_budget import ProviderPolicy

# Model availability is checked against the account's catalog. The API catalog
# does not expose billing plan or tool support, so use the documented capacities.
FREE_TOOL_MODELS = {
    "qwen/qwen3.8-27b": (True, True),
    "openai/gpt-oss-20b": (False, True),
    "openai/gpt-oss-120b": (False, True),
}
ERROR_CODES = frozenset({
    "context_length_exceeded", "invalid_request_error", "model_decommissioned", "model_not_found",
    "payload_too_large", "request_too_large", "rate_limit_exceeded", "tool_use_failed",
})
ERROR_TYPES = frozenset({"invalid_request_error", "authentication_error", "rate_limit_error", "server_error"})
ERROR_PARAMETERS = frozenset({
    "messages", "tools", "tool_choice", "parallel_tool_calls", "model", "max_completion_tokens",
    "reasoning_effort", "reasoning_format", "response_format",
})


def _compact_schema(schema):
    """Remove JSON Schema titles while retaining field names, values and constraints."""
    if not isinstance(schema, dict):
        return schema
    result = {key: value for key, value in schema.items() if key != "title"}
    for key in ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas"):
        if isinstance(value := result.get(key), dict):
            result[key] = {name: _compact_schema(child) for name, child in value.items()}
    for key in ("anyOf", "allOf", "oneOf", "prefixItems"):
        if isinstance(value := result.get(key), list):
            result[key] = [_compact_schema(child) for child in value]
    for key in ("items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames"):
        if isinstance(result.get(key), dict):
            result[key] = _compact_schema(result[key])
    return result


class GroqProvider(ChatAPIProvider):
    name = "Groq"
    base_url = "https://api.groq.com/openai/v1/"

    def __init__(self, settings: Settings) -> None:
        model, key = settings.GROQ_MODEL, canonical_api_key(settings.GROQ_API_KEY)
        if not model or not key:
            raise ProviderError("Set GROQ_API_KEY and GROQ_MODEL to use Groq.", "configuration")
        if not settings.GROQ_FREE_TIER_CONFIRMED:
            raise ProviderError("Confirm the Groq organization's Free plan before using Groq.", "configuration")
        if model not in FREE_TOOL_MODELS:
            raise ProviderError("Groq model is outside NEON's documented Free-plan tool models.", "model_unavailable")
        self.context_tokens = 131042 if model == "qwen/qwen3.8-27b" else None
        self.parallel_tools, self.structured_outputs = FREE_TOOL_MODELS[model]
        super().__init__(model, key, ProviderPolicy.from_settings(settings, default_retries=1),
                         credential_needles=settings.credential_needles())

    def validate_model(self) -> int:
        catalog, retries = self._request("GET", "models")
        items = catalog.get("data")
        if not any(
            isinstance(item, dict) and item.get("id") == self.model and item.get("active") is not False
            for item in (items if isinstance(items, list) else ())
        ):
            raise ProviderError(
                "The configured Groq model is unavailable for this account.", "model_unavailable",
                retry_attempts=retries,
            )
        return retries

    def _options(self, request: LLMRequest) -> dict:
        if self.model == "qwen/qwen3.8-27b":
            return {"reasoning_effort": "none"}
        return {}

    def _tool_definition(self, tool: ToolDefinition) -> dict:
        definition = super()._tool_definition(tool)
        if self.model == "qwen/qwen3.8-27b":
            definition["function"]["parameters"] = _compact_schema(tool.parameters)
        return definition

    def _error(self, status, body, retries, headers=None) -> ProviderError:
        error = body.get("error") if isinstance(body, dict) else None
        detail = {"provider_error_status": status}
        if isinstance(error, dict):
            for key, allowed in (("code", ERROR_CODES), ("type", ERROR_TYPES), ("param", ERROR_PARAMETERS)):
                value = error.get(key)
                if isinstance(value, str) and value in allowed:
                    detail[f"provider_error_{key}"] = value
        diagnostics.observe_error_details(**detail)
        failure = super()._error(status, body, retries, headers)
        if status == 413 and failure.category == "invalid_request":
            return ProviderError("The configured Groq route cannot accept this request because "
                                 "the payload is too large (HTTP 413).",
                                 failure.category, retry_attempts=retries)
        return failure
