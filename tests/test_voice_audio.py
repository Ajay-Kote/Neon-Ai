import io
import wave
from array import array
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.voice import audio
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording


class CallbackStop(Exception):
    pass


class CallbackAbort(Exception):
    pass


@pytest.fixture
def capture():
    backend = Mock(
        default=SimpleNamespace(device=(0, -1)), CallbackStop=CallbackStop, CallbackAbort=CallbackAbort,
    )
    backend.query_devices.return_value = [
        dict(name="Input", max_input_channels=1, default_samplerate=16000),
        dict(name="Other", max_input_channels=1, default_samplerate=16000),
    ]
    settings = Settings(
        LLM_PROVIDER="test", NEON_VOICE_ENABLED=True, NEON_MIC_DEVICE=1, NEON_AUDIO_RECORD_SECONDS=0.1,
    )
    return audio.AudioRecorder(settings, backend=backend), backend


def feed(backend, samples, *, overflow=False, frames=None):
    arguments = backend.RawInputStream.call_args.kwargs
    try:
        arguments["callback"](
            array("h", samples).tobytes(), len(samples) if frames is None else frames, None,
            SimpleNamespace(input_overflow=overflow),
        )
    except (CallbackStop, CallbackAbort):
        pass
    arguments["finished_callback"]()


def test_pcm_is_bounded_and_correctly_formatted(capture):
    recorder, backend = capture
    stream = backend.RawInputStream.return_value
    notice = Mock()

    def start():
        notice.assert_called_once_with(0.1)
        feed(backend, [100, -300] * 900)

    stream.start.side_effect = start
    result = recorder.record(before_start=notice)
    stream.close.assert_called_once_with(ignore_errors=False)
    backend.check_input_settings.assert_called_once_with(device=1, channels=1, dtype="int16", samplerate=16000)
    assert backend.RawInputStream.call_args.kwargs["device"] == 1
    assert result.duration == 0.1
    assert result.pcm == array("h", [100, -300] * 800).tobytes()
    assert (result.size_bytes, result.sample_count) == (3200, 1600)
    with wave.open(io.BytesIO(result.wav_bytes()), "rb") as wav:
        assert wav.getparams()[:4] == (1, 2, 16000, 1600)
        assert wav.readframes(1600) == b"\x64\x00\xd4\xfe" * 800
    assert result.diagnostics().peak == 300
    assert result.diagnostics().rms == pytest.approx(223.6068)
    assert not result.diagnostics().low_signal
    assert not result.diagnostics().clipping
    assert "pcm=" not in repr(result)


@pytest.mark.parametrize(("samples", "low", "clip"), [([0, 0], True, False), ([20, -20], True, False),
                                                      ([-32768, 32767], False, True)])
def test_amplitude_flags(samples, low, clip):
    diagnostics = Recording(16000, array("h", samples).tobytes()).diagnostics()
    assert diagnostics.low_signal is low
    assert diagnostics.clipping is clip
    assert diagnostics.peak == max(map(abs, samples))


@pytest.mark.parametrize("duration", [31, 0, float("nan")])
def test_recording_duration_rejected_before_backend(capture, duration):
    recorder, backend = capture
    with pytest.raises(AudioError, match="duration"):
        recorder.record(duration)
    backend.query_devices.assert_not_called()


@pytest.mark.parametrize(
    ("samples", "options", "message"),
    [([], {}, "no audio samples"), ([1], {}, "stopped before"), ([1], {"overflow": True}, "overflowed"),
     ([1], {"frames": 2}, "invalid PCM")],
)
def test_failed_capture_discards_audio_and_closes(capture, samples, options, message):
    recorder, backend = capture
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = lambda: feed(backend, samples, **options)
    with pytest.raises(AudioError, match=message):
        recorder.record()
    stream.close.assert_called_once()


def test_timeout_closes_stream(capture, monkeypatch):
    recorder, backend = capture
    wake = Mock(is_set=Mock(return_value=False))
    monkeypatch.setattr(audio, "Event", lambda: wake)
    monkeypatch.setattr(audio, "monotonic", Mock(side_effect=[0, 0, 3]))
    with pytest.raises(AudioError, match="timed out"):
        recorder.record()
    wake.wait.assert_called_once_with(0.1)
    backend.RawInputStream.return_value.close.assert_called_once()


@pytest.mark.parametrize(("error", "message"), [
    (PermissionError("private"), "access denied"),
    (RuntimeError("device unavailable"), "disconnected"),
    (RuntimeError("unexpected private backend failure"), "stream failed"),
])
def test_start_failure_is_safe_and_closes(capture, error, message):
    recorder, backend = capture
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = error
    with pytest.raises(AudioError, match=message) as exc:
        recorder.record()
    assert "private" not in str(exc.value)
    stream.close.assert_called_once()


def test_open_failure(capture):
    recorder, backend = capture
    backend.RawInputStream.side_effect = RuntimeError
    with pytest.raises(AudioError, match="stream failed"):
        recorder.record()


def test_ctrl_c_during_capture_closes_stream(capture):
    recorder, backend = capture
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = KeyboardInterrupt
    with pytest.raises(RecordingCancelled):
        recorder.record()
    stream.close.assert_called_once()


@pytest.mark.parametrize("disable", [False, True])
def test_active_cancellation_wakes_recorder(capture, disable):
    recorder, backend = capture
    stream = backend.RawInputStream.return_value
    started = Event()
    stream.start.side_effect = started.set
    errors = []

    def record():
        try:
            recorder.record()
        except AudioError as exc:
            errors.append(exc)

    worker = Thread(target=record)
    worker.start()
    try:
        assert started.wait(1)
        if disable:
            recorder.set_enabled(False)
        else:
            recorder.cancel()
    finally:
        worker.join(3)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], RecordingCancelled)
    assert recorder.enabled is not disable
    stream.close.assert_called_once()


def test_disabled_recorder_never_loads_backend(monkeypatch):
    load = Mock()
    monkeypatch.setattr(audio, "load_backend", load)
    recorder = audio.AudioRecorder(Settings(LLM_PROVIDER="test"))
    with pytest.raises(AudioError, match="/voice on"):
        recorder.record()
    load.assert_not_called()
