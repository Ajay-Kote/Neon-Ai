import json
from unittest.mock import Mock

import pytest

import main
from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, ToolCall
from neon.llm.quota import generation_attempt
from neon.llm.router import COOLDOWN_SECONDS, LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.utils.provider_audit import ProviderAudit
from support.providers import SETTINGS, setup_router

REQUEST = LLMRequest(messages=(Message(role="user", text="private conversation"),))


def test_terminal_observer_reports_each_dispatched_fallback_and_successful_recovery(monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("neon.llm.router.monotonic", clock)
    observe = Mock()
    routed, providers, _ = setup_router(on_transition=observe, LLM_FALLBACK_ENABLED=True)
    providers["gemini"].generate.side_effect = ProviderError("private response", "timeout")
    providers["groq"].generate.side_effect = ProviderError("private response", "overload")
    assert routed.generate(REQUEST).provider_name == "openrouter"
    assert [call.args for call in observe.call_args_list] == [
        ("gemini", "groq", "timeout"), ("groq", "openrouter", "temporary overload"),
    ]
    observe.reset_mock()
    assert routed.generate(REQUEST).provider_name == "openrouter"
    observe.assert_not_called()
    clock.return_value += COOLDOWN_SECONDS + 1
    providers["gemini"].generate.side_effect = None
    assert routed.generate(REQUEST).provider_name == "gemini"
    observe.assert_called_once_with("openrouter", "gemini", "Primary provider recovered")


def test_terminal_observer_distinguishes_cooldown_from_prior_timeout(monkeypatch):
    monkeypatch.setattr("neon.llm.router.monotonic", lambda: 100.0)
    observe = Mock()
    routed, providers, _ = setup_router(on_transition=observe, LLM_FALLBACK_ENABLED=True)
    providers["gemini"].generate.side_effect = ProviderError("private response", "timeout")
    providers["groq"].generate.side_effect = ProviderError("payload too large (HTTP 413)", "invalid_request")
    for reason in ("timeout", "provider cooldown"):
        observe.reset_mock()
        with pytest.raises(ProviderError, match="413"):
            routed.generate(REQUEST)
        observe.assert_called_once_with("gemini", "groq", reason)
    providers["gemini"].generate.assert_called_once()


def test_terminal_observer_skips_validation_failure_and_same_provider_retries():
    observe = Mock()
    routed, providers, _ = setup_router(on_transition=observe, LLM_FALLBACK_ENABLED=True)
    providers["gemini"].generate.side_effect = ProviderError("private response", "daily_quota")
    providers["groq"].validate_model.side_effect = ProviderError("private response", "authentication")

    def generate(_):
        generation_attempt()
        generation_attempt()
        return LLMResponse(text="Backup answer.")

    providers["openrouter"].accounts_generation_attempts = True
    providers["openrouter"].generate.side_effect = generate
    assert routed.generate(REQUEST).provider_name == "openrouter"
    observe.assert_called_once_with("gemini", "openrouter", "daily quota exhausted")
    providers["groq"].generate.assert_not_called()


def test_quota_transition_notifications_at_admission_and_failback(tmp_path):
    now = [1_800_000_000.0]
    observe = Mock()
    profiles = {
        name: dict(model=SETTINGS[f"{name.upper()}_MODEL"], scope="notify", free_tier_verified=True,
                   tool_calling_verified=True, rpm=1, tpm=8000, rpd=50, daily_reset="rolling")
        for name in ("gemini", "groq")
    }
    routed, _, _ = setup_router(on_transition=observe, quota_clock=lambda: now[0],
                                LLM_FALLBACK_ENABLED=True, LLM_QUOTA_PROFILES=profiles,
                                LLM_QUOTA_DB=tmp_path / "quota.sqlite3")
    assert routed.generate(REQUEST).provider_name == "gemini"
    observe.assert_not_called()
    assert routed.generate(REQUEST).provider_name == "groq"
    observe.assert_called_once_with("gemini", "groq", "local request rate limit")
    now[0] += 60
    assert routed.generate(REQUEST).provider_name == "gemini"
    assert observe.call_args.args == ("groq", "gemini", "Primary provider recovered")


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
    observe = Mock()
    routed, providers, factories = setup_router(LLM_FALLBACK_ENABLED=True, on_transition=observe)
    registry = ToolRegistry()
    handler = Mock(return_value={"completed": True})
    registry.tool("change", "Change a test value.", NoArguments, category="test",
                  capabilities=frozenset({"system"}), permission=PermissionLevel.CONFIRM)(handler)
    agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(lambda *_: True), Mock()))
    model_state = object()
    providers["gemini"].generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="change", id="call-1"),), provider_state=model_state),
        ProviderError("Unavailable.", "transient"),
    ]
    with pytest.raises(ToolSequenceError, match="stopped after tool results") as exc:
        agent.respond("Change the test value.")
    handler.assert_called_once_with()
    observe.assert_not_called()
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


@pytest.mark.parametrize("voice_mode", [False, True])
def test_cli_prints_transitions_without_adding_them_to_voice_output(monkeypatch, voice_mode):
    settings = Settings(**SETTINGS, LLM_FALLBACK_ENABLED=True)
    actual_router = LLMRouter()
    adapters = {name: Mock(model=getattr(settings, f"{name.upper()}_MODEL"))
                for name in ("gemini", "groq", "openrouter")}
    for name, adapter in adapters.items():
        actual_router.register(name, lambda _, mock=adapter: mock)
    gemini, groq = adapters["gemini"], adapters["groq"]
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("neon.llm.router.monotonic", clock)
    monkeypatch.setattr(main, "LLMRouter", lambda: actual_router)
    monkeypatch.setattr(main, "load_settings", lambda: settings)
    console, voice = Mock(), Mock()
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "VoiceCommands", lambda *_: voice)
    voice.read_input.side_effect = ["/exit"] if voice_mode else ["Hello.", "/exit"]
    timeout = ProviderError("Gemini timed out.", "timeout", retry_after=30)
    spoken = []

    if voice_mode:
        def stream(_request, emit):
            emit("Voice answer.")
            return LLMResponse(text="Voice answer.")

        gemini.generate_stream.side_effect = timeout
        groq.generate_stream.side_effect = stream

        def start(_):
            respond = voice.bind_agent.call_args.kwargs["stream_respond"]
            assert respond("Hello.", spoken.append) == "Voice answer."
            clock.return_value += 31
            gemini.generate_stream.side_effect = stream
            assert respond("Hello again.", spoken.append) == "Voice answer."

        voice.handle.side_effect = start
    else:
        gemini.generate.side_effect = timeout
        groq.generate.side_effect = ProviderError("Groq payload too large (HTTP 413).", "invalid_request")

    assert main.main(["--voice"] if voice_mode else []) == 0
    printed = [call.args[0] for call in console.print.call_args_list if call.args]
    fallback = "↳ Gemini → Groq · Reason: timeout"
    assert printed.count(fallback) == 1
    if voice_mode:
        assert printed.count("↳ Groq → Gemini · Primary provider recovered") == 1
        assert "".join(spoken) == "Voice answer.Voice answer."
        assert printed.index(fallback) < printed.index("NEON")
    else:
        assert printed.index(fallback) < printed.index("Groq payload too large (HTTP 413).")
