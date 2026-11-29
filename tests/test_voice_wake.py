import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.voice import audio, cli
from neon.voice.errors import RecordingCancelled
from neon.voice.stt.base import TranscriptionError
from neon.voice.vad import NoSpeechDetected
from neon.voice.wake import FRAME_BYTES, WakeCalibration, WakeCapture, WakeDiagnostics, prompt_or_record
from test_voice_audio import capture
from test_voice_pipeline_cli import make_transcript, session
from test_voice_vad import FakeDetector, QUIET, VOICE, pcm


def enqueue(backend, blocks):
    callback = backend.RawInputStream.call_args.kwargs["callback"]
    for block in blocks:
        callback(block, len(block) // 2, None, SimpleNamespace(input_overflow=False))


def test_wake_and_vad_share_one_stream_and_keep_audio_in_detection_block(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    frame = pcm([VOICE] * 4)
    prior = bytes(FRAME_BYTES)
    prompt_audio = pcm([VOICE] * 9 + [QUIET] * 35)
    backend.RawInputStream.return_value.start.side_effect = lambda: enqueue(backend, [prior, frame, prompt_audio])
    score = Mock(side_effect=[0.1, 0.9])
    diagnostics = WakeDiagnostics()
    question = recorder.record(wake_capture=WakeCapture(score, Event(), diagnostics))
    assert [call.args[0] for call in score.call_args_list] == [prior, frame]
    assert question.pcm == frame + prompt_audio
    assert question.speech_detection.stop_reason == "trailing silence"
    assert diagnostics.activations == 1 and diagnostics.last_score == 0.9
    backend.RawInputStream.assert_called_once()
    backend.RawInputStream.return_value.close.assert_called_once_with(ignore_errors=False)


def test_silence_and_below_threshold_never_activate_and_cancellation_closes_stream(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    stop = Event()
    diagnostics = WakeDiagnostics()
    frame = bytes(FRAME_BYTES)
    backend.RawInputStream.return_value.start.side_effect = lambda: enqueue(backend, [frame] * 3)
    scores = iter([0.0, diagnostics.threshold - 0.01, float("nan")])

    def score(_):
        value = next(scores)
        if value != value:
            stop.set()
        return value

    with pytest.raises(RecordingCancelled):
        recorder.record(wake_capture=WakeCapture(score, stop, diagnostics))
    assert diagnostics.activations == 0 and diagnostics.frames == 3
    backend.RawInputStream.return_value.close.assert_called_once_with(ignore_errors=False)
    assert recorder._wake is None


def test_wake_phrase_without_question_discards_audio_and_closes_stream(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    diagnostics = WakeDiagnostics()
    frame = pcm([VOICE] * 4)
    backend.RawInputStream.return_value.start.side_effect = lambda: enqueue(backend, [frame, pcm([QUIET] * 250)])
    with pytest.raises(NoSpeechDetected):
        recorder.record(wake_capture=WakeCapture(lambda _: 0.9, Event(), diagnostics))
    assert diagnostics.activations == 1
    backend.RawInputStream.return_value.close.assert_called_once_with(ignore_errors=False)


def test_prompt_rearms_after_a_wake_without_speech():
    class Prompt:
        async def prompt_async(self, _):
            await asyncio.Event().wait()

    result = Mock()
    listen = Mock(side_effect=[NoSpeechDetected(Mock()), result])
    assert asyncio.run(prompt_or_record(Prompt(), listen, lambda: True)) is result
    assert listen.call_count == 2


@pytest.mark.parametrize("busy", [False, True])
def test_typed_wake_off_joins_capture_and_playback_keeps_microphone_closed(busy):
    opened, closed = Event(), Event()

    class Prompt:
        async def prompt_async(self, _):
            if not busy:
                assert await asyncio.to_thread(opened.wait, 2)
            return "/voice wake off"

    def listen(stop):
        opened.set()
        assert stop.wait(2)
        closed.set()
        raise RecordingCancelled()

    assert asyncio.run(prompt_or_record(Prompt(), listen, lambda: not busy)) == "/voice wake off"
    assert opened.is_set() is (not busy)
    assert closed.is_set() is (not busy)


def test_wake_rearms_after_stt_failure_and_passes_existing_consent(session, monkeypatch):
    import main

    console, chat, stt, recorder, _ = session
    console.input.side_effect = ["/voice wake on", "/voice stt on", "yes", "yes", "/voice wake on", "/exit"]
    stt.transcribe.side_effect = [TranscriptionError("Groq unavailable."), make_transcript("Question.", "auto")]
    from neon.llm.base import LLMResponse

    chat.generate.return_value = LLMResponse(text="Answer.")
    reset = Mock()
    loader = Mock(return_value=(Mock(), reset, Mock()))
    monkeypatch.setattr(cli, "load_detector", loader)
    prompts = iter([None, None, "/voice wake status", "/voice wake off"])

    async def wake_prompt(prompt, listen, ready):
        assert ready()
        command = next(prompts)
        return listen(Event()) if command is None else command

    monkeypatch.setattr(cli, "prompt_or_record", wake_prompt)
    assert main.main() == 0
    loader.assert_called_once()
    assert reset.call_count == recorder.record.call_count == stt.transcribe.call_count == 2
    assert chat.generate.call_count == 1
    output = str(console.print.call_args_list)
    assert "Use /voice stt on" in output and "Groq unavailable." in output and "Wake listening disabled." in output


def test_missing_assets_fail_closed(monkeypatch, tmp_path):
    from neon.voice import wake
    from neon.voice.errors import AudioError

    monkeypatch.setattr(wake, "MODEL_DIR", tmp_path)
    with pytest.raises(AudioError, match="Hey NEON ONNX model files are missing"):
        wake.load_detector()


def test_configured_threshold_reports_detection_before_question_capture(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    frame = pcm([VOICE] * 4)
    backend.RawInputStream.return_value.start.side_effect = lambda: enqueue(
        backend, [frame, pcm([QUIET] * 250)],
    )
    diagnostics = WakeDiagnostics(0.4)
    on_detection = Mock()
    with pytest.raises(NoSpeechDetected):
        recorder.record(wake_capture=WakeCapture(lambda _: 0.45, Event(), diagnostics, on_detection=on_detection))
    on_detection.assert_called_once()
    assert diagnostics.stream_opens == 1 and diagnostics.activations == 1


def test_calibration_scores_continuously_without_activating(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    monkeypatch.setattr("neon.voice.wake.pcm_levels", lambda _: (0.02, 0.05))
    calibration = WakeCalibration(Mock())
    peaks = [0.42, 0.55, 0.48, 0.59, 0.6, 0.62]
    # Queue one block so the test can exercise the whole session without a producer thread.
    backend.RawInputStream.return_value.start.side_effect = lambda: enqueue(backend, [bytes(FRAME_BYTES * 425)])
    values = iter([0.08] * 125 + [value for value in peaks for _ in range(50)])
    diagnostics = WakeDiagnostics(0.5)
    local = WakeCapture(lambda _: next(values), Event(), diagnostics, observe=calibration.observe)
    with pytest.raises(RecordingCancelled):
        recorder.record(wake_capture=local)
    assert local.observation_complete and diagnostics.frames == 425 and diagnostics.activations == 0
    result = calibration.recommendation(0.5)
    assert "4/6" in result and "/voice wake sensitivity 0.370" in result
    calibration.negative = 0.40
    assert "No threshold" in calibration.recommendation(0.5)


def test_sensitivity_and_debug_commands_are_session_controls():
    from neon.core.config import Settings

    voice = cli.VoiceCommands(Settings(LLM_PROVIDER="test", NEON_WAKE_THRESHOLD=0.55), Mock())
    try:
        voice.handle("wake sensitivity 0.30")
        voice.handle("wake debug on")
        assert voice._wake_diagnostics.threshold == 0.30 and voice._wake_debug
        voice.handle("wake sensitivity nan")
        assert voice._wake_diagnostics.threshold == 0.30
        voice.handle("wake sensitivity reset")
        voice.handle("wake debug off")
        assert voice._wake_diagnostics.threshold == 0.55 and not voice._wake_debug
    finally:
        voice.close()
