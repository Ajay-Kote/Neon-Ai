import json
from unittest.mock import Mock

import pytest

import main
from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, TokenUsage, ToolCall
from neon.llm.router import COOLDOWN_SECONDS, LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.utils.provider_audit import ProviderAudit

SETTINGS = {
    "GEMINI_API_KEY": "private-gemini-api-key", "GEMINI_MODEL": "gemini-example",
    "GROQ_API_KEY": "private-groq-api-key", "GROQ_MODEL": "qwen/qwen3.8-27b", "GROQ_FREE_TIER_CONFIRMED": True,
    "OPENROUTER_API_KEY": "private-openrouter-api-key", "OPENROUTER_MODEL": "google/gemma-4-31b-it:free",
}
REQUEST = LLMRequest(messages=(Message(role="user", text="private conversation"),))


def setup_router(*, audit=None, **updates):
    settings = Settings(**(SETTINGS | updates))
    router = LLMRouter()
    providers = {name: Mock(model=getattr(settings, f"{name.upper()}_MODEL")) for name in (
        "gemini", "groq", "openrouter",
    )}
    factories = {}
    for name, provider in providers.items():
        provider.validate_model.return_value = None
        provider.generate.return_value = LLMResponse(text=f"From {name}", usage=TokenUsage(total_tokens=5))
        factories[name] = Mock(return_value=provider)
        router.register(name, factories[name])
    return router.create(settings, routed=True, audit=audit), providers, factories


def test_optional_providers_do_not_block_startup():
    routed, providers, factories = setup_router(GROQ_API_KEY=None, OPENROUTER_API_KEY=None)
    routed.validate_model()
    assert [item.status for item in routed.providers()] == [
        "ready", "Set GROQ_API_KEY.", "Set OPENROUTER_API_KEY.",
    ]
    assert routed.generate(REQUEST).provider_name == "gemini"
    providers["gemini"].generate.assert_called_once_with(REQUEST)
    factories["groq"].assert_not_called()
    factories["openrouter"].assert_not_called()


def test_manual_switch_preserves_only_normalized_text_and_validates_first():
    routed, providers, _ = setup_router()
    providers["gemini"].generate.return_value = LLMResponse(text="Remembered.", provider_state={"private": True})
    agent = NeonAgent(routed)
    agent.respond("Mera naam Maya hai.")
    routed.switch("groq")
    agent.respond("What's my name?")
    sent = providers["groq"].generate.call_args.args[0]
    assert [message.text for message in sent.messages] == ["Mera naam Maya hai.", "Remembered.", "What's my name?"]
    assert sent.tool_exchanges == ()
    providers["openrouter"].validate_model.side_effect = ProviderError("Unavailable.", "model_unavailable")
    with pytest.raises(ProviderError):
        routed.switch("openrouter")
    assert routed.active_name == "groq"


def test_rate_limit_switches_with_cooldown_and_safe_audit(monkeypatch, tmp_path):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("neon.llm.router.monotonic", clock)
    path = tmp_path / "requests.jsonl"
    routed, providers, _ = setup_router(LLM_FALLBACK_ENABLED=True, audit=ProviderAudit(path))
    providers["gemini"].generate.side_effect = ProviderError("Private provider payload.", "rate_limit", retry_attempts=2)
    response = routed.generate(REQUEST)
    assert response.provider_name == routed.active_name == "groq"
    assert routed.providers()[0].status == "cooldown"
    providers["groq"].generate.assert_called_once_with(REQUEST)
    clock.return_value += COOLDOWN_SECONDS + 1
    assert routed.providers()[0].status != "cooldown"
    log = path.read_text(encoding="utf-8")
    assert "private" not in log.lower()
    events = [json.loads(line) for line in log.splitlines()]
    failure = next(event for event in events if event["outcome"] == "failed")
    assert failure["retry_attempts"] == 2 and failure["error_category"] == "rate_limit"
    assert any(event["event"] == "fallback" and event["from_provider"] == "gemini" for event in events)
    assert events[-1]["token_usage"]["total_tokens"] == 5


@pytest.mark.parametrize(("enabled", "category"), [(False, "rate_limit"), (True, "safety"), (True, "authentication")])
def test_ineligible_failures_never_fall_back(enabled, category):
    routed, providers, factories = setup_router(LLM_FALLBACK_ENABLED=enabled)
    providers["gemini"].generate.side_effect = ProviderError("Failed.", category)
    with pytest.raises(ProviderError) as exc:
        routed.generate(REQUEST)
    assert exc.value.category == category
    factories["groq"].assert_not_called()
    factories["openrouter"].assert_not_called()


