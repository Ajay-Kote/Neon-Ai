"""Voice audio fixtures and helpers."""

import sys
from array import array
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.voice import audio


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


SAMPLES_PER_FRAME = 320


QUIET = [0] * SAMPLES_PER_FRAME


VOICE = [1200] * SAMPLES_PER_FRAME


class FakeDetector:
    def is_speech(self, frame: bytes, rate: int) -> bool:
        assert rate == 16000 and len(frame) == SAMPLES_PER_FRAME * 2
        return array("h", frame)[0] > 1000


def pcm(frames):
    return b"".join(array("h", frame).tobytes() for frame in frames)


@pytest.fixture
def output_backend(monkeypatch):
    stream = Mock()

    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    output = SimpleNamespace(
        RawOutputStream=Mock(return_value=stream), CallbackStop=CallbackStop, CallbackAbort=CallbackAbort,
        query_devices=Mock(return_value={"default_samplerate": 48000, "max_output_channels": 1}),
    )
    def decode(*args, **kwargs):
        yield array("h", [100, -100])

    decoder = Mock(side_effect=decode)
    monkeypatch.setitem(sys.modules, "sounddevice", output)
    monkeypatch.setitem(sys.modules, "miniaudio", SimpleNamespace(stream_memory=decoder))
    return output, stream, decoder
