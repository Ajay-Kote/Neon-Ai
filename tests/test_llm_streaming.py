import json
from threading import Event
from time import perf_counter
from unittest.mock import Mock

import httpx
import pytest
from google.genai import types

import main
from neon.core.config import Settings
from neon.llm.request_budget import ProviderPolicy
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, StreamInterrupted, ToolDefinition
from neon.llm.gemini import GeminiProvider
from neon.llm.groq import GroqProvider
from neon.llm.openrouter import OpenRouterProvider
from neon.llm.router import LLMRouter
from neon.voice.reply_stream import StreamedReply
from neon.voice.tts.base import Cancellation, PlaybackResult, SpeechResult, Voice
from support.voice_session import make_transcript, session, setup

REQUEST = LLMRequest(messages=(Message(role="user", text="Explain briefly."),), allow_tool_calls=False)
FIRST = "A meaningful sentence is ready to speak."
SECOND = "The second sentence follows it."


class Fragments(httpx.SyncByteStream):
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __iter__(self):
        for event in self.events:
            for index in range(0, len(event), 7):
                yield event[index:index + 7]

    def close(self):
        self.closed = True


def event(value):
    return b"data: " + json.dumps(value).encode() + b"\r\n\r\n"


@pytest.mark.parametrize("kind", [GroqProvider, OpenRouterProvider])
def test_chat_stream_reassembles_sse_and_preserves_free_route(kind):
    wire = Fragments([
        event({"choices": [{"delta": {"content": "नमस्ते "}}]}),
        event({"choices": [{"delta": {"content": FIRST}, "finish_reason": "stop"}]}),
        b"data: [DONE]\n\n",
    ])
    client = object.__new__(kind)
    client._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'), default_retries=1)
    client.model = "test"
    client._endpoint = "test-endpoint"

    def handle(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True and "tools" not in payload
        if kind is OpenRouterProvider:
            assert payload["provider"]["max_price"]["completion"] == 0
            assert payload["provider"]["only"] == ["test-endpoint"]
        return httpx.Response(200, stream=wire)

    deltas = []
    with httpx.Client(base_url="https://test.invalid/", transport=httpx.MockTransport(handle)) as http:
        client._client = http
        result = client.generate_stream(REQUEST, deltas.append)
    assert result.text == "नमस्ते " + FIRST
    assert deltas == ["नमस्ते ", FIRST]
    assert wire.closed


@pytest.mark.parametrize("case", ["tool delta", "interrupted"])
def test_chat_stream_rejects_incomplete_or_unexpected_tool_events_and_closes(case):
    delta = {"tool_calls": [{"function": {"arguments": "{incomplete"}}]} if case == "tool delta" else {}
    wire = Fragments([
        event({"choices": [{"delta": {"content": FIRST}}]}),
        event({"choices": [{"delta": delta}]}),
    ])
    client = object.__new__(GroqProvider)
    client._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'), default_retries=1)
    client.model = "test"
    deltas = []
    with httpx.Client(base_url="https://test.invalid/", transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=wire),
    )) as http:
        client._client = http
        with pytest.raises(ProviderError):
            client.generate_stream(REQUEST, deltas.append)
    assert deltas == [FIRST] and wire.closed


