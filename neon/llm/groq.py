"""GroqCloud chat completions restricted to documented Free-plan models."""

from neon.core.config import Settings
from neon.llm.base import LLMRequest, ProviderError
from neon.llm.chat_api import ChatAPIProvider

# Model availability is checked against the account's catalog. The API catalog
# does not expose billing plan or tool support, so use the documented capacities.
FREE_TOOL_MODELS = {
    "qwen/qwen3.8-27b": (True, True),
    "openai/gpt-oss-20b": (False, True),
    "openai/gpt-oss-120b": (False, True),
}


class GroqProvider(ChatAPIProvider):
    name = "Groq"
    base_url = "https://api.groq.com/openai/v1/"

    def __init__(self, settings: Settings) -> None:
        model, key = settings.GROQ_MODEL, settings.GROQ_API_KEY
        if not model or key is None or not key.get_secret_value().strip():
            raise ProviderError("Set GROQ_API_KEY and GROQ_MODEL to use Groq.", "configuration")
        if not settings.GROQ_FREE_TIER_CONFIRMED:
            raise ProviderError("Confirm the Groq organization's Free plan before using Groq.", "configuration")
        if model not in FREE_TOOL_MODELS:
            raise ProviderError("Groq model is outside NEON's documented Free-plan tool models.", "model_unavailable")
        self.parallel_tools, self.structured_outputs = FREE_TOOL_MODELS[model]
        super().__init__(model, key)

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
