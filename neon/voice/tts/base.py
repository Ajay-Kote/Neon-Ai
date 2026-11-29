"""Speech options, provider contracts and cancellation."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, Lock
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from neon.core.config import TTSLanguage, TTSPitch, TTSRate, TTSTimeout, TTSVoice, TTSVolume


class SpeechError(RuntimeError):
    """A display-safe error from speech synthesis or playback."""


class SpeechCancelled(SpeechError):
    """The current speech operation was stopped."""


class OnlineSpeechUnavailable(SpeechError):
    """An online failure that permits explicitly configured offline fallback."""


@dataclass(frozen=True)
class Capabilities:
    online: bool
    pitch: bool


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    locales: tuple[str, ...]
    gender: str = ""


class SpeechOptions(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    language: TTSLanguage = "auto"
    voice: TTSVoice = "auto"
    rate: TTSRate = 0
    volume: TTSVolume = 100
    pitch: TTSPitch = 0
    timeout: TTSTimeout = 20


@dataclass(frozen=True)
class SynthesisResult:
    voice: Voice
    mp3: bytes = field(repr=False)
    synthesis_seconds: float
    first_audio_seconds: float


@dataclass(frozen=True)
class PlaybackResult:
    voice: Voice
    playback_seconds: float
    synthesis_seconds: float | None = None
    first_audio_seconds: float | None = None
    first_decoded_seconds: float | None = None
    playback_start_seconds: float | None = None
    first_pcm_seconds: float | None = None
    underruns: int | None = None
    first_pcm_at: float | None = None
    first_segment_ended_at: float | None = None


@dataclass(frozen=True)
class SpeechResult:
    provider: str
    playback: PlaybackResult
    preparation_seconds: float
    total_seconds: float
    used_fallback: bool


class Cancellation:
    def __init__(self) -> None:
        self._event = Event()
        self._lock = Lock()
        self._wake: Callable[[], object] | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self.cancelled:
            raise SpeechCancelled("TTS stopped.")

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            if self._wake is not None:
                self._wake()

    @contextmanager
    def wake_on_cancel(self, wake: Callable[[], object]) -> Iterator[None]:
        with self._lock:
            self.check()
            self._wake = wake
        try:
            yield
        finally:
            with self._lock:
                self._wake = None


class SpeechProvider(Protocol):
    name: str
    capabilities: Capabilities

    def voices(self, timeout: int, cancel: Cancellation) -> tuple[Voice, ...]: ...

    def speak(
        self, text: str, options: SpeechOptions, cancel: Cancellation, phase: Callable[[str], None],
    ) -> PlaybackResult: ...
