from array import array
from threading import Event
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from neon.core.config import Settings
from neon.voice import cli, pipeline
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording
from neon.voice.pipeline import State
from neon.voice.stt.base import TranscriptionError, TranscriptionResult
from neon.voice.tts.base import Capabilities, PlaybackResult, SpeechError, Voice
from neon.voice.tts.cli import TTSCommands
from neon.voice.tts.service import SpeechService


def transcript(text="PRIVATE USER INPUT", **options):
    return TranscriptionResult(
        text=text, provider="Groq", model="whisper-large-v3-turbo", requested_language="hinglish",
        audio_duration=0.1, latency_seconds=1.25, **options,
    )


@pytest.fixture
def setup(monkeypatch):
    console = Mock()
    edge = Mock(capabilities=Capabilities(online=True, pitch=True))
    edge.name = "edge"
    edge.speak.return_value = PlaybackResult(Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",)), 1.0, 0.3, 0.1)
    stt = Mock()
    stt.transcribe.return_value = transcript(normalized_text="PRIVATE ROMAN INPUT", normalization_status="normalized")
    recorder = Mock(enabled=True)
    recorder.record.return_value = Recording(16000, array("h", [160] * 1600).tobytes())
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    monkeypatch.setattr(cli, "create_stt_provider", lambda settings: stt)
    monkeypatch.setattr(
        cli, "TTSCommands",
        lambda settings, console: TTSCommands(settings, console, SpeechService(settings, {"edge": edge})),
    )
    settings = Settings(
        LLM_PROVIDER="test", NEON_TTS_CLOUD_ENABLED=True, NEON_TTS_ENABLED=True, NEON_TTS_RATE=-5,
    )
    voice = cli.VoiceCommands(settings, console)
    voice.cloud_consent.grant(free_plan_confirmed=True, upload_approved=True)
    voice.tts.cloud_authorized = True
    response = Mock(return_value="**Battery:** 85%")
    voice.bind_agent(response, lambda: ("gemini", "chat-model"))
    yield voice, console, recorder, stt, response, edge
    voice.close()


def output(console):
    return "\n".join(call.args[0] for call in console.print.call_args_list)


def test_voice_pipeline_order_and_async_completion(setup, caplog):
    voice, console, recorder, stt, respond, tts = setup
    started, release = Event(), Event()
    events = Mock()
    events.attach_mock(recorder.record, "record")
    events.attach_mock(stt.transcribe, "transcribe")
    events.attach_mock(respond, "respond")
    events.attach_mock(tts.speak, "speak")

    def play(text, options, cancel, phase):
        phase("playing")
        started.set()
        assert release.wait(2)
        return tts.speak.return_value

    tts.speak.side_effect = play
    voice.handle("ask")
    try:
        assert started.wait(2)
        assert voice.pipeline.snapshot() == (State.SPEAKING, None)
        voice.handle("pipeline status")
        status = console.print.call_args.args[0]
        assert "Voice pipeline: speaking" in status and "gemini / chat-model" in status
        assert "PRIVATE" not in status
        voice.handle("ask")
        voice.handle("test")
        assert "already active" in output(console)
        assert "before recording" in output(console)
    finally:
        release.set()
        voice.tts.jobs.wait(2)
    state, last = voice.pipeline.snapshot()
    assert state == State.IDLE and last.description == "Completed"
    assert [call[0] for call in events.mock_calls] == ["record", "transcribe", "respond", "speak"]
    respond.assert_called_once_with("PRIVATE ROMAN INPUT")
    speech, options, *_ = tts.speak.call_args.args
    assert speech == "Battery: 85 percent"
    assert options.voice == "en-GB-SoniaNeural" and options.rate == -5
    assert {"Recording", "Audio validation", "STT", "AI processing", "Response formatting",
            "TTS synthesis", "TTS first audio received", "Playback", "Total"} <= dict(last.timings).keys()
    assert "PRIVATE" not in repr(last) + caplog.text


@pytest.mark.parametrize("failure", ["disabled", "consent", "credentials", "busy"])
def test_preflight_failure_never_records_or_contacts_services(setup, monkeypatch, failure):
    voice, _, recorder, stt, respond, tts = setup
    if failure == "disabled":
        recorder.enabled = False
    elif failure == "consent":
        voice.cloud_consent.grant(free_plan_confirmed=False, upload_approved=True)
    elif failure == "credentials":
        stt.validate_configuration.side_effect = TranscriptionError("Set GROQ_API_KEY.")
    else:
        monkeypatch.setattr(type(voice.tts.jobs), "status", property(lambda self: "playing"))
    voice.handle("ask")
    recorder.record.assert_not_called()
    stt.transcribe.assert_not_called()
    respond.assert_not_called()
    tts.speak.assert_not_called()
    assert voice.pipeline.snapshot()[0] == State.IDLE


@pytest.mark.parametrize("failure", [
    RecordingCancelled("Recording cancelled."), AudioError("Microphone unavailable."),
    Recording(16000, b""), Recording(16000, b"\0" * 3200),
])
def test_bad_or_cancelled_capture_does_not_transcribe(setup, failure):
    voice, _, recorder, stt, respond, tts = setup
    if isinstance(failure, Exception):
        recorder.record.side_effect = failure
    else:
        recorder.record.return_value = failure
    voice.handle("ask")
    stt.transcribe.assert_not_called()
    respond.assert_not_called()
    tts.speak.assert_not_called()
    assert voice.pipeline.snapshot()[0] == State.IDLE


@pytest.mark.parametrize("failure", [TranscriptionError("STT offline."), KeyboardInterrupt(), transcript("\x1b")])
def test_bad_or_cancelled_stt_does_not_submit_to_agent(setup, failure):
    voice, _, _, stt, respond, tts = setup
    if isinstance(failure, BaseException):
        stt.transcribe.side_effect = failure
    else:
        stt.transcribe.return_value = failure
    voice.handle("ask")
    respond.assert_not_called()
    tts.speak.assert_not_called()
    assert voice.pipeline.snapshot()[0] == State.IDLE


def test_normalization_failure_uses_original_and_ai_failure_skips_speech(setup):
    voice, console, _, stt, respond, tts = setup
    stt.transcribe.return_value = transcript("मुझे जानकारी चाहिए", normalization_status="failed")
    respond.return_value = None
    voice.handle("ask")
    respond.assert_called_once_with("मुझे जानकारी चाहिए")
    assert "normalization failed" in output(console)
    tts.speak.assert_not_called()
    assert voice.pipeline.snapshot()[1].description == "AI processing failed"


@pytest.mark.parametrize("mode", ["no consent", "disabled", "off", "credential", "speech error"])
def test_text_answer_is_never_replayed_when_speech_is_unavailable(setup, mode):
    voice, console, _, _, respond, tts = setup
    if mode == "no consent":
        voice.tts.cloud_authorized = False
    elif mode == "disabled":
        voice.tts.enabled = False
    elif mode == "off":
        voice.handle("reply off")
    elif mode == "credential":
        respond.return_value = "**Password:** private-value"
    else:
        tts.speak.side_effect = SpeechError("Speaker unavailable.")
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    respond.assert_called_once()
    assert tts.speak.call_count == (mode == "speech error")
    assert voice.pipeline.snapshot()[0] == State.IDLE
    if mode != "off":
        assert ("Spoken reply skipped." if mode != "speech error" else "Speech error.") in output(console)


def test_pipeline_stop_cancels_only_speech_and_keeps_one_agent_turn(setup):
    voice, console, _, _, respond, tts = setup
    started, wake = Event(), Event()

    def play(text, options, cancel, phase):
        with cancel.wake_on_cancel(wake.set):
            phase("playing")
            started.set()
            assert wake.wait(2)
            cancel.check()

    tts.speak.side_effect = play
    voice.handle("ask")
    assert started.wait(2)
    voice.handle("pipeline stop")
    voice.tts.jobs.wait(2)
    assert "Spoken reply cancelled" in output(console)
    respond.assert_called_once()
    assert voice.pipeline.snapshot()[0] == State.IDLE


def test_stt_wall_time_excludes_measured_normalization(setup, monkeypatch):
    voice, _, _, stt, _, _ = setup
    voice.reply_enabled = False
    stt.transcribe.return_value = transcript(normalization_latency_seconds=0.25)
    clock = iter(range(10))
    monkeypatch.setattr(pipeline, "monotonic", lambda: next(clock))
    voice.handle("ask")
    timings = dict(voice.pipeline.snapshot()[1].timings)
    assert timings == {
        "Recording": 1, "Audio validation": 1, "STT": 0.75, "Normalization": 0.25,
        "AI processing": 1, "Total": 9,
    }


@pytest.mark.parametrize("limit", [79, 601, 100.5])
def test_spoken_limit_stays_inside_tts_bound(limit):
    with pytest.raises(ValidationError):
        Settings(LLM_PROVIDER="test", NEON_VOICE_SPOKEN_MAX_CHARS=limit)


def test_explicit_voice_selection_is_preserved(setup):
    voice, _, _, _, _, tts = setup
    voice.handle("tts voice en-GB-SoniaNeural")
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    assert tts.speak.call_args.args[1].voice == "en-GB-SoniaNeural"
    voice.handle("tts voice auto")
    assert voice.tts.reply_voice == "auto"
