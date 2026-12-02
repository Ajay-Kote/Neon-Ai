"""Decode and play a bounded Edge audio clip in memory."""

from collections.abc import Callable
from contextlib import closing
from threading import Event
from time import monotonic, perf_counter

from neon.utils.timing import active_trace, measure, note
from neon.voice.tts.base import Cancellation, SpeechError

MAX_PLAYBACK_SECONDS = 90
MAX_PCM_BYTES = 24 * 1024 * 1024


def output_backend():
    try:
        import miniaudio
        import sounddevice
    except (ImportError, OSError):
        raise SpeechError("TTS playback is unavailable. Install requirements.txt and check Windows audio drivers.") from None

    try:
        device = sounddevice.query_devices(kind="output")
        rate = int(device["default_samplerate"])
        channels = min(2, device["max_output_channels"])
        if not 8000 <= rate <= 192000 or channels < 1:
            raise ValueError("Unsupported output format.")
    except Exception:
        raise SpeechError("No compatible Windows output device. Check the default speaker or headset.") from None
    return miniaudio, sounddevice, rate, channels


def play_mp3(audio: bytes, cancel: Cancellation, *, on_start: Callable[[], None] | None = None) -> float:
    cancel.check()
    miniaudio, sounddevice, rate, channels = output_backend()
    try:
        bytes_per_second = 2 * rate * channels
        limit = min(MAX_PLAYBACK_SECONDS * bytes_per_second, MAX_PCM_BYTES)
        samples = bytearray()
        with measure("TTS audio decoding"), closing(
            miniaudio.stream_memory(audio, nchannels=channels, sample_rate=rate)
        ) as decoder:
            for chunk in decoder:
                cancel.check()
                block = memoryview(chunk).cast("B")
                if len(block) > limit - len(samples):
                    raise SpeechError("Synthesized audio exceeded the playback limit. Use shorter text.")
                samples.extend(block)
        pcm = memoryview(samples)
        duration = len(pcm) / bytes_per_second
    except SpeechError:
        raise
    except Exception:
        cancel.check()
        raise SpeechError("Could not decode the synthesized audio.") from None
    if not duration:
        raise SpeechError("Synthesized audio was empty.")

    finished = Event()
    position = 0
    profiling = active_trace.get() is not None
    first_pcm = None

    def output(data, frames, time_info, status):
        nonlocal first_pcm, position
        if cancel.cancelled:
            raise sounddevice.CallbackAbort
        out = memoryview(data)
        copied = min(len(out), len(pcm) - position)
        out[:copied] = pcm[position:position + copied]
        position += copied
        if profiling and copied and first_pcm is None:
            first_pcm = perf_counter()
        if copied < len(out):
            out[copied:] = bytes(len(out) - copied)
        if position == len(pcm):
            raise sounddevice.CallbackStop

    try:
        with cancel.wake_on_cancel(finished.set):
            with measure("Speaker stream open"):
                stream = sounddevice.RawOutputStream(
                    samplerate=rate, channels=channels, dtype="int16",
                    callback=output, finished_callback=finished.set,
                )
            try:
                cancel.check()
                started = monotonic()
                requested = perf_counter()
                with measure("Speaker stream start"):
                    stream.start()
                if on_start is not None:
                    on_start()
                completed = finished.wait(duration + 5)
                elapsed = monotonic() - started
            finally:
                # PortAudio close aborts a stream that is still active.
                stream.close(ignore_errors=False)
        if first_pcm is not None:
            note("Playback requested to first PCM delivered", seconds=first_pcm - requested, at=first_pcm)
        note("Speaker playback wall span", seconds=elapsed, at=requested)
        cancel.check()
        if not completed or position != len(pcm):
            raise SpeechError("Speaker playback stopped early or timed out. Check the Windows output device.")
        return elapsed
    except SpeechError:
        raise
    except Exception:
        cancel.check()
        raise SpeechError("Could not play TTS audio. Check the default Windows output device.") from None
