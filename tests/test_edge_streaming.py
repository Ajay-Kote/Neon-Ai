import asyncio
from contextlib import closing
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import miniaudio
import pytest

from neon.core.config import Settings
from neon.voice.tts import edge, streaming
from neon.voice.tts.base import Cancellation, OnlineSpeechUnavailable, SpeechCancelled, SpeechError, SpeechOptions, Voice
from neon.voice.tts.service import SpeechService


# Valid MPEG-2 Layer III mono silence, 48 kbps at 24 kHz. Packet boundaries
# below are deliberately unrelated to the 144-byte MP3 frame boundaries.
FRAME = bytes.fromhex("fff364c0") + bytes(140)
MP3 = FRAME * 180


class CallbackStop(Exception):
    pass


class CallbackAbort(Exception):
    pass


@pytest.fixture
def speaker(monkeypatch):
    streams = []

    class FakeOutput:
        def __init__(self, *, callback, finished_callback, **options):
            self.callback = callback
            self.finished_callback = finished_callback
            self.closed = Event()
            self.thread = None
            self.after_output = lambda: None
            streams.append(self)

        def start(self):
            def drain():
                try:
                    while not self.closed.wait(.001):
                        self.callback(bytearray(960), 480, None, None)
                        self.after_output()
                except (CallbackStop, CallbackAbort):
                    pass
                finally:
                    self.finished_callback()

            self.thread = Thread(target=drain, daemon=True)
            self.thread.start()

        def close(self, *, ignore_errors):
            self.closed.set()
            if self.thread is not None:
                self.thread.join(2)

    backend = SimpleNamespace(RawOutputStream=FakeOutput, CallbackStop=CallbackStop, CallbackAbort=CallbackAbort)
    monkeypatch.setattr(streaming, "output_backend", lambda: (miniaudio, backend, 24000, 1))
    return streams


