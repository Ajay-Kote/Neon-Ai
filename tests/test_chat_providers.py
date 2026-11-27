import json

import httpx
import pytest

from neon.core.config import ConfigurationError, Settings, load_settings
from neon.llm.base import LLMRequest, Message, ProviderError, ToolDefinition, ToolExchange, ToolResult
from neon.llm.groq import GroqProvider
from neon.llm.openrouter import OpenRouterProvider

GROQ_MODEL = "qwen/qwen3.8-27b"
OPENROUTER_MODEL = "google/gemma-4-31b-it:free"
TOOLS = (ToolDefinition(name="clock", description="Read a clock.", parameters={"type": "object"}),)
REQUEST = LLMRequest(messages=(Message(role="user", text="Clock, please."),), tools=TOOLS)


def transport(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs
    ))


def catalog_item(**updates):
    endpoint = {
        "model_id": OPENROUTER_MODEL,
        "tag": "google-ai-studio",
        "pricing": {"prompt": "0", "completion": "0", "request": "0"},
        "supported_parameters": ["tools", "tool_choice", "max_tokens"],
    }
    return {
        "id": OPENROUTER_MODEL,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "endpoints": [endpoint | updates],
    }


def test_optional_config_is_secret_and_defaults_are_safe(tmp_path, monkeypatch):
    from neon.core.config import ENV_FIELDS

    for field in ENV_FIELDS:
        monkeypatch.delenv(field, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "GEMINI_API_KEY=g-key\nGEMINI_MODEL=gemini-example\n"
        f"GROQ_API_KEY=private-groq\nGROQ_MODEL={GROQ_MODEL}\n"
        f"OPENROUTER_API_KEY=private-router\nOPENROUTER_MODEL={OPENROUTER_MODEL}\n",
        encoding="utf-8",
    )
    settings = load_settings(env)
    assert settings.GROQ_MODEL == GROQ_MODEL and settings.OPENROUTER_MODEL == OPENROUTER_MODEL
    assert not settings.LLM_FALLBACK_ENABLED and not settings.LLM_ALLOW_PAID_MODELS
    assert all(secret not in settings.model_dump_json() for secret in ("private-groq", "private-router"))
    monkeypatch.setenv("LLM_ALLOW_PAID_MODELS", "true")
    with pytest.raises(ConfigurationError, match="Paid-model routing is disabled"):
        load_settings(env)


