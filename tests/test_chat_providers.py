import json
from unittest.mock import Mock

import httpx
import pytest

from neon.core.agent import NeonAgent
from neon.core.config import ConfigurationError, Settings, load_settings
from neon.intent.router import IntentRouter
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import LLMRequest, Message, ProviderError, ToolDefinition, ToolExchange, ToolResult
from neon.llm.groq import GroqProvider
from neon.llm.openrouter import OpenRouterProvider
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments, create_tool_registry
from neon.tools.execution import ToolExecutor
from support.providers import OPENROUTER_MODEL, catalog_item

GROQ_MODEL = "qwen/qwen3.8-27b"
TOOLS = (ToolDefinition(name="clock", description="Read a clock.", parameters={"type": "object"}),)
REQUEST = LLMRequest(messages=(Message(role="user", text="Clock, please."),), tools=TOOLS)


def transport(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs
    ))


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


def test_groq_413_reports_only_allowlisted_metadata(monkeypatch):
    seen = []
    events = []

    def handle(request):
        seen.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": GROQ_MODEL}]})
        return httpx.Response(413, json={"error": {
            "type": "invalid_request_error", "code": "request_too_large", "param": "tools",
            "message": "Echoed private prompt and private-groq", "failed_generation": "private output",
        }})

    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="private-groq", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    try:
        with diagnostics.capture(events.append):
            provider.validate_model()
            with pytest.raises(ProviderError, match="payload is too large") as exc:
                provider.generate(REQUEST)
        assert exc.value.category == "invalid_request"
    finally:
        provider.close()
    assert seen == [("GET", "/openai/v1/models"), ("POST", "/openai/v1/chat/completions")]
    validation, generation = [event for event in events if event["event"] == "http_attempt"]
    assert (validation["operation"], validation["http_status"]) == ("validate", 200)
    assert (generation["operation"], generation["http_status"]) == ("generate", 413)
    assert generation["provider_error_code"] == "request_too_large"
    assert generation["provider_error_type"] == "invalid_request_error"
    assert generation["provider_error_param"] == "tools"
    assert generation["payload_bytes"] > 0
    assert all(value not in json.dumps(events) for value in ("private", "Clock, please."))


def test_groq_sends_small_text_and_compact_supported_tool_payloads(monkeypatch):
    schema = {
        "title": "Clock request",
        "type": "object",
        "properties": {"title": {"title": "Title", "type": "string", "description": "Clock label."}},
        "required": ["title"],
        "additionalProperties": False,
    }
    tool = TOOLS[0].model_copy(update={"parameters": schema})
    seen = []
    oversized = None

    def handle(request):
        if oversized is not None and len(request.content) >= oversized:
            return httpx.Response(413, text="Request Entity Too Large")
        payload = json.loads(request.content)
        seen.append(payload)
        assert payload["model"] == GROQ_MODEL
        assert payload["reasoning_effort"] == "none"
        assert payload["max_completion_tokens"] == 1024
        if not payload.get("tools"):
            assert "tool_choice" not in payload and "parallel_tool_calls" not in payload
            message = {"content": "Hello."}
        else:
            assert payload["tool_choice"] == "auto" and payload["parallel_tool_calls"] is True
            wire_schema = payload["tools"][0]["function"]["parameters"]
            assert wire_schema == {
                "type": "object",
                "properties": {"title": {"type": "string", "description": "Clock label."}},
                "required": ["title"],
                "additionalProperties": False,
            }
            message = {"tool_calls": [{
                "type": "function", "id": "call-1",
                "function": {"name": "clock", "arguments": '{"title":"Office"}'},
            }]}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="private-groq", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    try:
        assert provider.generate(REQUEST.model_copy(update={"tools": ()})).text == "Hello."
        request = REQUEST.model_copy(update={"tools": (tool,)})
        uncompact = provider._payload(request)
        uncompact["tools"][0]["function"]["parameters"] = schema
        endpoint = "/openai/v1/chat/completions"
        oversized = len(provider._client.build_request("POST", endpoint, json=uncompact).content)
        assert provider._client.post(endpoint, json=uncompact).status_code == 413
        response = provider.generate(request)
        assert response.tool_calls[0].arguments == {"title": "Office"}
    finally:
        provider.close()
    assert schema["title"] == "Clock request"
    assert len(seen) == 2