@pytest.fixture
def provider_and_stream(monkeypatch):
    def create(stream_factory):
        backend = SimpleNamespace(Communicate=lambda *a, **k: SimpleNamespace(stream=stream_factory))
        monkeypatch.setattr(edge, "import_module", lambda _: backend)
        provider = edge.EdgeProvider(streaming=True, prebuffer_ms=80)
        provider._catalog = (Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",)),)
        return provider

    return create


def test_playback_starts_while_network_is_still_open(provider_and_stream, speaker):
    delivered = Event()
    completion = Event()

    async def stream():
        try:
            for offset in range(0, 4500, 317):
                yield {"type": "audio", "data": MP3[offset:min(offset + 317, 4500)]}
            assert await asyncio.to_thread(delivered.wait, 2)
            assert not completion.is_set()
            for offset in range(4500, len(MP3), 257):
                yield {"type": "audio", "data": MP3[offset:offset + 257]}
        finally:
            completion.set()

    provider = provider_and_stream(stream)

    def on_playback(_):
        speaker[0].after_output = delivered.set

    result = provider.speak(
        "Hello.", SpeechOptions(voice="en-GB-SoniaNeural"), Cancellation(), on_playback,
    )
    assert result.first_audio_seconds <= result.first_decoded_seconds <= result.playback_start_seconds
    assert result.first_decoded_seconds <= result.first_pcm_seconds
    assert result.first_pcm_seconds < result.synthesis_seconds
    assert result.playback_start_seconds < result.synthesis_seconds
    assert completion.is_set()
    assert len(speaker) == 1 and speaker[0].closed.is_set() and not speaker[0].thread.is_alive()


def test_default_edge_buffer_starts_once_valid_pcm_is_ready(provider_and_stream, speaker):
    playing = Event()

    async def audio():
        yield {"type": "audio", "data": MP3[:8192]}
        assert await asyncio.to_thread(playing.wait, 2)
        yield {"type": "audio", "data": MP3[8192:]}

    provider = provider_and_stream(audio)
    provider._prebuffer_ms = Settings(LLM_PROVIDER="test").NEON_TTS_PREBUFFER_MS
    result = provider.speak("Notepad launched.", SpeechOptions(), Cancellation(), lambda _: playing.set())
    assert result.first_decoded_seconds <= result.playback_start_seconds <= result.first_pcm_seconds
    assert result.playback_start_seconds < result.synthesis_seconds
    assert len(speaker) == 1


def test_continuous_decoder_handles_split_frames_and_bounded_encoded_queue():
    source = streaming.EncodedStream()
    producer_done = Event()

    async def send():
        with source:
            for offset in range(0, len(MP3), 7):
                await source.feed(MP3[offset:offset + 7])
                assert len(source.buffer) <= 16 * 1024

    def produce():
        try:
            asyncio.run(send())
        finally:
            source.finish()
            producer_done.set()

    producer = Thread(target=produce, daemon=True)
    producer.start()
    try:
        with closing(miniaudio.stream_any(source, miniaudio.FileFormat.MP3, nchannels=1, sample_rate=24000)) as decoder:
            streaming_count = sum(map(len, decoder))
        with closing(miniaudio.stream_memory(MP3, nchannels=1, sample_rate=24000)) as decoder:
            buffered_count = sum(map(len, decoder))
        assert streaming_count == buffered_count > 0
    finally:
        source.abort()
        producer.join(2)
    assert producer_done.is_set()


def test_cancel_wakes_network_and_closes_speaker(provider_and_stream, speaker):
    closed = Event()

    async def stream():
        try:
            yield {"type": "audio", "data": MP3[:4500]}
            await asyncio.Event().wait()
        finally:
            closed.set()

    cancel = Cancellation()
    with pytest.raises(SpeechCancelled):
        provider_and_stream(stream).speak("Hello.", SpeechOptions(), cancel, lambda _: cancel.cancel())
    assert closed.is_set() and speaker[0].closed.is_set()


def test_post_start_network_failure_never_falls_back(provider_and_stream, speaker):
    playing = Event()
    closed = Event()

    async def stream():
        try:
            yield {"type": "audio", "data": MP3[:4500]}
            assert await asyncio.to_thread(playing.wait, 2)
            raise OSError("private")
        finally:
            closed.set()

    fallback = Mock()
    service = SpeechService(
        Settings(LLM_PROVIDER="test", NEON_TTS_CLOUD_ENABLED=True, NEON_TTS_OFFLINE_FALLBACK_ENABLED=True),
        {"edge": provider_and_stream(stream), "sapi": fallback},
    )
    with pytest.raises(SpeechError, match="will not be replayed") as err:
        service.speak("edge", "Hello.", SpeechOptions(), True, Cancellation(),
                      lambda stage: playing.set() if stage == "playing" else None)
    assert not isinstance(err.value, OnlineSpeechUnavailable)
    fallback.speak.assert_not_called()
    assert "private" not in str(err.value)
    assert closed.is_set() and speaker[0].closed.is_set()


def test_network_failure_before_playback_remains_eligible_for_existing_fallback(provider_and_stream, speaker):
    async def stream():
        if False:
            yield
        raise OSError("private")

    with pytest.raises(OnlineSpeechUnavailable, match="connection failed"):
        provider_and_stream(stream).speak("Hello.", SpeechOptions(), Cancellation(), lambda _: None)
    assert not speaker


def test_underrun_rebuffers_then_resumes(provider_and_stream, speaker, monkeypatch):
    underrun = Event()
    original = edge.play_stream
    timings = []

    def capture_timing(source, cancel, prebuffer, timing, on_start):
        timings.append(timing)
        return original(source, cancel, prebuffer, timing, on_start)

    monkeypatch.setattr(edge, "play_stream", capture_timing)

    async def stream():
        yield {"type": "audio", "data": MP3[:4500]}
        assert await asyncio.to_thread(underrun.wait, 2)
        yield {"type": "audio", "data": MP3[4500:]}

    def phase(_):
        def observe():
            if timings[0].underruns:
                underrun.set()

        speaker[0].after_output = observe

    result = provider_and_stream(stream).speak("Test.", SpeechOptions(), Cancellation(), phase)
    assert underrun.is_set() and result.underruns >= 1
    assert speaker[0].closed.is_set()
