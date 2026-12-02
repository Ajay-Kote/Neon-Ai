"""Mock-transport tests for shared deadlines and bounded provider recovery."""

from time import monotonic
from unittest.mock import Mock

import httpx
import pytest

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.desktop.input.controls import WritingClarification
from neon.llm import request_budget
from neon.llm.base import LLMProvider, LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolExchange, ToolResult
from neon.llm.gemini import GeminiProvider
from neon.llm.groq import GroqProvider
from neon.llm.request_budget import ProviderDeadlineExceeded, cancel_provider_request
from neon.llm.router import COOLDOWN_SECONDS, LLMRouter
from neon.voice.errors import RecordingCancelled
from scripts.benchmark_provider_recovery import sample
from scripts.gemini_diagnostic import mocked_response
from support.providers import setup_router

REQUEST = LLMRequest(
    messages=(Message(role="user", text="यह क्या है? Iska matlab batao."),),
    system_instruction="Answer in the user's language.",
)


def gemini_settings(**overrides):
    values = {"GEMINI_API_KEY": "synthetic-key", "GEMINI_MODEL": "gemini-test",
              "LLM_RETRY_BACKOFF_SECONDS": .04}
    return Settings(**(values | overrides))


@pytest.mark.parametrize(("code", "category"), [
    (400, "invalid_request"), (401, "authentication"), (500, "transient"),
    (502, "transient"), (503, "overload"), (504, "timeout"),
])
def test_buffered_gemini_classifies_errors_with_retries_disabled(code, category):
    handle = Mock(side_effect=lambda _: httpx.Response(code, json={"error": {"message": "private failure"}}))
    provider = GeminiProvider(gemini_settings(LLM_MAX_RETRIES=0), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(ProviderError) as failure:
            provider.generate(REQUEST)
        assert failure.value.category == category
        assert failure.value.retry_attempts == 0 and "private failure" not in str(failure.value)
        handle.assert_called_once()
    finally:
        provider.close()


def test_short_retry_after_is_a_floor_and_quota_is_never_retried(monkeypatch):
    handler = Mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": ".6"}, json={"error": {"message": "rate limit"}}),
        httpx.Response(429, headers={"Retry-After": ".6"}, json={"error": {"details": [{"reason": "QUOTA_EXHAUSTED"}]}}),
    ])
    pause = Mock()
    monkeypatch.setattr("neon.llm.gemini.sleep", pause)
    provider = GeminiProvider(gemini_settings(), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as failure:
            provider.generate(REQUEST)
        assert failure.value.category == "quota" and failure.value.retry_attempts == 1
        pause.assert_called_once_with(.6)
        assert handler.call_count == 2
    finally:
        provider.close()


def test_total_deadline_clamps_transport_and_stops_fallback_after_late_primary(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_budget, "monotonic", lambda: now[0])
    wire = []

    def handle(request):
        if request.method == "POST":
            wire.append(request.extensions["timeout"])
            now[0] += .8
        return mocked_response(request)

    settings = gemini_settings(
        LLM_REQUEST_DEADLINE_SECONDS=.75, LLM_CONNECT_TIMEOUT_SECONDS=.2, LLM_ATTEMPT_TIMEOUT_SECONDS=5,
        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq",), GROQ_FREE_TIER_CONFIRMED=True,
        GROQ_API_KEY="synthetic-alternate-key", GROQ_MODEL="openai/gpt-oss-20b",
    )
    route = LLMRouter()
    route.register("gemini", lambda config: GeminiProvider(config, transport=httpx.MockTransport(handle)))
    alternate = Mock(spec=LLMProvider)
    alternate_factory = Mock(return_value=alternate)
    route.register("groq", alternate_factory)
    provider = route.create(settings, routed=True)
    try:
        with pytest.raises(ProviderDeadlineExceeded):
            provider.generate(REQUEST)
        assert wire == [{"connect": .2, "read": .75, "write": .75, "pool": .75}]
        alternate_factory.assert_not_called()
    finally:
        provider.close()


def test_cancellation_interrupts_backoff_before_another_http_call(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_budget, "monotonic", lambda: now[0])
    monkeypatch.setattr("neon.llm.gemini.sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    handler = Mock(side_effect=httpx.ConnectError("private connection details"))
    provider = GeminiProvider(gemini_settings(LLM_RETRY_BACKOFF_SECONDS=.5), transport=httpx.MockTransport(handler))

    def check():
        if now[0] >= 100.05:
            raise RecordingCancelled("cancelled")

    token = cancel_provider_request.set(check)
    try:
        with pytest.raises(RecordingCancelled):
            provider.generate(REQUEST)
        handler.assert_called_once()
    finally:
        cancel_provider_request.reset(token)
        provider.close()


def test_attempt_can_expire_before_total_deadline_and_retry(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_budget, "monotonic", lambda: now[0])
    monkeypatch.setattr("neon.llm.gemini.sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    attempts = []

    def handle(request):
        attempts.append(request)
        if len(attempts) == 1:
            now[0] += .25
        return mocked_response(request)

    provider = GeminiProvider(
        gemini_settings(LLM_ATTEMPT_TIMEOUT_SECONDS=.2, LLM_REQUEST_DEADLINE_SECONDS=1),
        transport=httpx.MockTransport(handle),
    )
    try:
        assert provider.generate(REQUEST).retry_attempts == 1
        assert len(attempts) == 2
    finally:
        provider.close()


def test_stream_discards_chunks_after_deadline(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_budget, "monotonic", lambda: now[0])

    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"content":"Visible"}}]}\n\n'
            now[0] += .6
            yield b'data: {"choices":[{"delta":{"content":"Late"},"finish_reason":"stop"}]}\n\n'

    def handle(_):
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=Chunks())

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    provider = GroqProvider(gemini_settings(
        GROQ_API_KEY="synthetic-alternate-key", GROQ_MODEL="openai/gpt-oss-20b",
        GROQ_FREE_TIER_CONFIRMED=True, LLM_REQUEST_DEADLINE_SECONDS=.5,
    ))
    deltas = []
    try:
        with pytest.raises(ProviderDeadlineExceeded):
            provider.generate_stream(REQUEST, deltas.append)
        assert deltas == ["Visible"]
    finally:
        provider.close()


