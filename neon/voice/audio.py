"""Explicit, bounded microphone capture using a raw input callback."""

from collections.abc import Callable
from math import floor
from threading import Event, Lock
from time import monotonic

from neon.core.config import Settings
from neon.voice.devices import load_backend, select_input_device, validate_input_format
from neon.voice.errors import AudioError, RecordingCancelled, backend_error
from neon.voice.models import CHANNELS, SAMPLE_WIDTH, Recording


class AudioRecorder:
    def __init__(self, settings: Settings, *, backend=None):
        self._settings = settings
        self._backend = backend
        self._enabled = settings.NEON_VOICE_ENABLED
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

    def _cancel_active(self) -> None:
        if self._wake is not None:
            self._cancelled = True
            self._wake.set()

    def _check_cancelled(self) -> None:
        if self._cancelled:
            raise RecordingCancelled("Recording cancelled. Audio discarded.")

    def record(
        self, seconds: float | None = None, *, before_start: Callable[[float], None] | None = None,
    ) -> Recording:
        with self._lock:
            if not self._enabled:
                raise AudioError("Voice is disabled. Use /voice on to enable recording for this session.")
            if self._wake is not None:
                raise AudioError("A recording is already active.")
            self._cancelled = False
            wake = self._wake = Event()
        try:
            recording = self._capture(wake, seconds, before_start)
            with self._lock:
                self._check_cancelled()
                self._wake = None
                return recording
        except KeyboardInterrupt:
            raise RecordingCancelled("Recording cancelled. Audio discarded.") from None
        finally:
            with self._lock:
                if self._wake is wake:
                    self._wake = None

    def _capture(self, wake: Event, seconds: float | None, before_start: Callable[[float], None] | None) -> Recording:
        settings = self._settings
        if seconds is None:
            seconds = settings.NEON_AUDIO_RECORD_SECONDS
        if not 0.1 <= seconds <= settings.NEON_AUDIO_MAX_RECORD_SECONDS:
            raise AudioError(f"Recording duration must be between 0.1 and {settings.NEON_AUDIO_MAX_RECORD_SECONDS:g} seconds.")
        rate = settings.NEON_AUDIO_SAMPLE_RATE
        backend = self._backend if self._backend is not None else load_backend()
        device = select_input_device(backend, settings.NEON_MIC_DEVICE)
        validate_input_format(backend, device, rate)

        pcm = bytearray(floor(seconds * rate) * SAMPLE_WIDTH)
        view = memoryview(pcm)
        used = 0
        failure = None

        def receive(data, frames, time_info, status):
            nonlocal used, failure
            if self._cancelled:
                raise backend.CallbackAbort
            if status.input_overflow:
                failure = "Microphone input overflowed. Close other audio apps or try a lower supported sample rate."
                raise backend.CallbackAbort
            if len(data) != frames * SAMPLE_WIDTH:
                failure = "The audio backend returned an invalid PCM block. Check your audio driver."
                raise backend.CallbackAbort
            copied = min(len(view) - used, len(data))
            view[used:used + copied] = memoryview(data)[:copied]
            used += copied
            if used == len(view):
                raise backend.CallbackStop

        try:
            try:
                self._check_cancelled()
                stream = backend.RawInputStream(
                    device=device.index, samplerate=rate, channels=CHANNELS, dtype="int16",
                    callback=receive, finished_callback=wake.set,
                )
                try:
                    if before_start is not None:
                        before_start(seconds)
                    with self._lock:
                        self._check_cancelled()
                        stream.start()
                    # Short blocking waits let Python 3.12 on Windows process Ctrl+C.
                    deadline = monotonic() + seconds + 2
                    while not wake.is_set():
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            break
                        wake.wait(min(remaining, 0.1))
                    finished = wake.is_set()
                finally:
                    stream.close(ignore_errors=False)
            except AudioError:
                raise
            except Exception as exc:
                self._check_cancelled()
                raise backend_error(
                    exc, "Microphone stream failed. Check Windows microphone permissions, "
                    "reconnect the device and check /voice devices."
                ) from None

            self._check_cancelled()
            if failure:
                raise AudioError(failure)
            if not finished:
                raise AudioError("Recording timed out. Check that the microphone is connected and try again.")
            if not used:
                raise AudioError("The microphone returned no audio samples. Check the input device in Windows Sound settings.")
            if used != len(view):
                raise AudioError("The microphone stopped before capture completed. Reconnect it and try again.")
            return Recording(rate, bytes(view))
        finally:
            view.release()
            pcm.clear()