@pytest.mark.parametrize(("adapter", "model", "provider_name", "credential"), [
    (GroqProvider, GROQ_MODEL, "Groq", "private-groq"),
    (OpenRouterProvider, OPENROUTER_MODEL, "OpenRouter", "private-openrouter"),
])
def test_native_tool_round_trip_through_http_transport(monkeypatch, adapter, model, provider_name, credential):
    sent = []
    raw_calls = [
        {"type": "function", "id": f"call-{i}", "function": {"name": "clock", "arguments": "{}"}}
        for i in range(2)
    ]

    def handle(request):
        assert request.headers["Authorization"] == f"Bearer {credential}"
        if request.method == "GET":
            if request.url.path.endswith("/key"):
                return httpx.Response(200, json={"data": {"is_free_tier": True}})
            data = catalog_item() if adapter is OpenRouterProvider else [{"id": model}]
            return httpx.Response(200, json={"data": data})
        payload = json.loads(request.content)
        sent.append(payload)
        if len(sent) == 1:
            message = {"tool_calls": raw_calls}
            if adapter is OpenRouterProvider:
                message["reasoning_details"] = [{"type": "reasoning.encrypted", "data": "opaque"}]
        else:
            message = {"content": "Done."}
        return httpx.Response(200, json={
            "choices": [{"message": message}], "provider": "Google",
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
        })

    transport(monkeypatch, handle)
    settings = Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="private-groq", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
        OPENROUTER_API_KEY="private-openrouter", OPENROUTER_MODEL=OPENROUTER_MODEL,
    )
    provider = adapter(settings)
    try:
        provider.validate_model()
        request = REQUEST.model_copy(update={"system_instruction": "Be concise."})
        response = provider.generate(request)
        assert [call.id for call in response.tool_calls] == ["call-0", "call-1"]
        assert response.usage.total_tokens == 12
        assert "provider_state" not in response.model_dump()
        exchange = ToolExchange(response=response, results=(
            ToolResult(id="call-0", name="clock", ok=True, value={"hour": 4}),
            ToolResult(id="call-1", name="clock", ok=False, error="Denied."),
        ))
        result = provider.generate(request.model_copy(update={
            "tool_exchanges": (exchange,), "allow_tool_calls": False,
        }))
        assert result.text == "Done."
        assert sent[0]["model"] == model
        assert sent[0]["messages"][0]["role"] == "system"
        assert sent[0].get("parallel_tool_calls") is (True if adapter is GroqProvider else None)
        assert sent[1]["tool_choice"] == "none"
        assert sent[1]["messages"][2]["tool_calls"] == raw_calls
        assert sent[1]["messages"][3]["tool_call_id"] == "call-0"
        assert json.loads(sent[1]["messages"][3]["content"]) == {"output": {"hour": 4}}
        assert json.loads(sent[1]["messages"][4]["content"]) == {"error": "Denied."}
        assert credential not in json.dumps(sent)
        if provider_name == "OpenRouter":
            assert sent[0]["provider"]["only"] == sent[1]["provider"]["only"] == ["google-ai-studio"]
            assert not sent[1]["provider"]["allow_fallbacks"]
            assert sent[1]["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
            assert sent[1]["messages"][2]["reasoning_details"][0]["data"] == "opaque"
    finally:
        provider.close()


@pytest.mark.parametrize("model", ["openrouter/auto", "openrouter/free", "google/gemma-4-31b-it"])
def test_openrouter_rejects_paid_and_unrestricted_routes(model):
    with pytest.raises(ProviderError, match="explicit :free"):
        OpenRouterProvider(Settings(
            LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="secret", OPENROUTER_MODEL=model,
        ))


@pytest.mark.parametrize("metadata", [
    {"pricing": {"prompt": "0", "completion": "1"}},
    {"supported_parameters": []},
    {"supports_tool_choice": {"none": False, "auto": True}},
])
def test_openrouter_enforces_free_tool_capabilities_before_generation(monkeypatch, metadata):
    def handle(request):
        assert request.method == "GET"
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"is_free_tier": True}})
        return httpx.Response(200, json={"data": catalog_item(**metadata)})

    transport(monkeypatch, handle)
    provider = OpenRouterProvider(Settings(
        LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="secret", OPENROUTER_MODEL=OPENROUTER_MODEL,
    ))
    try:
        with pytest.raises(ProviderError, match="verified free text and tool calling"):
            provider.generate(REQUEST)
    finally:
        provider.close()


def test_groq_requires_free_account_confirmation():
    with pytest.raises(ProviderError, match="Free plan"):
        GroqProvider(Settings(LLM_PROVIDER="groq", GROQ_API_KEY="secret", GROQ_MODEL=GROQ_MODEL))


def test_openrouter_rejects_a_key_outside_the_free_plan(monkeypatch):
    def handle(request):
        assert request.method == "GET" and request.url.path.endswith("/key")
        return httpx.Response(200, json={"data": {"is_free_tier": False, "label": "sensitive"}})

    transport(monkeypatch, handle)
    provider = OpenRouterProvider(Settings(
        LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="secret", OPENROUTER_MODEL=OPENROUTER_MODEL,
    ))
    try:
        with pytest.raises(ProviderError, match="verified Free-plan key") as exc:
            provider.generate(REQUEST)
        assert "sensitive" not in str(exc.value)
    finally:
        provider.close()


def test_chat_api_recognizes_moderation_on_an_otherwise_retryable_status(monkeypatch):
    def handle(_request):
        return httpx.Response(429, json={"error": {
            "code": "content_policy_violation", "message": "sensitive prompt",
        }})

    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="secret", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    try:
        with pytest.raises(ProviderError) as exc:
            provider.generate(REQUEST)
        assert exc.value.category == "safety"
        assert "sensitive prompt" not in str(exc.value)
    finally:
        provider.close()


@pytest.mark.parametrize(("status", "category", "expected_calls"), [
    (401, "authentication", 1), (429, "rate_limit", 1), (503, "transient", 2),
])
def test_http_errors_are_categorized_bounded_and_sanitized(monkeypatch, status, category, expected_calls):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "private payload"}})

    monkeypatch.setattr("neon.llm.chat_api.sleep", lambda _duration: None)
    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="secret", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    try:
        with pytest.raises(ProviderError) as exc:
            provider.generate(REQUEST)
        assert exc.value.category == category and exc.value.retry_attempts == expected_calls - 1
        assert len(calls) == expected_calls
        assert "private payload" not in str(exc.value) and "secret" not in str(exc.value)
    finally:
        provider.close()
