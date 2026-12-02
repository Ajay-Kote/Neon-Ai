from unittest.mock import Mock

import httpx
import pytest

from neon.core.config import Settings
from neon.core.agent import NeonAgent
from neon.llm.request_budget import ProviderPolicy
from neon.llm.base import LLMResponse, ToolCall, ToolResult
from neon.llm.openrouter import OpenRouterProvider
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.readings import format_spoken_readings
from neon.tools.registry import ToolRegistry
from neon.utils import timing
from neon.voice.performance import PerformanceHistory, Sample
from neon.voice.stt.groq import transcription_fields
from neon.voice.stt.base import TranscriptionCancelled
from neon.voice.stt.normalization import normalize_assistant_address
from neon.voice.tts import playback
from neon.voice.tts.base import Cancellation
from support.voice_audio import output_backend
from support.voice_session import output, setup, transcript


def test_measured_retry_attempts_exclude_prompt_and_response(monkeypatch):
    adapter = object.__new__(OpenRouterProvider)
    adapter._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER='test'), default_retries=1)
    adapter.model = "test-model"
    adapter._client = Mock()
    adapter._client.request.side_effect = [
        httpx.ReadTimeout("private exception"), httpx.Response(200, json={"private": "body"}),
    ]
    monkeypatch.setattr("neon.llm.chat_api.sleep", Mock())
    monkeypatch.setattr(timing, "perf_counter", Mock(side_effect=[0, 1, 1, 1.5, 2, 4]))
    trace = timing.Trace()
    token = timing.active_trace.set(trace)
    try:
        _, retries = adapter._request("POST", "chat/completions", json={"private": "prompt"})
    finally:
        timing.active_trace.reset(token)
    assert retries == 1
    requests = [item for item in trace.events if item.stage == "Model request"]
    assert [item.seconds for item in requests] == [1, 2]
    assert [item.failed for item in requests] == [True, False]
    assert Sample("Completed", (), tuple(trace.events)).requests == 2
    assert "private" not in repr(trace)


def test_agent_profiles_rounds_tool_and_typed_approval_without_changing_history():
    registry = ToolRegistry()
    handler = Mock(return_value={"private": "tool body"})
    registry.tool("example", "Example", NoArguments, category="test",
                  capabilities=frozenset({"system"}), permission=PermissionLevel.CONFIRM)(handler)
    confirm = Mock(return_value=True)
    agent_provider = Mock()
    agent_provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="example", id="1"),)), LLMResponse(text="Private answer"),
        LLMResponse(text="Voice answer"),
    ]
    agent = NeonAgent(agent_provider, executor=ToolExecutor(registry, PermissionPolicy(confirm), Mock()))
    trace = timing.Trace()
    token = timing.active_trace.set(trace)
    try:
        assert agent.respond("Private message").user_text == "Private answer"
    finally:
        timing.active_trace.reset(token)
    assert len([item for item in trace.events if item.stage == "Agent model round"]) == 2
    assert {"Tool call", "Tool handler", "Typed confirmation"} <= {item.stage for item in trace.events}
    assert Sample("Completed", (), tuple(trace.events)).requests is None
    assert "Private" not in repr(trace) and "tool body" not in repr(trace)
    handler.assert_called_once()
    confirm.assert_called_once()
    assert agent.respond("Voice question", voice_turn=True).user_text == "Voice answer"
    prompt = agent_provider.generate.call_args.args[0].system_instruction
    assert "current user message" in prompt and "one or two natural sentences" in prompt


def test_bounded_summary_only_averages_success_with_measured_stages():
    history = PerformanceHistory(23)
    history.append(Sample("Completed", (("Total", 1000.0),), ()))
    for number in range(1, 22):
        history.append(Sample("Completed", (("Total", float(number)),), ()))
    history.append(Sample("AI processing failed", (("Total", 500.0),), ()))
    history.append(Sample("Cancelled", (("Total", 100.0),), ()))
    output = history.summary()
    assert "Completed: 21 | Failed: 1 | Cancelled: 1" in output
    assert "average 11.000 s, median 11.000 s, min 1.000 s, max 21.000 s" in output
    assert "P95 (nearest rank, n=21): 20.000 s" in output
    assert "Playback: unavailable" in output
    history.reset()
    assert history.last() is None


@pytest.mark.parametrize(("mode", "code"), [("auto", None), ("en", "en"), ("hi", "hi"), ("hinglish", None)])
def test_hint_modes_use_only_documented_parameters(mode, code):
    fields = transcription_fields("test-model", mode, True)
    assert fields.get("language") == code
    assert "NEON" in fields["prompt"] and "RAM" in fields["prompt"]
    assert len(fields["prompt"]) < 450
    if mode != "hinglish":
        assert "prompt" not in transcription_fields("test-model", mode, False)


