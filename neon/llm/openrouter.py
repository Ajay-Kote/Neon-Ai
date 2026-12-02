"""OpenRouter chat with explicit, zero-priced, tool-capable models."""

from decimal import Decimal, InvalidOperation

from neon.core.config import Settings, canonical_api_key
from neon.llm.base import LLMRequest, LLMResponse, ProviderError
from neon.llm.chat_api import ChatAPIProvider
from neon.llm.request_budget import ProviderPolicy, provider_request


def is_free_model(item: dict) -> bool:
    pricing = item.get("pricing")
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= pricing.keys():
        return False
    try:
        return all(Decimal(str(price)) == 0 for field, price in pricing.items() if field != "discount")
    except InvalidOperation:
        return False


class OpenRouterProvider(ChatAPIProvider):
    name = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1/"
    token_limit_parameter = "max_tokens"

    def __init__(self, settings: Settings) -> None:
        model, key = settings.OPENROUTER_MODEL, canonical_api_key(settings.OPENROUTER_API_KEY)
        if not model or not key:
            raise ProviderError("Set OPENROUTER_API_KEY and OPENROUTER_MODEL to use OpenRouter.", "configuration")
        if not model.endswith(":free") or "/" not in model or model.startswith("openrouter/"):
            raise ProviderError("OpenRouter requires an explicit :free model ID.", "configuration")
        self._endpoint: str | None = None
        super().__init__(model, key, ProviderPolicy.from_settings(settings, default_retries=1),
                         credential_needles=settings.credential_needles())

    def validate_model(self) -> int:
        with provider_request(self._policy):
            return self._validate_model()

    def _validate_model(self) -> int:
        self._endpoint = None
        key_info, retries = self._request("GET", "key")
        account = key_info.get("data")
        if not isinstance(account, dict) or account.get("is_free_tier") is not True:
            raise ProviderError("OpenRouter requires a verified Free-plan key.", "configuration", retry_attempts=retries)
        budget = account.get("effective_budget") or {}
        for remaining in (account.get("limit_remaining"), budget.get("remaining_usd")):
            if isinstance(remaining, (float, int)) and remaining <= 0:
                raise ProviderError("OpenRouter key spending budget is exhausted.", "billing")
        daily = account.get("free_model_daily_requests")
        self.daily_remaining = None
        if daily is not None:
            if not isinstance(daily, dict) or any(type(daily.get(k)) is not int or daily[k] < 0
                                                  for k in ("used", "limit", "remaining")):
                raise ProviderError("OpenRouter returned an invalid account quota.", "configuration")
            self.daily_remaining = max(0, min(daily["remaining"], daily["limit"] - daily["used"]))
            if not self.daily_remaining:
                raise ProviderError("OpenRouter reported no remaining free requests today.", "daily_quota")
        try:
            catalog, catalog_retries = self._request("GET", f"models/{self.model}/endpoints")
        except ProviderError as exc:
            exc.retry_attempts += retries
            raise
        retries += catalog_retries
        data = catalog.get("data")
        data = data if isinstance(data, dict) else {}
        architecture = data.get("architecture")
        architecture = architecture if isinstance(architecture, dict) else {}
        endpoints = []
        if (data.get("id") == self.model and "text" in (architecture.get("input_modalities") or [])
                and "text" in (architecture.get("output_modalities") or [])):
            listed_endpoints = data.get("endpoints")
            for endpoint in (listed_endpoints if isinstance(listed_endpoints, list) else ()):
                if not isinstance(endpoint, dict):
                    continue
                tag = endpoint.get("tag")
                supported = endpoint.get("supported_parameters")
                params = {param for param in supported if isinstance(param, str)} if isinstance(supported, list) else set()
                choices = endpoint.get("supports_tool_choice")
                if isinstance(choices, dict) and any(choices.get(mode) is False for mode in ("auto", "none")):
                    continue
                if (isinstance(tag, str) and tag and {"tools", "tool_choice", "max_tokens"} <= params
                        and endpoint.get("model_id") == self.model and is_free_model(endpoint)):
                    endpoints.append((tag, params, endpoint.get("context_length") or data.get("context_length")))
        if not endpoints:
            raise ProviderError(
                "OpenRouter model is unavailable or lacks verified free text and tool calling.",
                "model_unavailable", retry_attempts=retries,
            )
        self._endpoint, params, self.context_tokens = min(endpoints, key=lambda item: ("parallel_tool_calls" not in item[1], item[0]))
        self.parallel_tools = "parallel_tool_calls" in params
        self.structured_outputs = {"structured_outputs", "response_format"} <= params
        return retries

    def _error(self, status, body, retries, headers=None):
        if status == 413:
            return ProviderError("OpenRouter rejected the serialized payload (HTTP 413).", "request_size",
                                 retry_attempts=retries)
        return super()._error(status, body, retries, headers)

    def generate(self, request: LLMRequest) -> LLMResponse:
        with provider_request(self._policy, continuation=bool(request.tool_exchanges)):
            if not request.tool_exchanges and self._endpoint is None:
                self.validate_model()
            response = super().generate(request)
            if response.tool_calls:
                response.provider_state["route"] = self._route_for(request)
            return response

    def generate_stream(self, request, on_text) -> LLMResponse:
        with provider_request(self._policy, continuation=bool(request.tool_exchanges)):
            if not request.tool_exchanges and self._endpoint is None:
                self.validate_model()
            return super().generate_stream(request, on_text)

    def _route_for(self, request: LLMRequest) -> str:
        if request.tool_exchanges:
            route = request.tool_exchanges[0].response.provider_state.get("route")
        else:
            route = self._endpoint
        if not isinstance(route, str) or not route:
            raise ProviderError("OpenRouter tool continuation has no verified upstream route.")
        return route

    def _options(self, request: LLMRequest) -> dict:
        return {"provider": {
            "allow_fallbacks": False,
            "require_parameters": True,
            "max_price": {"prompt": 0, "completion": 0, "request": 0},
            "only": [self._route_for(request)],
        }}
