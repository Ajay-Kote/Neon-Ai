"""Provider-independent transcription contract and cloud consent."""

from dataclasses import InitVar, dataclass, field
from functools import cached_property
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from neon.core.config import STTLanguage
from neon.voice.models import CHANNELS, SAMPLE_WIDTH, AudioDiagnostics, Recording
from neon.utils.timing import measure, note


class TranscriptionError(RuntimeError):
    """A transcription error safe to display in the terminal."""


class TranscriptionCancelled(TranscriptionError):
    """A local interrupt stopped the synchronous transcription."""


class CloudConsent:
    """Session-scoped permission to use a Free-plan account for audio uploads."""

    def __init__(self) -> None:
        self._granted = False

    @property
    def granted(self) -> bool:
        return self._granted

    def grant(self, *, free_plan_confirmed: bool, upload_approved: bool) -> None:
        self._granted = free_plan_confirmed is True and upload_approved is True

    def revoke(self) -> None:
        self._granted = False

    def require(self) -> None:
        if not self.granted:
            raise TranscriptionError("Cloud transcription is disabled. Use /voice stt on to authorize it.")


class TranscriptionResult(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    text: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)] = Field(repr=False)
    provider: str
    model: str
    requested_language: STTLanguage
    detected_language: str | None = None
    audio_duration: float = Field(gt=0, allow_inf_nan=False)
    latency_seconds: float = Field(ge=0, allow_inf_nan=False)
    normalized_text: str | None = Field(default=None, repr=False)
    normalization_latency_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    normalization_status: Literal["not_requested", "unchanged", "normalized", "failed"] = "not_requested"

    @property
    def original_text(self) -> str:
        """The provider transcript, with the existing outer whitespace trimming."""
        return self.text

    @property
    def display_text(self) -> str:
        return self.normalized_text if self.normalized_text is not None else self.original_text


class SpeechToTextProvider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def validate_configuration(self) -> None: ...

    def transcribe(
        self, audio: "TranscriptionAudio", *, language: STTLanguage, consent: CloudConsent,
    ) -> TranscriptionResult: ...


@dataclass(frozen=True, kw_only=True)
class TranscriptionAudio:
    """A recording that passed local format, duration and signal checks."""

    recording: Recording
    max_seconds: InitVar[float]
    diagnostics: AudioDiagnostics = field(init=False, repr=False)

    def __post_init__(self, max_seconds: float) -> None:
        recording = self.recording
        if (
            type(recording.sample_rate) is not int
            or not 8000 <= recording.sample_rate <= 48000
            or recording.channels != CHANNELS
            or recording.sample_width != SAMPLE_WIDTH
            or not isinstance(recording.pcm, bytes)
            or recording.size_bytes % SAMPLE_WIDTH
        ):
            raise TranscriptionError(
                "Unsupported audio. Use mono 16-bit PCM between 8000 and 48000 Hz. No audio was uploaded."
            )
        if not recording.sample_count:
            raise TranscriptionError("Recording is empty. Check the microphone and try again. No audio was uploaded.")
        if recording.duration < 0.01:
            raise TranscriptionError("Recording is too short. Try again. No audio was uploaded.")
        self.require_limit(max_seconds)
        diagnostics = recording.diagnostics()
        object.__setattr__(self, "diagnostics", diagnostics)
        note("Input signal", f"Peak {diagnostics.peak}; RMS {diagnostics.rms:.1f}; clipping {diagnostics.clipping}")
        if diagnostics.low_signal:
            raise TranscriptionError(
                "Insufficient audio signal. Speak closer to the microphone and try again. No audio was uploaded."
            )

    def require_limit(self, max_seconds: float) -> None:
        recording = self.recording
        if recording.size_bytes > int(max_seconds * recording.sample_rate) * SAMPLE_WIDTH:
            raise TranscriptionError(
                "Recording exceeds the configured audio limit. Shorten it and try again. No audio was uploaded."
            )

    @cached_property
    def wav(self) -> bytes:
        with measure("WAV preparation"):
            return self.recording.wav_bytes()