def test_authorized_capability_fallback_preserves_request_and_primary_recovers(monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("neon.llm.router.monotonic", clock)
    router, providers, _ = setup_router(LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq",))
    providers["gemini"].generate.side_effect = [
        ProviderError("No structured output.", "unsupported_capability"),
        ProviderError("Busy.", "overload"),
        LLMResponse(text="Primary recovered."),
    ]
    assert router.generate(REQUEST).provider_name == "groq"
    providers["groq"].generate.assert_called_once_with(REQUEST)
    assert router.generate(REQUEST).provider_name == "groq"
    assert router.generate(REQUEST).provider_name == "groq"
    assert providers["gemini"].generate.call_count == 2
    clock.return_value += COOLDOWN_SECONDS + 1
    assert router.generate(REQUEST).provider_name == "gemini"


def test_mismatched_continuation_fails_before_transport():
    handler = Mock(side_effect=mocked_response)
    provider = GeminiProvider(gemini_settings(), transport=httpx.MockTransport(handler))
    first = LLMResponse(tool_calls=(ToolCall(name="lookup", id="original"),))
    exchange = ToolExchange(response=first, results=(ToolResult(name="lookup", id="different", ok=True),))
    try:
        with pytest.raises(ProviderError, match="continuation"):
            provider.generate(REQUEST.model_copy(update={"tool_exchanges": (exchange,)}))
        handler.assert_not_called()
    finally:
        provider.close()


def test_terminal_length_cannot_dispatch_partial_tool_calls():
    provider = object.__new__(GroqProvider)
    body = {"choices": [{"finish_reason": "length", "message": {"tool_calls": [
        {"type": "function", "id": "one", "function": {"name": "desktop_plan", "arguments": "{}"}},
    ]}}]}
    with pytest.raises(ProviderError) as exc:
        provider._normalize(body, False, 0)
    assert exc.value.category == "invalid_response"


def test_provider_failure_before_execution_keeps_pending_writing_state():
    provider = Mock(spec=LLMProvider)
    provider.generate.side_effect = ProviderError("Network unavailable.", "network")
    agent = NeonAgent(provider)
    pending = WritingClarification((), "Write in Notepad.", "notepad", None, monotonic() + 10)
    agent._writing_clarification = pending
    with pytest.raises(ProviderError):
        agent.respond("My draft.")
    assert agent._writing_clarification is pending
    assert not agent.last_tool_results


def test_failed_continuation_does_not_retry_or_fall_back_after_verified_action():
    row = sample("after_action")
    assert (row["executions"], row["primary_generation"], row["alternate_generation"]) == (1, 2, 0)
    assert row["outcome"] == "verified_tool_result_retained"
