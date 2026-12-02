"""Microsoft Edge online speech synthesis through the edge-tts package."""

import asyncio
from collections.abc import Callable
from contextlib import aclosing
from contextvars import copy_context
from dataclasses import dataclass
from importlib import import_module
from threading import Thread
from time import perf_counter as monotonic
from neon.utils.timing import measure, note

from neon.voice.tts.base import (
    Cancellation, Capabilities, OnlineSpeechUnavailable, PlaybackResult, SpeechCancelled, SpeechError,
    SpeechOptions, SynthesisResult, Voice,
)
from neon.voice.tts.language import select_voice
from neon.voice.tts.playback import play_mp3
from neon.voice.tts.streaming import EncodedStream, PlaybackTiming, play_stream

MAX_MP3_BYTES = 512 * 1024
DEFAULT_VOICES = {
    "en-gb-sonianeural": Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",), "Female"),
    "hi-in-swaraneural": Voice("hi-IN-SwaraNeural", "Swara", ("hi-IN",), "Female"),
}


@dataclass(frozen=True)
class EdgeTiming:
    voice: Voice
    started: float
    first_audio: float
    completed: float


def _run_online(operation, timeout: int, cancel: Cancellation):
    async def run():
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        with cancel.wake_on_cancel(lambda: loop.call_soon_threadsafe(task.cancel)):
            async with asyncio.timeout(timeout):
                return await operation()

    try:
        return asyncio.run(run())
    except asyncio.CancelledError:
        raise SpeechCancelled("TTS stopped.") from None
    except TimeoutError:
        raise OnlineSpeechUnavailable("Edge TTS timed out. Check your connection or try shorter text.") from None
    except SpeechError:
        raise
    except Exception:
        cancel.check()
        raise OnlineSpeechUnavailable("Edge TTS is unavailable. Check network access and the edge-tts installation.") from None