@pytest.mark.parametrize(("source", "mode", "expected"), [
    ("Hello Niyan, how are you today?", "en", "Hello NEON, how are you today?"),
    ("Hello Niyan, how are you today?", "auto", "Hello Niyan, how are you today?"),
    ("Call Niyan and Ketan", "hinglish", "Call Niyan and Ketan"),
    ("How much are you available?", "en", "How much are you available?"),
    ("Hello Ketan, how are you?", "en", "Hello Ketan, how are you?"),
])
def test_name_normalization_retains_original_and_does_not_infer_intent(source, mode, expected):
    result = normalize_assistant_address(transcript(source).model_copy(update={"requested_language": mode}))
    assert result.original_text == source
    assert result.display_text == expected


@pytest.mark.parametrize(("name", "values", "expected"), [
    ("get_battery_status", {"percent": 99, "charging": True}, "99 percent and currently charging"),
    ("get_battery_status", {"percent": 72.34, "ac_connected": True}, "72.34 percent. AC power is connected"),
    ("get_memory_usage", {"available_bytes": 4 * 2**30, "total_bytes": 15 * 2**30, "free_bytes": 1},
     "4 gibibytes of available RAM out of 15 gibibytes"),
    ("get_cpu_usage", {"percent": 0, "logical_cores": 12}, "0 percent, and your processor has 12 logical cores"),
])
def test_spoken_readings_use_only_verified_values(name, values, expected):
    assert expected in format_spoken_readings((ToolResult(name=name, ok=True, value=values),), "What are my readings?")


def test_benchmark_reuses_one_clip_and_never_calls_agent_or_tts(setup):
    voice, console, recorder, stt, respond, tts = setup
    console.input.return_value = "yes"
    voice.handle("stt benchmark auto en hinglish")
    recorder.record.assert_called_once()
    assert [call.kwargs["language"] for call in stt.transcribe.call_args_list] == ["auto", "en", "hinglish"]
    assert len({id(call.args[0]) for call in stt.transcribe.call_args_list}) == 1
    assert "3 sequential cloud requests" in output(console)
    respond.assert_not_called()
    tts.speak.assert_not_called()


@pytest.mark.parametrize("reason", ["declined", "unauthorized", "invalid", "cancelled"])
def test_benchmark_gates_and_cancellation(setup, reason):
    voice, console, recorder, stt, respond, tts = setup
    console.input.return_value = "no"
    command = "stt benchmark"
    if reason == "unauthorized":
        voice.cloud_consent.revoke()
    elif reason == "invalid":
        command += " en en hi auto hinglish"
    elif reason == "cancelled":
        console.input.side_effect = KeyboardInterrupt
    voice.handle(command)
    recorder.record.assert_not_called()
    stt.transcribe.assert_not_called()
    respond.assert_not_called()
    tts.speak.assert_not_called()


def test_playback_start_only_recorded_when_playback_hook_fires(setup):
    voice, console, _, stt, respond, tts = setup
    previous = tts.speak.return_value

    def play(text, options, cancel, phase):
        phase("playing")
        return previous

    tts.speak.side_effect = play
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    stt.transcribe.reset_mock()
    respond.reset_mock()
    voice.handle("perf last")
    details = console.print.call_args.args[0]
    assert "Recording end to playback start:" in details
    assert "audible onset" not in details and "PRIVATE" not in details
    voice.handle("perf summary")
    voice.handle("perf reset")
    assert voice.pipeline.performance.last() is None
    stt.transcribe.assert_not_called()
    respond.assert_not_called()


def test_cancelled_benchmark_stops_remaining_requests(setup):
    voice, console, recorder, stt, respond, tts = setup
    console.input.return_value = "yes"
    stt.transcribe.side_effect = [transcript(), TranscriptionCancelled("Transcription cancelled locally.")]
    voice.handle("stt benchmark auto en hinglish")
    assert stt.transcribe.call_count == 2
    assert "cancelled locally" in output(console)
    recorder.record.assert_called_once()
    respond.assert_not_called()
    tts.speak.assert_not_called()


def test_first_pcm_is_measured_inside_real_output_callback_boundary(output_backend, monkeypatch):
    backend, stream, _ = output_backend

    def start():
        hooks = backend.RawOutputStream.call_args.kwargs
        with pytest.raises(backend.CallbackStop):
            hooks["callback"](bytearray(8), 4, None, None)
        hooks["finished_callback"]()

    stream.start.side_effect = start
    monkeypatch.setattr(playback, "perf_counter", Mock(side_effect=[10.0, 10.125]))
    trace = timing.Trace()
    token = timing.active_trace.set(trace)
    try:
        playback.play_mp3(b"synthetic", Cancellation())
    finally:
        timing.active_trace.reset(token)
    pcm = [event for event in trace.events if "first PCM" in event.stage]
    assert len(pcm) == 1 and pcm[0].seconds == 0.125
    assert "audible" not in repr(trace).lower()