def test_gemini_stream_exposes_text_omits_thought_and_cleans_up():
    closed = Mock()

    def chunks(**kwargs):
        assert not kwargs["config"].tools
        try:
            yield types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(parts=[
                types.Part(text="internal", thought=True), types.Part(text=FIRST),
            ]))])
            yield types.GenerateContentResponse(candidates=[types.Candidate(
                finish_reason="STOP", content=types.Content(parts=[types.Part(text=" " + SECOND)]),
            )])
        finally:
            closed()

    provider = object.__new__(GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.model = "gemini-test"
    provider._client = Mock()
    provider._client.models.generate_content_stream.side_effect = chunks
    observer = Mock()
    assert provider.generate_stream(REQUEST, observer).text == FIRST + " " + SECOND
    assert [call.args[0] for call in observer.call_args_list] == [FIRST, " " + SECOND]
    closed.assert_called_once()


def test_gemini_tool_round_uses_existing_nonstreaming_path():
    provider = object.__new__(GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'))
    provider.generate = Mock(return_value=LLMResponse(text="Buffered"))
    request = REQUEST.model_copy(update={"tools": (ToolDefinition(name="battery", description="Read", parameters={}),)})
    observer = Mock()
    assert provider.generate_stream(request, observer).text == "Buffered"
    provider.generate.assert_called_once_with(request)
    observer.assert_not_called()


@pytest.mark.parametrize("partial", [False, True])
def test_router_never_replays_exposed_stream_but_can_route_before_exposure(partial):
    settings = Settings(
        GEMINI_API_KEY="test-gemini", GEMINI_MODEL="gemini-test",
        GROQ_API_KEY="test-groq", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_FREE_TIER_CONFIRMED=True,
        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq",),
    )
    primary, alternate = Mock(model="gemini-test"), Mock(model="qwen/qwen3.8-27b")
    router = LLMRouter()
    router.register("gemini", Mock(return_value=primary))
    router.register("groq", Mock(return_value=alternate))

    def generate(request, emit):
        if partial:
            emit(FIRST)
        raise ProviderError("Timed out.", "timeout")

    primary.generate_stream.side_effect = generate
    alternate.generate_stream.return_value = LLMResponse(text="Alternate answer")
    routed = router.create(settings, routed=True)
    observer = Mock()
    if partial:
        with pytest.raises(StreamInterrupted):
            routed.generate_stream(REQUEST, observer)
        alternate.generate_stream.assert_not_called()
    else:
        assert routed.generate_stream(REQUEST, observer).provider_name == "groq"


def test_router_withholds_credential_spanning_deltas():
    settings = Settings(GEMINI_API_KEY="hidden-secret", GEMINI_MODEL="gemini-test")
    primary = Mock(model="gemini-test")
    router = LLMRouter()
    router.register("gemini", Mock(return_value=primary))

    def generate(request, emit):
        emit("hidden-")
        emit("secret")
        return LLMResponse(text="hidden-secret")

    primary.generate_stream.side_effect = generate
    observer = Mock()
    with pytest.raises(ProviderError, match="configured credential"):
        router.create(settings, routed=True).generate_stream(REQUEST, observer)
    observer.assert_not_called()


def test_sentence_boundary_and_two_segment_budget():
    tts = Mock()
    timings = {}
    bridge = StreamedReply(tts, 120, True, timings, Mock(), Mock())
    prefix = "Please ask your contact, Dr."
    bridge.observe(prefix)
    bridge.observe(" Jones, to wait.")
    tts.start_streamed_reply.assert_not_called()
    bridge.observe(" " + SECOND)
    first, next_text = tts.start_streamed_reply.call_args.args
    assert first == prefix + " Jones, to wait."
    bridge.complete(first + " " + SECOND)
    assert next_text(Cancellation()) == SECOND
    assert len(first) + len(SECOND) <= 120
    assert {"LLM first text delta", "LLM first speakable sentence", "LLM generation completion"} <= timings.keys()


def test_cancellation_clears_tail_and_suppresses_early_worker_completion():
    tts, finished = Mock(), Mock()
    bridge = StreamedReply(tts, 120, True, {}, Mock(), finished)
    bridge.observe(FIRST + " ")
    callback = tts.start_streamed_reply.call_args.kwargs["finished"]
    callback(None, None)
    bridge.abort()
    assert tts.start_streamed_reply.call_args.args[1](Cancellation()) == ""
    tts.jobs.stop.assert_called_once()
    finished.assert_not_called()


def test_main_streams_text_once_without_tools_and_commits_one_history_pair(session):
    console, chat, stt, _, _ = session
    stt.transcribe.return_value = make_transcript("A conversation question", "en")
    console.input.side_effect = [
        "/voice stt on", "yes", "yes", "/voice ask --no-tools", "Typed follow-up", "/exit",
    ]

    def stream(request, publish):
        assert not request.tools and not request.allow_tool_calls
        publish(FIRST[:10])
        assert console.print.call_args.kwargs["end"] == ""
        publish(FIRST[10:] + " " + SECOND)
        return LLMResponse(text=FIRST + " " + SECOND)

    chat.generate_stream.side_effect = stream
    chat.generate.return_value = LLMResponse(text="Typed response")
    assert main.main() == 0
    calls = console.print.call_args_list
    assert "".join(call.args[0] for call in calls if call.kwargs.get("end") == "") == FIRST + " " + SECOND
    assert not any(call.args and call.args[0] == FIRST + " " + SECOND for call in calls)
    assert [m.text for m in chat.generate.call_args.args[0].messages] == [
        "A conversation question", FIRST + " " + SECOND, "Typed follow-up",
    ]


@pytest.mark.parametrize("fails", [False, True])
def test_pipeline_starts_first_speech_during_generation_and_never_replays(setup, fails):
    voice, _, _, _, respond, edge = setup
    playback_started = Event()
    spoken = []

    def play(text, options, cancel, phase):
        spoken.append(text)
        phase("playing")
        playback_started.set()
        return PlaybackResult(Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",)), 0.01,
                              first_pcm_at=perf_counter())

    def stream(text, emit):
        emit(FIRST + " ")
        assert playback_started.wait(2)
        if fails:
            return None
        emit(SECOND)
        return FIRST + " " + SECOND

    edge.speak.side_effect = play
    voice.bind_agent(respond, lambda: ("gemini", "test"), stream_respond=stream)
    voice.handle("ask --no-tools")
    voice.tts.jobs.wait(2)
    respond.assert_not_called()
    assert spoken == ([FIRST] if fails else [FIRST, SECOND])
    last = voice.pipeline.performance.last()
    if fails:
        assert last.outcome == "Partially completed (incomplete model stream)"
    else:
        assert last.outcome == "Completed"
        median = dict(last.timings)
        assert median["First PCM from LLM start"] < median["LLM generation completion"]
        assert median["LLM/TTS playback overlap"] >= 0