@pytest.mark.parametrize(("prompt", "names"), [
    ("Hello, NEON!", ()),
    ("What is my battery percentage?", ("get_battery_status",)),
    ("How much RAM is available?", ("get_memory_usage",)),
    ("Can you handle it?", None),
    ("Check battery status and open Notepad.", None),
])
def test_groq_typed_turn_limits_only_unambiguous_payloads(monkeypatch, prompt, names):
    requests = []

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["model"] == GROQ_MODEL and payload["reasoning_effort"] == "none"
        if len(request.content) > 16_000:
            return httpx.Response(413, text="Request Entity Too Large")
        calls = [{"id": "read", "type": "function", "function": {"name": names[0], "arguments": "{}"}}] if (
            names and len(requests) == 1
        ) else []
        message = {"tool_calls": calls} if calls else {"content": "Done."}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="private-groq", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    observer = Mock()
    intent = IntentRouter(mode="observe", observer=observer)
    intent.scores = Mock(return_value=((), "mocked_observation"))
    intent.route = Mock(wraps=intent.route)
    confirm = Mock(return_value=False)
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(confirm), Mock())
    # Capture tool execution without accessing a real sensor or performing any action.
    executor.execute = Mock(side_effect=lambda call, **_: ToolResult(
        name=call.name, id=call.id, ok=True, value={"percent": 42},
    ))
    agent = NeonAgent(provider, executor=executor, intent_router=intent)
    try:
        if names is None:
            with pytest.raises(ProviderError, match="configured Groq route cannot accept"):
                agent.respond(prompt)
            assert len(requests) == 1
            assert len(requests[0]["tools"]) == 67
            offered = {tool["function"]["name"] for tool in requests[0]["tools"]}
            assert {"get_battery_status", "launch_application", "desktop_plan"} <= offered
        else:
            agent.respond(prompt)
            for payload in requests:
                assert tuple(tool["function"]["name"] for tool in payload.get("tools", ())) == names
                assert payload.get("tool_choice") == ("auto" if names else None)
            if names:
                assert len(requests) == 2
                executor.execute.assert_called_once()
                assert executor.execute.call_args.args[0].name == names[0]
                assert requests[1]["messages"][-1]["tool_call_id"] == "read"
            else:
                assert len(requests) == 1
        if not names:
            executor.execute.assert_not_called()
        confirm.assert_not_called()
        intent.route.assert_called_once()
        assert intent.mode == "observe"
    finally:
        provider.close()


def test_groq_tool_narrowing_and_full_requests_preserve_permissions(monkeypatch):
    sent = []

    def handle(request):
        payload = json.loads(request.content)
        sent.append(payload)
        message = {"content": "Done."} if payload["messages"][-1]["role"] == "tool" else {
            "tool_calls": [{
                "id": "change", "type": "function",
                "function": {"name": "change_test_value", "arguments": "{}"},
            }],
        }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    transport(monkeypatch, handle)
    provider = GroqProvider(Settings(
        LLM_PROVIDER="groq", GROQ_API_KEY="private-groq", GROQ_MODEL=GROQ_MODEL, GROQ_FREE_TIER_CONFIRMED=True,
    ))
    registry = create_tool_registry()
    action = Mock()
    registry.tool("change_test_value", "Change a test value.", NoArguments, category="test",
                  capabilities=frozenset({"system"}),
                  permission=PermissionLevel.CONFIRM)(action)
    confirm = Mock(return_value=False)
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(confirm), Mock()))
    try:
        agent.respond("Hello!")
        assert "tools" not in sent[0]
        confirm.assert_not_called()
        agent.respond("Change the test value and tell me what happened.")
        assert "change_test_value" in {tool["function"]["name"] for tool in sent[1]["tools"]}
        assert len(sent[1]["tools"]) == 68
        assert sent[-1]["messages"][-1]["tool_call_id"] == "change"
        assert "error" in json.loads(sent[-1]["messages"][-1]["content"])
        confirm.assert_called_once()
        action.assert_not_called()
    finally:
        provider.close()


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
