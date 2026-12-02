"""In-memory PCM results and amplitude diagnostics."""

import io
import wave
from dataclasses import dataclass, field
from math import sqrt

CHANNELS = 1
SAMPLE_WIDTH = 2
LOW_SIGNAL_RMS = 64


@dataclass(frozen=True)
class AudioDiagnostics:
    peak: int
    rms: float
    low_signal: bool
    clipping: bool


@dataclass(frozen=True)
class SpeechDetection:
    stop_reason: str
    detected_after: float | None
    voiced_seconds: float
    trailing_seconds: float
    estimated_end_at: float | None = field(default=None, repr=False)
    processing_seconds: float | None = None


@dataclass(frozen=True)
class Recording:
    """Mono signed 16-bit PCM in native byte order."""

    sample_rate: int
    pcm: bytes = field(repr=False)
    speech_detection: SpeechDetection | None = None
    capture_started_at: float | None = field(default=None, kw_only=True, repr=False, compare=False)
    capture_ended_at: float | None = field(default=None, kw_only=True, repr=False, compare=False)
    channels: int = field(default=CHANNELS, init=False)
    sample_width: int = field(default=SAMPLE_WIDTH, init=False)

    @property
    def size_bytes(self) -> int:
        return len(self.pcm)

    @property
    def sample_count(self) -> int:
        return self.size_bytes // self.sample_width

    @property
    def duration(self) -> float:
        return self.sample_count / self.sample_rate

    def wav_bytes(self) -> bytes:
        with io.BytesIO() as output:
            with wave.open(output, "wb") as wav:
                wav.setparams((self.channels, self.sample_width, self.sample_rate, 0, "NONE", "not compressed"))
                wav.writeframes(self.pcm)
            return output.getvalue()

    def diagnostics(self) -> AudioDiagnostics:
        peak = 0
        squares = 0
        clipping = False
        for sample in memoryview(self.pcm).cast("h"):
            peak = max(peak, abs(sample))
            squares += sample * sample
            clipping |= sample in (-32768, 32767)
        rms = sqrt(squares / self.sample_count) if self.sample_count else 0.0
        return AudioDiagnostics(peak, rms, rms < LOW_SIGNAL_RMS, clipping)
