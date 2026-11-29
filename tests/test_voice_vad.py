import io
import wave
from array import array
from threading import Event, Thread
from time import perf_counter
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.voice import audio
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording, SpeechDetection
from neon.voice.stt.base import TranscriptionAudio
from neon.voice.vad import FRAME_MS, NoSpeechDetected, SpeechCapture, create_detector
from test_voice_audio import capture, feed
from test_voice_pipeline import output, setup

SAMPLES_PER_FRAME = 320
QUIET = [0] * SAMPLES_PER_FRAME
VOICE = [1200] * SAMPLES_PER_FRAME


class FakeDetector:
    def is_speech(self, frame: bytes, rate: int) -> bool:
        assert rate == 16000 and len(frame) == SAMPLES_PER_FRAME * 2
        return array("h", frame)[0] > 1000


def pcm(frames):
    return b"".join(array("h", frame).tobytes() for frame in frames)


def detector(seconds=30, **overrides):
    return SpeechCapture(Settings(LLM_PROVIDER="test", **overrides), seconds, FakeDetector())


def test_installed_native_vad_classifies_synthetic_silence():
    assert not create_detector().is_speech(bytes(640), 16000)


def test_silence_stops_at_start_timeout_and_produces_no_recording():
    vad = detector()
    vad.feed(memoryview(pcm([QUIET] * 280)), None)
    assert vad.frames * FRAME_MS == 5000 and not vad.pcm
    with pytest.raises(NoSpeechDetected, match="Nothing was uploaded") as exc:
        vad.result()
    assert exc.value.diagnostics.stop_reason == "speech start timeout"
    assert exc.value.diagnostics.detected_after is None


def test_split_callback_buffers_preserve_preroll_and_a_short_utterance():
    vad = detector()
    quiet_frames = [[index] * SAMPLES_PER_FRAME for index in range(30)]
    data = pcm(quiet_frames + [VOICE] * 13 + [QUIET] * 40)
    for offset in range(0, len(data), 914):
        vad.feed(memoryview(data)[offset:offset + 914], None)
    result = vad.result()
    assert result.pcm == pcm(quiet_frames[-15:] + [VOICE] * 13 + [QUIET] * 35)
    info = result.speech_detection
    assert (info.voiced_seconds, info.trailing_seconds) == pytest.approx((0.26, 0.7))
    assert info.detected_after == pytest.approx(0.66)
    assert info.estimated_end_at is not None and info.stop_reason == "trailing silence"


def test_unvoiced_pause_under_threshold_keeps_the_rest_of_the_question():
    vad = detector()
    first = [VOICE] * 15 + [QUIET] * 32
    vad.feed(memoryview(pcm(first)), None)
    assert vad.reason is None
    continuation = [VOICE] * 20 + [QUIET] * 35
    vad.feed(memoryview(pcm(continuation)), None)
    assert vad.result().pcm == pcm(first + continuation)


def test_unvoiced_noise_burst_is_discarded_before_a_later_question():
    vad = detector()
    noise = [2000] * SAMPLES_PER_FRAME
    content = [noise] * 4 + [QUIET] * 40 + [VOICE] * 13 + [QUIET] * 35
    vad.feed(memoryview(pcm(content)), None)
    result = vad.result()
    assert result.pcm == pcm([QUIET] * 15 + [VOICE] * 13 + [QUIET] * 35)
    assert result.speech_detection.detected_after == pytest.approx(0.94)


def test_long_speech_can_pass_five_seconds_and_is_bounded_by_hard_limit():
    vad = detector(seconds=8)
    for _ in range(8):
        vad.feed(memoryview(pcm([VOICE] * 50)), None)
    result = vad.result()
    assert result.duration == 8
    assert result.speech_detection.stop_reason == "maximum duration"
    assert result.speech_detection.voiced_seconds == 8