class EdgeProvider:
    name = "edge"
    capabilities = Capabilities(online=True, pitch=True)

    def __init__(self, *, streaming: bool = False, prebuffer_ms: int = 120) -> None:
        self._catalog: tuple[Voice, ...] = ()
        self._streaming = streaming
        self._prebuffer_ms = prebuffer_ms

    async def _discover(self, edge) -> tuple[Voice, ...]:
        voices = tuple(
            Voice(row["ShortName"], row.get("FriendlyName", row["ShortName"]), (row["Locale"],), row.get("Gender", ""))
            for row in await edge.list_voices()
            if isinstance(row, dict) and row.get("ShortName") and row.get("Locale")
        )
        if not voices:
            raise OnlineSpeechUnavailable("Edge TTS returned no voices.")
        self._catalog = voices
        return voices

    def voices(self, timeout: int, cancel: Cancellation) -> tuple[Voice, ...]:
        async def discover():
            return await self._discover(import_module("edge_tts"))

        return _run_online(discover, timeout, cancel)

    async def _collect(self, text, options, cancel, accept) -> EdgeTiming:
        with measure("Edge provider and voice setup"):
            edge = import_module("edge_tts")
            voice = DEFAULT_VOICES.get(options.voice.casefold()) if not self._catalog else None
            if voice is None:
                catalog = self._catalog or await self._discover(edge)
                voice = select_voice(catalog, options.voice, options.language, text)
        cancel.check()
        started = monotonic()
        speech = edge.Communicate(
            text, voice.id, rate=f"{options.rate:+d}%", volume=f"{options.volume - 100:+d}%",
            pitch=f"{options.pitch:+d}Hz", connect_timeout=min(5, options.timeout),
            receive_timeout=options.timeout,
        )
        total = 0
        first = None
        async with aclosing(speech.stream()) as chunks:
            async for chunk in chunks:
                cancel.check()
                if chunk["type"] != "audio" or not chunk["data"]:
                    continue
                if first is None:
                    first = monotonic()
                    note("Edge time to first audio chunk", seconds=first - started, at=started)
                total += len(chunk["data"])
                if total > MAX_MP3_BYTES:
                    raise SpeechError("Edge audio exceeded the in-memory playback limit. Use shorter text.")
                await accept(chunk["data"])
        if first is None:
            raise OnlineSpeechUnavailable("Edge TTS returned no audio.")
        return EdgeTiming(voice, started, first, monotonic())

    def synthesize(self, text: str, options: SpeechOptions, cancel: Cancellation) -> SynthesisResult:
        async def collect():
            audio = bytearray()

            async def accept(data):
                audio.extend(data)

            timing = await self._collect(text, options, cancel, accept)
            note("Provider TTS synthesis span", seconds=timing.completed - timing.started, at=timing.started)
            return SynthesisResult(timing.voice, bytes(audio), timing.completed - timing.started,
                                   timing.first_audio - timing.started)
        return _run_online(collect, options.timeout, cancel)

    def speak(
        self, text: str, options: SpeechOptions, cancel: Cancellation, phase: Callable[[str], None],
    ) -> PlaybackResult:
        if self._streaming:
            return self._stream_and_play(text, options, cancel, phase)
        synthesis = self.synthesize(text, options, cancel)
        cancel.check()
        elapsed = play_mp3(synthesis.mp3, cancel, on_start=lambda: phase("playing"))
        return PlaybackResult(synthesis.voice, elapsed, synthesis.synthesis_seconds, synthesis.first_audio_seconds)

    def _stream_and_play(self, text, options, cancel, phase) -> PlaybackResult:
        source = EncodedStream()
        playback = PlaybackTiming()
        synthesis = None

        async def produce() -> EdgeTiming:
            loop = asyncio.get_running_loop()
            with source:
                async with asyncio.timeout(options.timeout) as timer:
                    async def accept(data):
                        # Backpressure is local playback time, not network waiting.
                        remaining = timer.when() - loop.time()
                        timer.reschedule(None)
                        await source.feed(data)
                        timer.reschedule(loop.time() + remaining)

                    return await self._collect(text, options, cancel, accept)

        def network_worker() -> None:
            nonlocal synthesis
            error = None
            try:
                synthesis = asyncio.run(produce())
            except asyncio.CancelledError:
                error = SpeechCancelled("TTS stopped.")
            except TimeoutError:
                error = OnlineSpeechUnavailable("Edge TTS timed out. Check your connection or try shorter text.")
            except SpeechError as exc:
                error = exc
            except Exception:
                error = OnlineSpeechUnavailable("Edge TTS connection failed. Check your network.")
            finally:
                source.finish(error)

        context = copy_context()
        producer = Thread(target=context.run, args=(network_worker,), name="neon-edge-stream", daemon=True)
        try:
            with cancel.wake_on_cancel(source.abort):
                producer.start()
                try:
                    play_stream(source, cancel, self._prebuffer_ms, playback, lambda: phase("playing"))
                except OnlineSpeechUnavailable as exc:
                    if playback.attempted:
                        raise SpeechError(f"{exc} Playback stopped and will not be replayed.") from None
                    raise
                finally:
                    source.abort()
                    # The decoder and audio stream have already closed. A network
                    # transport that stalls during cancellation cannot hold the audio job.
                    producer.join(timeout=0.2)
        except SpeechError:
            cancel.check()
            raise
        if synthesis is None or playback.first_decoded is None or playback.started is None:
            raise SpeechError("Streaming playback ended without complete timing data.")
        note("Provider TTS synthesis span", seconds=synthesis.completed - synthesis.started, at=synthesis.started)
        note("Speaker playback wall span", seconds=playback.seconds, at=playback.started)
        if playback.first_pcm is not None:
            note("Playback requested to first PCM delivered", seconds=playback.first_pcm - playback.started,
                 at=playback.first_pcm)
        return PlaybackResult(
            synthesis.voice, playback.seconds, synthesis.completed - synthesis.started,
            synthesis.first_audio - synthesis.started, playback.first_decoded - synthesis.started,
            playback.started - synthesis.started,
            playback.first_pcm - synthesis.started if playback.first_pcm is not None else None,
            playback.underruns,
            playback.first_pcm,
        )
