import json
from unittest.mock import Mock

import httpx
import pytest
from google import genai
from google.genai import errors, types

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import Settings
from neon.core.prompts import DIRECT_READING_MARKER
from neon.llm import gemini, voice_budget as budget_module
from neon.llm.request_budget import ProviderPolicy
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolDefinition, ToolExchange, ToolResult
from neon.llm.router import LLMRouter
from neon.llm.voice_budget import VoiceDeadlineExceeded, voice_request_budget
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.utils.timing import Trace, active_trace


REQUEST = LLMRequest(messages=(Message(role="user", text="Hello"),))


def test_new_voice_default_preserves_turn_cap_and_waits_for_delayed_response():
    from scripts.benchmark_voice_bottlenecks import timeout

    settings = Settings(LLM_PROVIDER="test")
    assert settings.NEON_VOICE_AI_BUDGET_SECONDS == 18
    old, current = timeout(5), timeout(settings.NEON_VOICE_AI_ATTEMPT_SECONDS)
    assert old == {"outcome": "timeout", "simulated_elapsed_seconds": 10.15, "wire_read_timeouts": [5, 5]}
    assert current == {"outcome": "ok", "simulated_elapsed_seconds": 7.2, "wire_read_timeouts": [10]}


def test_gemini_sdk_serializes_independent_voice_transport_and_server_deadlines(monkeypatch):
    captured = []

    def respond(request):
        server_timeout = int(request.headers["X-Server-Timeout"])
        captured.append((server_timeout, request.extensions["timeout"], json.loads(request.content)))
        if server_timeout < 10:
            return httpx.Response(400, json={"error": {
                "code": 400, "status": "INVALID_ARGUMENT",
                "message": "Manually set deadline 5s is too short. Minimum allowed deadline is 10s.",
            }})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._http = httpx.Client(transport=httpx.MockTransport(respond))
    provider._client = genai.Client(
        vertexai=False, api_key="fake-key", http_options=types.HttpOptions(
            timeout=20_000, retry_options=types.HttpRetryOptions(attempts=1), httpx_client=provider._http,
        ),
    )
    now = [0]
    monkeypatch.setattr(budget_module, "monotonic", lambda: now[0])
    typed = REQUEST.model_copy(update={
        "system_instruction": "Typed instruction.",
        "tools": (ToolDefinition(
            name="get_cpu_usage", description="CPU usage", parameters=NoArguments.model_json_schema(),
        ),),
    })
    voice = typed.model_copy(update={"system_instruction": f"Voice instruction. {DIRECT_READING_MARKER}"})
    try:
        assert provider.generate(typed).text == "OK"
        with voice_request_budget(5, 18, 1):
            assert provider.generate(voice).text == "OK"
            now[0] = 16
            assert provider.generate(voice).text == "OK"
        assert provider.generate(typed).text == "OK"
    finally:
        provider.close()
    assert [server for server, _, _ in captured] == [20, 10, 10, 20]
    assert [timeouts for _, timeouts, _ in captured] == [
        dict.fromkeys(("connect", "read", "write", "pool"), seconds) for seconds in (20, 5, 2, 20)
    ]
    typed_body, voice_body = captured[0][2], captured[1][2]
    assert DIRECT_READING_MARKER in str(voice_body["systemInstruction"])
    assert "httpOptions" not in voice_body
    assert {k: v for k, v in typed_body.items() if k != "systemInstruction"} == {
        k: v for k, v in voice_body.items() if k != "systemInstruction"
    }
    assert captured[2][2] == voice_body and captured[3][2] == typed_body


def test_gemini_deadline_rejection_is_sanitized_and_not_retried(monkeypatch):
    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._client = Mock()
    provider._client.models.generate_content.side_effect = errors.APIError(400, {"error": {
        "message": "Manually set deadline 5s is too short. Minimum allowed deadline is 10s. Private payload.",
    }})
    pause = Mock()
    monkeypatch.setattr(gemini, "sleep", pause)
    trace = Trace()
    token = active_trace.set(trace)
    try:
        with voice_request_budget(5, 18, 1), pytest.raises(ProviderError, match="X-Server-Timeout") as exc:
            provider.generate(REQUEST)
    finally:
        active_trace.reset(token)
    assert exc.value.category == "invalid_request"
    assert "Private payload" not in str(exc.value) + repr(trace)
    assert any(event.stage == "Gemini rejected parameter" and event.failed for event in trace.events)
    provider._client.models.generate_content.assert_called_once()
    pause.assert_not_called()