def test_all_providers_unavailable_and_each_attempted_once():
    routed, providers, _ = setup_router(LLM_FALLBACK_ENABLED=True)
    for index, (provider, category) in enumerate(zip(
        providers.values(), ("model_unavailable", "quota", "network"), strict=True,
    )):
        provider.generate.side_effect = ProviderError(f"Failed {index}.", category)
    with pytest.raises(ProviderError, match="All eligible providers"):
        routed.generate(REQUEST)
    assert all(provider.generate.call_count == 1 for provider in providers.values())


def test_custom_fallback_order_and_disabled_optional_provider():
    routed, providers, factories = setup_router(
        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER="gemini,openrouter,groq", GROQ_API_KEY=None,
    )
    providers["gemini"].generate.side_effect = ProviderError("Network error.", "network")
    assert routed.generate(REQUEST).provider_name == "openrouter"
    factories["groq"].assert_not_called()


def test_tool_sequence_remains_pinned_after_executing_a_side_effect():
    routed, providers, factories = setup_router(LLM_FALLBACK_ENABLED=True)
    registry = ToolRegistry()
    handler = Mock(return_value={"completed": True})
    registry.tool("change", "Change a test value.", NoArguments, category="test", permission=PermissionLevel.CONFIRM)(handler)
    agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(lambda *_: True), Mock()))
    model_state = object()
    providers["gemini"].generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="change", id="call-1"),), provider_state=model_state),
        ProviderError("Unavailable.", "transient"),
    ]
    with pytest.raises(ToolSequenceError, match="stopped after tool results") as exc:
        agent.respond("Change the test value.")
    handler.assert_called_once_with()
    exchange = providers["gemini"].generate.call_args.args[0].tool_exchanges[0]
    assert exchange.response.provider_state is model_state
    assert exc.value.results == agent.last_tool_results
    assert agent.last_tool_results[0].value == {"completed": True}
    factories["groq"].assert_not_called()
    factories["openrouter"].assert_not_called()
    routed.switch("groq")
    agent.respond("Hello.")
    fresh = providers["groq"].generate.call_args.args[0]
    assert fresh.tool_exchanges == ()
    assert [message.text for message in fresh.messages] == ["Hello."]
    assert agent.last_tool_results == exc.value.results
    handler.assert_called_once_with()


def test_credentials_pasted_into_chat_do_not_get_transmitted_or_echoed():
    routed, _, factories = setup_router(LLM_FALLBACK_ENABLED=True)
    request = LLMRequest(messages=(Message(role="user", text=SETTINGS["GROQ_API_KEY"]),))
    with pytest.raises(ProviderError, match="Remove API credentials") as exc:
        routed.generate(request)
    assert SETTINGS["GROQ_API_KEY"] not in str(exc.value)
    assert all(factory.call_count == 0 for factory in factories.values())


def test_provider_response_with_a_credential_is_discarded_without_fallback():
    routed, providers, factories = setup_router(LLM_FALLBACK_ENABLED=True)
    providers["gemini"].generate.return_value = LLMResponse(text=SETTINGS["GEMINI_API_KEY"])
    with pytest.raises(ProviderError, match="was discarded") as exc:
        routed.generate(REQUEST)
    assert SETTINGS["GEMINI_API_KEY"] not in str(exc.value)
    factories["groq"].assert_not_called()
    factories["openrouter"].assert_not_called()


def test_cli_commands_are_deterministic(monkeypatch):
    routed, providers, _ = setup_router()
    console = Mock()
    console.input.side_effect = [
        "/help", "/providers", "/status", "/model", "/switch groq", "/switch openrouter",
        "/switch gemini", "/auto on", "/status", "/auto off", "/tools", "/clear", "/invalid", "/exit",
    ]
    monkeypatch.setattr(main, "load_settings", lambda: Settings(**SETTINGS))
    monkeypatch.setattr(main, "Console", lambda: console)
    router = Mock()
    router.create.return_value = routed
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    assert main.main() == 0
    assert all(provider.generate.call_count == 0 for provider in providers.values())
    assert all(provider.validate_model.call_count == 1 for provider in providers.values())
    output = "\n".join(str(call.args[0]) for call in console.print.call_args_list if call.args)
    assert all(text in output for text in (
        "Provider groq", "Provider openrouter", "Provider gemini", "Automatic fallback on",
        "cloud provider", "get_cpu_usage", "Unknown command", "Conversation cleared",
    ))
    assert not routed.fallback_enabled
