"""Speech orchestration and the single cancellable terminal job."""

import re
from collections.abc import Callable
from contextvars import copy_context
from threading import Lock, Thread
from time import monotonic

from neon.core.config import MAX_TTS_TEXT_CHARS as MAX_TEXT_CHARS
from neon.core.config import Settings, TTSProviderName
from neon.utils.timing import note
from neon.voice.tts.base import (
    Cancellation, OnlineSpeechUnavailable, SpeechCancelled, SpeechError, SpeechOptions,
    SpeechProvider, SpeechResult, Voice,
)
from neon.voice.tts.edge import EdgeProvider
from neon.voice.tts.sapi import SapiProvider

_CREDENTIAL = re.compile(
    r"\b(?:password|passwd|token|api[_ -]?key|secret)\s*[:=]\s*\S|"
    r"\bbearer\s+[A-Za-z\d._~-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    re.IGNORECASE,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")


class SpeechService:
    def __init__(self, settings: Settings, providers: dict[str, SpeechProvider] | None = None) -> None:
        self.settings = settings
        self.providers: dict[str, SpeechProvider] = (
            {"edge": EdgeProvider(streaming=settings.NEON_TTS_STREAMING_ENABLED,
                                  prebuffer_ms=settings.NEON_TTS_PREBUFFER_MS),
             "sapi": SapiProvider()} if providers is None else providers
        )

    def check_access(self, name: TTSProviderName, cloud_authorized: bool) -> SpeechProvider:
        provider = self.providers[name]
        if provider.capabilities.online:
            if not self.settings.NEON_TTS_CLOUD_ENABLED:
                raise SpeechError("Online TTS is disabled in configuration. Set NEON_TTS_CLOUD_ENABLED=true and restart, or use SAPI.")
            if not cloud_authorized:
                raise SpeechError("Online TTS is not authorized. Use /voice tts on to approve it for this session.")
        return provider

    def voices(
        self, name: TTSProviderName, timeout: int, cloud_authorized: bool, cancel: Cancellation,
    ) -> tuple[Voice, ...]:
        provider = self.check_access(name, cloud_authorized)
        cancel.check()
        return provider.voices(timeout, cancel)

    def speak(
        self, name: TTSProviderName, text: str, options: SpeechOptions, cloud_authorized: bool,
        cancel: Cancellation, phase: Callable[[str], None], *, allow_fallback: bool = True,
    ) -> SpeechResult:
        started = monotonic()
        provider = self.check_access(name, cloud_authorized)
        if options.pitch and not provider.capabilities.pitch:
            raise SpeechError("This TTS provider does not support pitch control. Set the pitch to 0.")
        cancel.check()
        preparation_started = monotonic()
        text = self._prepare(text)
        preparation = monotonic() - preparation_started

        fallback = False
        phase("synthesizing" if provider.capabilities.online else "starting")
        try:
            playback = provider.speak(text, options, cancel, phase)
        except OnlineSpeechUnavailable:
            cancel.check()
            if not allow_fallback or name != "edge" or not self.settings.NEON_TTS_OFFLINE_FALLBACK_ENABLED:
                raise
            if options.pitch:
                raise SpeechError("Edge failed and SAPI fallback cannot honor a nonzero pitch. Set pitch to 0 to use fallback.") from None
            provider = self.check_access("sapi", cloud_authorized)
            fallback = True
            phase("starting offline fallback")
            playback = provider.speak(text, options.model_copy(update={"voice": "auto"}), cancel, phase)
        cancel.check()
        return SpeechResult(provider.name, playback, preparation, monotonic() - started, fallback)

    def _prepare(self, text: str) -> str:
        text = text.strip()
        if not text:
            raise SpeechError("Supply text with /voice speak <text>.")
        if len(text) > MAX_TEXT_CHARS:
            raise SpeechError(f"TTS text must be {MAX_TEXT_CHARS} characters or fewer.")
        if _CONTROL.search(text):
            raise SpeechError("TTS text contains unsupported control characters.")
        self.check_credentials(text)
        return text

    def check_credentials(self, text: str) -> None:
        keys = (self.settings.GEMINI_API_KEY, self.settings.GROQ_API_KEY, self.settings.OPENROUTER_API_KEY)
        if _CREDENTIAL.search(text) or any(
            (secret := key.get_secret_value().strip()) and secret in text for key in keys if key is not None
        ):
            raise SpeechError("TTS refused text containing a credential.")


class SpeechJobs:
    """Keep the prompt free while always limiting synthesis/playback to one job."""

    def __init__(self, report: Callable[[str], None]) -> None:
        self._report = report
        self._lock = Lock()
        self._worker: Thread | None = None
        self._cancel: Cancellation | None = None
        self._status = "idle"
        self._queued: tuple[Callable, str, Callable | None] | None = None

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def start(
        self, operation: Callable[[Cancellation, Callable[[str], None]], SpeechResult | None], status: str,
        *, finished: Callable[[SpeechResult | None, SpeechError | None], None] | None = None,
        queue_if_busy: bool = False,
    ) -> None:
        with self._lock:
            if self._worker is not None:
                if queue_if_busy and self._queued is None:
                    self._queued = operation, status, finished
                    note("TTS reply", "Queued behind the cancelled preview")
                    return
                raise SpeechError("TTS is busy. Wait for it to finish or use /voice tts stop.")
            self._start_locked(operation, status, finished)

    def _start_locked(self, operation, status, finished) -> None:
        cancel = Cancellation()
        context = copy_context()
        scheduled_at = monotonic()
        worker = Thread(target=context.run, args=(self._run, operation, cancel, finished, scheduled_at),
                        name="neon-tts", daemon=True)
        self._worker, self._cancel, self._status = worker, cancel, status
        try:
            worker.start()
        except RuntimeError:
            self._worker, self._cancel, self._status = None, None, "idle"
            raise SpeechError("Could not start the TTS worker.") from None

    def _run(self, operation, cancel: Cancellation, finished, scheduled_at: float) -> None:
        note("TTS scheduling to worker start", seconds=monotonic() - scheduled_at)
        def phase(status: str) -> None:
            with self._lock:
                if not cancel.cancelled:
                    self._status = status

        result = error = None
        try:
            cancel.check()
            result = operation(cancel, phase)
        except SpeechError as exc:
            error = exc
        except Exception:
            error = SpeechError("TTS failed. Check the selected provider and output device.")
        finally:
            if cancel.cancelled:
                error = SpeechCancelled("TTS stopped.")
            try:
                if finished is not None:
                    finished(result, error)
                elif error is not None:
                    self._report(str(error))
            finally:
                with self._lock:
                    self._worker, self._cancel, self._status = None, None, "idle"
                    queued, self._queued = self._queued, None
                    if queued is not None:
                        try:
                            self._start_locked(*queued)
                        except SpeechError as exc:
                            self._report(str(exc))

    def stop(self) -> bool:
        with self._lock:
            self._queued = None
            if self._cancel is None:
                return False
            self._status = "stopping"
            self._cancel.cancel()
            return True

    def wait(self, timeout: float) -> None:
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join(timeout)
