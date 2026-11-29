"""Explicit, bounded microphone capture using a raw input callback."""

from collections.abc import Callable
from dataclasses import replace
from math import floor, isfinite
from queue import Empty, Full, Queue
from threading import Event, Lock
from time import monotonic, perf_counter
from typing import TYPE_CHECKING

from neon.core.config import Settings
from neon.utils.timing import measure
from neon.voice.devices import load_backend, select_input_device, validate_input_format
from neon.voice.errors import AudioError, RecordingCancelled, backend_error
from neon.voice.models import CHANNELS, SAMPLE_WIDTH, Recording
from neon.voice.vad import SUPPORTED_RATES, SpeechCapture, create_detector

if TYPE_CHECKING:
    from neon.voice.wake import WakeCapture


class AudioRecorder:
    def __init__(self, settings: Settings, *, backend=None):
        self._settings = settings
        self._backend = backend
        self._enabled = settings.NEON_VOICE_ENABLED
        self._muted = False
        self._lock = Lock()
        self._wake: Event | None = None
        self._cancelled = False

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = enabled
            if not enabled:
                self._cancel_active()

    def cancel(self) -> None:
        with self._lock:
            self._cancel_active()

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self._muted = muted
            if muted:
                self._cancel_active()

    def _cancel_active(self) -> None:
        if self._wake is not None:
            self._cancelled = True
            self._wake.set()

    def _check_cancelled(self, stop: Event | None = None) -> None:
        if self._cancelled or (stop is not None and stop.is_set()):
            raise RecordingCancelled("Recording cancelled. Audio discarded.")

    def record(
        self, seconds: float | None = None, *, before_start: Callable[[float], None] | None = None, vad: bool = False,
        wake_capture: "WakeCapture | None" = None,
        speech_start_timeout: float | None = None, stop: Event | None = None,
    ) -> Recording:
        vad = vad or wake_capture is not None or speech_start_timeout is not None
        with self._lock:
            if not self._enabled:
                raise AudioError("Voice is disabled. Use /voice on to enable recording for this session.")
            if self._muted:
                raise AudioError("Microphone muted. Press F9 to unmute.")
            if self._wake is not None:
                raise AudioError("A recording is already active.")
            self._cancelled = False
            wake = self._wake = Event()
        try:
            self._check_cancelled(stop)
            recording = self._capture(wake, seconds, before_start, vad=vad, wake_capture=wake_capture,
                                      speech_start_timeout=speech_start_timeout, stop=stop)
            if wake_capture is not None or speech_start_timeout is not None:
                recording = replace(recording, capture_ended_at=perf_counter())
            with self._lock:
                self._check_cancelled(stop)
                self._wake = None
                return recording
        except KeyboardInterrupt:
            raise RecordingCancelled("Recording cancelled. Audio discarded.") from None
        finally:
            with self._lock:
                if self._wake is wake:
                    self._wake = None

    def _capture(
        self, wake: Event, seconds: float | None, before_start: Callable[[float], None] | None, *, vad: bool,
        wake_capture: "WakeCapture | None" = None,
        speech_start_timeout: float | None = None, stop: Event | None = None,
    ) -> Recording:
        settings = self._settings
        if seconds is None:
            seconds = min(settings.NEON_VAD_MAX_SECONDS, settings.NEON_AUDIO_MAX_RECORD_SECONDS) if vad else (
                settings.NEON_AUDIO_RECORD_SECONDS
            )
        if not 0.1 <= seconds <= settings.NEON_AUDIO_MAX_RECORD_SECONDS:
            raise AudioError(f"Recording duration must be between 0.1 and {settings.NEON_AUDIO_MAX_RECORD_SECONDS:g} seconds.")
        if vad:
            seconds = min(seconds, settings.NEON_VAD_MAX_SECONDS)
        rate = settings.NEON_AUDIO_SAMPLE_RATE
        if vad and rate not in SUPPORTED_RATES:
            raise AudioError("Voice activity detection supports 8000, 16000, 32000 or 48000 Hz. Set a supported rate or use /voice vad off.")
        speech = SpeechCapture(settings, seconds, create_detector(), start_timeout=speech_start_timeout) if vad else None
        queued = Queue(maxsize=32) if wake_capture is not None else None
        with measure("Microphone discovery and format check"):
            backend = self._backend if self._backend is not None else load_backend()
            device = select_input_device(backend, settings.NEON_MIC_DEVICE)
            if wake_capture is not None:
                wake_capture.diagnostics.device = f"{device.index} {device.name} ({rate} Hz mono)"
            validate_input_format(backend, device, rate)

        pcm = bytearray(0 if speech is not None else floor(seconds * rate) * SAMPLE_WIDTH)
        view = memoryview(pcm)
        used = 0
        failure = None
        last_audio_at = 0.0

        def receive(data, frames, time_info, status):
            nonlocal used, failure, last_audio_at
            if self._cancelled or (stop is not None and stop.is_set()):
                raise backend.CallbackAbort
            if status.input_overflow:
                if wake_capture is not None:
                    wake_capture.diagnostics.overflows += 1
                failure = "Microphone input overflowed. Close other audio apps or try a lower supported sample rate."
                raise backend.CallbackAbort
            if len(data) != frames * SAMPLE_WIDTH:
                failure = "The audio backend returned an invalid PCM block. Check your audio driver."
                raise backend.CallbackAbort
            if queued is not None:
                delay = getattr(time_info, "currentTime", 0) - getattr(time_info, "inputBufferAdcTime", 0)
                duration = frames / rate
                end_at = perf_counter() - max(0, delay - duration) if isfinite(delay) and 0 < delay <= 2 else perf_counter()
                try:
                    queued.put_nowait((bytes(data), end_at))
                except Full:
                    wake_capture.diagnostics.queue_drops += 1
                    failure = "Wake audio processing could not keep up with microphone input."
                    raise backend.CallbackAbort from None
                return
            if speech is not None:
                try:
                    last_audio_at = monotonic()
                    speech.feed(memoryview(data), time_info)
                except Exception:
                    failure = "Voice activity detection failed while processing microphone audio. Use /voice vad off to record by duration."
                    raise backend.CallbackAbort from None
                if speech.reason is not None:
                    raise backend.CallbackStop
                return
            copied = min(len(view) - used, len(data))
            view[used:used + copied] = memoryview(data)[:copied]
            used += copied
            if used == len(view):
                raise backend.CallbackStop

        try:
            try:
                self._check_cancelled(stop)
                with measure("Microphone stream open"):
                    stream = backend.RawInputStream(
                        device=device.index, samplerate=rate, channels=CHANNELS, dtype="int16",
                        callback=receive, finished_callback=wake.set,
                        **({"blocksize": rate // 50} if wake_capture is not None else {}),
                    )
                try:
                    if before_start is not None:
                        before_start(seconds)
                    with self._lock:
                        self._check_cancelled(stop)
                        if wake_capture is not None:
                            wake_capture.check_cancelled()
                        if speech is not None:
                            last_audio_at = monotonic()
                        stream.start()
                    if wake_capture is not None:
                        wake_capture.diagnostics.stream_opens += 1
                        last_audio_at = monotonic()
                        deadline = None
                        while not wake.is_set() and speech.reason is None:
                            wake_capture.check_cancelled()
                            if deadline is not None and monotonic() >= deadline:
                                raise AudioError("Wake question capture timed out.")
                            try:
                                data, end_at = queued.get(timeout=0.05)
                            except Empty:
                                if monotonic() - last_audio_at >= 2:
                                    raise AudioError("Wake microphone stopped delivering audio.") from None
                                continue
                            last_audio_at = monotonic()
                            wake_capture.feed(data, end_at, speech)
                            if wake_capture.detected and deadline is None:
                                deadline = last_audio_at + seconds + 2
                        wake_capture.check_cancelled()
                        if failure:
                            raise AudioError(failure)
                        if wake.is_set():
                            self._check_cancelled()
                            raise AudioError("Wake microphone stopped unexpectedly.")
                        return replace(speech.result(), capture_started_at=speech.estimated_start)
                    # Short blocking waits let Python 3.12 on Windows process Ctrl+C.
                    deadline = monotonic() + seconds + (speech_start_timeout or 0) + 2
                    while not wake.is_set():
                        self._check_cancelled(stop)
                        effective_deadline = min(deadline, last_audio_at + 2) if speech is not None else deadline
                        remaining = effective_deadline - monotonic()
                        if remaining <= 0:
                            break
                        wake.wait(min(remaining, 0.1))
                    finished = wake.is_set()
                finally:
                    with measure("Microphone stream close"):
                        stream.close(ignore_errors=False)
            except AudioError:
                raise
            except Exception as exc:
                self._check_cancelled(stop)
                if wake_capture is not None:
                    raise backend_error(
                        exc, f"Wake microphone stream failed on input {wake_capture.diagnostics.device}. "
                        "Check Windows microphone permissions and use /voice devices to check the selected input."
                    ) from None
                raise backend_error(
                    exc, "Microphone stream failed. Check Windows microphone permissions, "
                    "reconnect the device and check /voice devices."
                ) from None

            self._check_cancelled(stop)
            if failure:
                raise AudioError(failure)
            if not finished:
                raise AudioError("Recording timed out. Check that the microphone is connected and try again.")
            if speech is not None:
                recording = speech.result()
                return replace(recording, capture_started_at=speech.estimated_start) if speech_start_timeout is not None else recording
            if not used:
                raise AudioError("The microphone returned no audio samples. Check the input device in Windows Sound settings.")
            if used != len(view):
                raise AudioError("The microphone stopped before capture completed. Reconnect it and try again.")
            return Recording(rate, bytes(view))
        finally:
            view.release()
            pcm.clear()
            if speech is not None:
                speech.clear()
