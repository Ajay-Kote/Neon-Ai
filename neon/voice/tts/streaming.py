"""Bounded streaming Edge MP3 decoding and PortAudio playback."""

import asyncio
from collections import deque
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from threading import Condition
from time import perf_counter as monotonic

from neon.voice.tts.base import Cancellation, SpeechCancelled, SpeechError
from neon.voice.tts.playback import MAX_PCM_BYTES, MAX_PLAYBACK_SECONDS, output_backend
from neon.utils.timing import measure

MP3_READ_CHUNK_BYTES = 512


class EncodedStream:
    """Async writer and blocking miniaudio source for one continuous MP3 stream."""

    def __init__(self) -> None:
        self.condition = Condition()
        self.buffer = bytearray()
        self.prefix = b""
        self.replay = b""
        self.position = 0
        self.eof = False
        self.aborted = False
        self.error: SpeechError | None = None
        self.error_in_readcallback = None
        self.loop = None
        self.task = None
        self.space = None
        self.waiting_for_space = False

    def __enter__(self):
        with self.condition:
            self.loop = asyncio.get_running_loop()
            self.task = asyncio.current_task()
            self.space = asyncio.Event()
            if self.aborted:
                self.task.cancel()
        return self

    def __exit__(self, *_):
        with self.condition:
            self.loop = self.task = self.space = None

    async def feed(self, data: bytes) -> None:
        remaining = memoryview(data)
        while remaining:
            with self.condition:
                self.check()
                count = min(len(remaining), 16 * 1024 - len(self.buffer))
                if count:
                    self.buffer.extend(remaining[:count])
                    remaining = remaining[count:]
                    self.condition.notify_all()
                    continue
                self.space.clear()
                self.waiting_for_space = True
            await self.space.wait()

    def read(self, size: int) -> bytes:
        # dr_mp3 may request 64 KiB at once. Positive short reads are supported.
        size = min(size, MP3_READ_CHUNK_BYTES)
        with self.condition:
            self.condition.wait_for(lambda: len(self.buffer) + len(self.replay) >= size or self.eof or self.aborted)
            self.check()
            replay = self.replay[:size]
            self.replay = self.replay[len(replay):]
            take = size - len(replay)
            data = replay + bytes(self.buffer[:take])
            del self.buffer[:take]
            if self.position == len(self.prefix) and self.position < 10:
                self.prefix += data[:10 - self.position]
            self.position += len(data)
            if self.waiting_for_space and self.loop is not None:
                self.waiting_for_space = False
                self.loop.call_soon_threadsafe(self.space.set)
            return data

    def seek(self, offset, origin) -> bool:
        # dr_mp3 inspects a ten-byte ID3 header and rewinds when it is absent.
        # Keep just that prefix; seeking beyond startup would require the full file.
        if offset == 0 and getattr(origin, "value", origin) == 0 and self.position <= len(self.prefix):
            self.replay = self.prefix[:self.position] + self.replay
            self.position = 0
            return True
        return False

    def close(self) -> None:
        # miniaudio closes its source, but the job owns the producer lifecycle.
        pass

    def finish(self, error: SpeechError | None = None) -> None:
        with self.condition:
            self.error = error
            self.eof = True
            self.condition.notify_all()

    def abort(self) -> None:
        with self.condition:
            self.aborted = True
            self.buffer.clear()
            self.prefix = self.replay = b""
            self.condition.notify_all()
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self.task.cancel)

    def check(self) -> None:
        if self.aborted:
            raise SpeechCancelled("TTS stopped.")
        if self.error is not None:
            raise self.error


@dataclass
class PlaybackTiming:
    first_decoded: float | None = None
    started: float | None = None
    first_pcm: float | None = None
    seconds: float = 0.0
    underruns: int = 0
    attempted: bool = False