def test_recorder_vad_closes_the_stream_before_returning(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = lambda: feed(backend, VOICE * 13 + QUIET * 35)
    result = recorder.record(vad=True)
    assert result.speech_detection.stop_reason == "trailing silence"
    stream.close.assert_called_once_with(ignore_errors=False)


@pytest.mark.parametrize("vad", [False, True])
def test_both_capture_modes_produce_valid_stt_wav(capture, monkeypatch, vad):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    samples = VOICE * 13 + QUIET * 35 if vad else VOICE * 5
    backend.RawInputStream.return_value.start.side_effect = lambda: feed(backend, samples)
    recording = recorder.record(seconds=None if vad else 0.1, vad=vad)
    prepared = TranscriptionAudio(recording=recording, max_seconds=30)
    with wave.open(io.BytesIO(prepared.wav), "rb") as wav:
        assert wav.getparams()[:4] == (1, 2, 16000, len(samples))
        assert wav.readframes(len(samples)) == array("h", samples).tobytes()


def test_stalled_vad_callback_times_out_and_closes_stream(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    wake = Mock()
    wake.is_set.return_value = False
    monkeypatch.setattr(audio, "Event", lambda: wake)
    monkeypatch.setattr(audio, "monotonic", Mock(side_effect=[0, 0, 3]))
    with pytest.raises(AudioError, match="timed out"):
        recorder.record(vad=True)
    backend.RawInputStream.return_value.close.assert_called_once_with(ignore_errors=False)


def test_recorder_manual_cancel_discards_vad_capture_and_closes_stream(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    stream = backend.RawInputStream.return_value
    started = Event()
    stream.start.side_effect = started.set
    errors = []

    def record():
        try:
            recorder.record(vad=True)
        except RecordingCancelled as exc:
            errors.append(exc)

    worker = Thread(target=record)
    worker.start()
    try:
        assert started.wait(1)
        recorder.cancel()
    finally:
        worker.join(2)
    assert not worker.is_alive() and len(errors) == 1
    stream.close.assert_called_once_with(ignore_errors=False)


@pytest.mark.parametrize(("overflow", "message"), [(False, "stopped before"), (True, "overflow")])
def test_premature_microphone_stop_or_overflow_does_not_return_audio(capture, monkeypatch, overflow, message):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    backend.RawInputStream.return_value.start.side_effect = lambda: feed(backend, VOICE, overflow=overflow)
    with pytest.raises(AudioError, match=message):
        recorder.record(vad=True)
    backend.RawInputStream.return_value.close.assert_called_once()


@pytest.mark.parametrize("command", ["ask", "ask --no-tools"])
def test_ask_vad_silence_never_uploads_and_fixed_diagnostic_stays_fixed(setup, command):
    voice, console, recorder, stt, respond, tts = setup
    if command.endswith("--no-tools"):
        voice.bind_agent(respond, lambda: ("gemini", "test"), stream_respond=Mock())
    recorder.record.side_effect = NoSpeechDetected(SpeechDetection("speech start timeout", None, 0, 0))
    voice.handle(command)
    assert recorder.record.call_args.kwargs["vad"] is True
    assert "speech start timeout" in output(console)
    stt.transcribe.assert_not_called()
    respond.assert_not_called()
    tts.speak.assert_not_called()
    assert voice.pipeline.performance.last().outcome == "Failed during recording"
    recorder.record.side_effect = None
    voice.handle("test")
    assert "vad" not in recorder.record.call_args.kwargs
    voice.handle("vad off")
    voice.handle("reply off")
    voice.handle("ask")
    assert "vad" not in recorder.record.call_args.kwargs
    voice.handle("vad on")
    voice.handle("vad status")
    assert "Voice activity detection: on" in output(console)


def test_estimated_speech_endpoint_is_used_only_for_playback_milestone(setup):
    voice, _, recorder, _, _, tts = setup
    recording = recorder.record.return_value
    recorder.record.return_value = Recording(
        recording.sample_rate, recording.pcm, SpeechDetection("trailing silence", .6, .8, .7, perf_counter() - .7),
    )

    def speak(text, options, cancel, phase):
        phase("playing")
        return tts.speak.return_value

    tts.speak.side_effect = speak
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    timings = dict(voice.pipeline.performance.last().timings)
    assert timings["VAD trailing silence"] == .7
    assert timings["Estimated speech end to playback start"] >= .7