def test_gemini_voice_retry_has_one_application_retry_and_distinguishes_transport(monkeypatch):
    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._client = Mock()
    provider._client.models.generate_content.side_effect = [
        httpx.ConnectTimeout("private connection"), httpx.ReadTimeout("private response"),
    ]
    sleep = Mock()
    monkeypatch.setattr(gemini, "sleep", sleep)
    trace = Trace()
    token = active_trace.set(trace)
    try:
        with voice_request_budget(5, 18, 1):
            with pytest.raises(ProviderError) as error:
                provider.generate(REQUEST)
    finally:
        active_trace.reset(token)
    assert error.value.retry_attempts == 1
    assert [event.detail for event in trace.events if event.stage == "Gemini attempt failure"] == [
        "connect timeout", "read timeout",
    ]
    assert "private" not in repr(trace)
    assert len([event for event in trace.events if event.stage == "Model request" and event.failed]) == 2
    sleep.assert_called_once_with(0.150)
    sent = [call.kwargs["config"].http_options for call in provider._client.models.generate_content.call_args_list]
    assert len(sent) == 2 and all(config.timeout == 5000 and config.retry_options.attempts == 1 for config in sent)


def test_remaining_budget_clamps_next_attempt_and_rejects_a_late_result(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(budget_module, "monotonic", lambda: now[0])
    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._client = Mock()

    def late(**kwargs):
        assert kwargs["config"].http_options.timeout == 2000
        now[0] = 10
        return object()

    provider._client.models.generate_content.side_effect = late
    with voice_request_budget(5, 8, 1):
        now[0] = 6
        with pytest.raises(VoiceDeadlineExceeded):
            provider.generate(REQUEST)
        with pytest.raises(VoiceDeadlineExceeded):
            provider.generate(REQUEST)
    provider._client.models.generate_content.assert_called_once()


def test_installed_google_sdk_applies_transport_timeout_without_extra_retries(monkeypatch):
    attempts = []

    def timeout(request):
        attempts.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("simulated private failure")

    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._http = httpx.Client(transport=httpx.MockTransport(timeout))
    provider._client = genai.Client(
        vertexai=False, api_key="fake-key",
        http_options=types.HttpOptions(
            timeout=20_000, retry_options=types.HttpRetryOptions(attempts=1), httpx_client=provider._http,
        ),
    )
    pause = Mock()
    monkeypatch.setattr(gemini, "sleep", pause)
    try:
        with voice_request_budget(5, 18, 1):
            for _ in range(2):
                with pytest.raises(ProviderError, match="timed out"):
                    provider.generate(REQUEST)
    finally:
        provider.close()
    assert len(attempts) == 3  # Two generation rounds share one retry.
    assert all(item == dict(connect=5, read=5, write=5, pool=5) for item in attempts)
    pause.assert_called_once()


@pytest.mark.parametrize(("code", "category"), [(400, "invalid_request"), (403, "authentication"), (429, "rate_limit"),
                                              (404, "model_unavailable")])
def test_gemini_voice_permanent_and_rate_errors_do_not_retry_or_discover(monkeypatch, code, category):
    provider = object.__new__(gemini.GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._client = Mock()
    provider._client.models.generate_content.side_effect = errors.APIError(code, {"error": {"message": "private"}})
    sleep = Mock()
    monkeypatch.setattr(gemini, "sleep", sleep)
    with voice_request_budget(5, 18, 1):
        with pytest.raises(ProviderError) as error:
            provider.generate(REQUEST)
    assert error.value.category == category and "private" not in str(error.value)
    provider._client.models.generate_content.assert_called_once()
    provider._client.models.list.assert_not_called()
    sleep.assert_not_called()


@pytest.mark.parametrize(("enabled", "confirmed", "fallback"), [
    (False, True, False), (True, False, False), (True, True, True),
])
def test_router_only_prefers_fallback_when_explicit_and_free_plan_confirmed(enabled, confirmed, fallback):
    settings = Settings(
        GEMINI_API_KEY="private-gemini-key", GEMINI_MODEL="gemini-example",
        GROQ_API_KEY="private-groq-key", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_FREE_TIER_CONFIRMED=confirmed,
        LLM_FALLBACK_ENABLED=enabled, LLM_FALLBACK_ORDER=("groq",),
    )
    router = LLMRouter()
    primary, alternate = Mock(), Mock()

    def fail(request):
        assert budget_module.voice_budget.get().prefer_fallback is fallback
        raise ProviderError("Timed out.", "timeout")

    primary.generate.side_effect = fail
    alternate.generate.return_value = LLMResponse(text="Fallback.")
    router.register("gemini", Mock(return_value=primary))
    router.register("groq", Mock(return_value=alternate))
    routed = router.create(settings, routed=True)
    with voice_request_budget(5, 18, 1):
        if fallback:
            assert routed.generate(REQUEST).provider_name == "groq"
        else:
            with pytest.raises(ProviderError):
                routed.generate(REQUEST)
    assert alternate.generate.call_count == int(fallback)


def tool_agent(*, permission=PermissionLevel.READ_ONLY, values=None):
    registry = ToolRegistry()
    handler = Mock(return_value=values if values is not None else {"percent": 10, "logical_cores": 12})
    registry.tool("get_cpu_usage", "CPU", NoArguments, category="test",
                  capabilities=frozenset({"system"}), permission=permission)(handler)
    confirm = Mock(return_value=True)
    provider = Mock()
    executor = ToolExecutor(registry, PermissionPolicy(confirm), Mock())
    return NeonAgent(provider, executor=executor), provider, handler, confirm


def first_reply(marker):
    return LLMResponse(text=marker, tool_calls=(ToolCall(name="get_cpu_usage", id="first"),))


def test_verified_read_only_result_can_answer_directly_and_enters_shared_history_once():
    agent, provider, handler, confirm = tool_agent()
    provider.generate.side_effect = [first_reply(DIRECT_READING_MARKER), LLMResponse(text="Next.")]
    with voice_request_budget(5, 18, 1):
        response = agent.respond("What is my CPU usage?", voice_turn=True)
    assert "10.00%" in response.user_text
    assert "10 percent" in response.spoken_presentation
    handler.assert_called_once()
    confirm.assert_not_called()
    provider.generate.assert_called_once()
    agent.respond("Thanks")
    messages = provider.generate.call_args.args[0].messages
    assert [message.text for message in messages] == ["What is my CPU usage?", response.user_text, "Thanks"]


@pytest.mark.parametrize("case", ["no marker", "incomplete", "confirmation", "text"])
def test_complex_or_unverified_tool_response_continues_without_reexecuting_tool(case):
    agent, provider, handler, confirm = tool_agent(
        permission=PermissionLevel.CONFIRM if case == "confirmation" else PermissionLevel.READ_ONLY,
        values={"percent": 10} if case == "incomplete" else None,
    )
    provider.generate.side_effect = [
        first_reply("" if case == "no marker" else DIRECT_READING_MARKER),
        LLMResponse(text="Follow-up."),
    ]
    with voice_request_budget(5, 18, 1):
        result = agent.respond("What is my CPU usage?", voice_turn=case != "text")
    if case == "confirmation":
        assert result.voice_outcome == "Typed confirmation required"
        provider.generate.assert_called_once()
        handler.assert_not_called()
        confirm.assert_not_called()
        return
    assert provider.generate.call_count == 2
    handler.assert_called_once()
    confirm.assert_not_called()


def test_followup_timeout_does_not_replay_tool_and_initial_failure_does_not_dispatch_sensor():
    agent, provider, handler, _ = tool_agent()
    provider.generate.side_effect = [first_reply(""), ProviderError("Timed out.", "timeout")]
    with voice_request_budget(5, 18, 1):
        with pytest.raises(ToolSequenceError):
            agent.respond("What is my CPU usage?", voice_turn=True)
    handler.assert_called_once()
    provider.generate.side_effect = ProviderError("Timed out.", "timeout")
    with voice_request_budget(5, 18, 1):
        with pytest.raises(ProviderError):
            agent.respond("What is my CPU usage?", voice_turn=True)
    handler.assert_called_once()


def test_router_continuation_stays_with_original_provider_even_with_fallback_enabled():
    settings = Settings(
        GEMINI_API_KEY="private-gemini-key", GEMINI_MODEL="gemini-example",
        GROQ_API_KEY="private-groq-key", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_FREE_TIER_CONFIRMED=True,
        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq",),
    )
    router = LLMRouter()
    primary, alternate = Mock(model="gemini-example"), Mock(model="qwen/qwen3.8-27b")
    primary.generate.side_effect = [first_reply(""), ProviderError("Timed out.", "timeout")]
    router.register("gemini", Mock(return_value=primary))
    router.register("groq", Mock(return_value=alternate))
    routed = router.create(settings, routed=True)
    with voice_request_budget(5, 18, 1):
        first = routed.generate(REQUEST)
        followup = REQUEST.model_copy(update={"tool_exchanges": (
            ToolExchange(response=first, results=(ToolResult(name="get_cpu_usage", id="first", ok=True),)),
        )})
        with pytest.raises(ProviderError, match="Timed out"):
            routed.generate(followup)
    alternate.generate.assert_not_called()