def play_stream(
    source: EncodedStream, cancel: Cancellation, prebuffer_ms: int, timing: PlaybackTiming,
    on_start: Callable[[], None],
) -> None:
    with measure("Speaker device discovery"):
        miniaudio, sounddevice, rate, channels = output_backend()
    condition = source.condition
    bytes_per_second = 2 * rate * channels
    prebuffer = max(1, rate * prebuffer_ms // 1000) * channels * 2
    capacity = prebuffer + bytes_per_second // 2
    limit = min(MAX_PCM_BYTES, MAX_PLAYBACK_SECONDS * bytes_per_second)
    pending: deque[memoryview] = deque()
    buffered = decoded = 0
    decoder_done = speaker_done = rebuffering = False
    stream = None

    def output(data, frames, time_info, status):
        nonlocal buffered, rebuffering
        out = memoryview(data)
        used = 0
        with condition:
            if cancel.cancelled or source.aborted or source.error is not None:
                raise sounddevice.CallbackAbort
            if decoder_done or buffered >= prebuffer:
                rebuffering = False
            if not rebuffering:
                while pending and used < len(out):
                    block = pending[0]
                    count = min(len(block), len(out) - used)
                    out[used:used + count] = block[:count]
                    used += count
                    if count == len(block):
                        pending.popleft()
                    else:
                        pending[0] = block[count:]
                buffered -= used
                if used:
                    if timing.first_pcm is None:
                        timing.first_pcm = monotonic()
                    condition.notify_all()
            if used < len(out):
                out[used:] = bytes(len(out) - used)
                if not decoder_done and not rebuffering:
                    timing.underruns += 1
                    rebuffering = True
            if decoder_done and not pending:
                raise sounddevice.CallbackStop

    def finished():
        nonlocal speaker_done
        with condition:
            speaker_done = True
            condition.notify_all()

    def start() -> None:
        nonlocal stream
        with measure("Speaker stream open"):
            stream = sounddevice.RawOutputStream(
                samplerate=rate, channels=channels, dtype="int16", callback=output, finished_callback=finished,
            )
        source.check()
        # Conservative replay guard, including a driver error during startup.
        timing.attempted = True
        timing.started = monotonic()
        with measure("Speaker stream start"):
            stream.start()
        on_start()

    try:
        with measure("Streaming decoder initialization"):
            decoded_stream = miniaudio.stream_any(
                source, source_format=miniaudio.FileFormat.MP3, nchannels=channels, sample_rate=rate,
                frames_to_read=max(1, rate // 100),
            )
        with closing(decoded_stream) as decoder:
            for samples in decoder:
                source.check()
                block = memoryview(samples).cast("B")
                if not block:
                    continue
                if timing.first_decoded is None:
                    timing.first_decoded = monotonic()
                decoded += len(block)
                if decoded > limit:
                    raise SpeechError("Synthesized audio exceeded the playback limit. Use shorter text.")
                with condition:
                    # Before start, tolerate one decoder block above the target; after start, apply backpressure.
                    if stream is not None:
                        condition.wait_for(
                            lambda: buffered + len(block) <= capacity or speaker_done or source.aborted or source.error,
                            timeout=5,
                        )
                        source.check()
                        if speaker_done or buffered + len(block) > capacity:
                            raise SpeechError("Speaker playback stopped or stopped accepting audio.")
                    pending.append(block)
                    buffered += len(block)
                if stream is None and buffered >= prebuffer:
                    start()
        source.check()
        if not source.eof:
            raise SpeechError("Streaming decoder stopped before the MP3 stream ended.")
        if not decoded:
            raise SpeechError("Streaming decoder produced no audio.")
        with condition:
            decoder_done = True
        if stream is None:
            start()
        with condition:
            drained = condition.wait_for(
                lambda: speaker_done or source.aborted or source.error,
                timeout=buffered / bytes_per_second + 5,
            )
            source.check()
            if not drained or buffered:
                raise SpeechError("Speaker stopped before the stream drained.")
        timing.seconds = monotonic() - timing.started
    except SpeechError:
        raise
    except Exception:
        source.check()
        raise SpeechError("Could not decode or play the streaming Edge audio.") from None
    finally:
        # The decoder has uninitialized before dropping the CFFI handle to its source.
        source.ffi_handle = None
        if stream is not None:
            stream.close(ignore_errors=False)
