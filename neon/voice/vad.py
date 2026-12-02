"""Local WebRTC endpoint detection for one explicit microphone capture."""

from collections import deque
from math import ceil, floor, isfinite
from time import perf_counter

from neon.core.config import Settings
from neon.utils.timing import active_trace
from neon.voice.errors import AudioError
from neon.voice.models import Recording, SAMPLE_WIDTH, SpeechDetection

FRAME_MS = 20
FRAME_SECONDS = FRAME_MS / 1000
START_FRAMES = 3
SUPPORTED_RATES = (8000, 16000, 32000, 48000)


class NoSpeechDetected(AudioError):
    def __init__(self, diagnostics: SpeechDetection) -> None:
        super().__init__("No sustained speech detected. Nothing was uploaded. Speak after the notice and try again.")
        self.diagnostics = diagnostics


def create_detector():
    try:
        import webrtcvad
        return webrtcvad.Vad(2)
    except (ImportError, OSError):
        raise AudioError("WebRTC VAD is unavailable. Install requirements.txt or use /voice vad off.") from None


class SpeechCapture:
    def __init__(self, settings: Settings, max_seconds: float, detector, *, start_timeout: float | None = None) -> None:
        self.rate = settings.NEON_AUDIO_SAMPLE_RATE
        self.detector = detector
        self.frame_bytes = self.rate * FRAME_MS // 1000 * SAMPLE_WIDTH
        self.separate_window = start_timeout is not None
        self.start_frames = ceil((settings.NEON_VAD_START_TIMEOUT_SECONDS if start_timeout is None else start_timeout) * 1000 / FRAME_MS)
        self.trailing_frames = ceil(settings.NEON_VAD_TRAILING_MS / FRAME_MS)
        self.min_voiced_frames = ceil(settings.NEON_VAD_MIN_SPEECH_MS / FRAME_MS)
        self.max_frames = floor(max_seconds * 1000 / FRAME_MS)
        if self.max_frames < self.min_voiced_frames:
            raise AudioError("The recording maximum is shorter than the VAD minimum speech duration. Adjust it or use /voice vad off.")
        pre_roll = ceil(settings.NEON_VAD_PREROLL_MS / FRAME_MS) + START_FRAMES
        self.history = deque(maxlen=min(pre_roll, self.max_frames) if self.separate_window else pre_roll)
        self.partial = bytearray()
        self.pcm = bytearray()
        self.frames = 0
        self.streak = 0
        self.voiced = 0
        self.detected: int | None = None
        self.last_voice = 0
        self.reason: str | None = None
        self.estimated_start: float | None = None
        self.processing_seconds = 0.0 if active_trace.get() is not None else None

    def feed(self, data: memoryview, time_info, *, end_at: float | None = None) -> None:
        if self.estimated_start is None:
            duration = len(data) / (self.rate * SAMPLE_WIDTH)
            if end_at is None:
                try:
                    delay = time_info.currentTime - time_info.inputBufferAdcTime
                except (AttributeError, TypeError):
                    delay = -1
                self.estimated_start = perf_counter() - (delay if isfinite(delay) and 0 < delay <= 2 else duration)
            else:
                self.estimated_start = end_at - duration
        offset = 0
        while offset < len(data) and self.reason is None:
            count = min(self.frame_bytes - len(self.partial), len(data) - offset)
            self.partial.extend(data[offset:offset + count])
            offset += count
            if len(self.partial) == self.frame_bytes:
                self._frame(bytes(self.partial))
                self.partial.clear()

    def _frame(self, frame: bytes) -> None:
        if self.processing_seconds is None:
            voiced = self.detector.is_speech(frame, self.rate)
        else:
            started = perf_counter()
            voiced = self.detector.is_speech(frame, self.rate)
            self.processing_seconds += perf_counter() - started
        self.frames += 1
        self.history.append(frame)
        if self.detected is None:
            self.streak = self.streak + 1 if voiced else 0
            if self.streak >= START_FRAMES:
                self.detected = self.last_voice = self.frames
                self.voiced = self.streak
                self.pcm.extend(b"".join(self.history))
        else:
            self.pcm.extend(frame)
            if voiced:
                self.voiced += 1
                self.last_voice = self.frames
            elif self.frames - self.last_voice >= self.trailing_frames:
                if self.voiced >= self.min_voiced_frames:
                    self.reason = "trailing silence"
                else:
                    # Drop short bursts and continue looking for sustained speech.
                    self.detected = None
                    self.streak = 0
                    self.pcm.clear()
        if self.reason is None:
            captured_frames = len(self.pcm) // self.frame_bytes if self.separate_window else self.frames
            if captured_frames >= self.max_frames:
                self.reason = "maximum duration"
            elif self.detected is None and self.frames >= self.start_frames:
                self.reason = "speech start timeout"

    def result(self) -> Recording:
        if self.reason is None:
            raise AudioError("The microphone stopped before VAD capture completed. Reconnect it and try again.")
        diagnostics = SpeechDetection(
            self.reason,
            self.detected * FRAME_SECONDS if self.detected is not None else None,
            self.voiced * FRAME_SECONDS,
            (self.frames - self.last_voice) * FRAME_SECONDS if self.last_voice else 0.0,
            self.estimated_start + self.last_voice * FRAME_SECONDS if self.last_voice and self.estimated_start is not None else None,
            self.processing_seconds,
        )
        if self.detected is None or self.voiced < self.min_voiced_frames:
            raise NoSpeechDetected(diagnostics)
        return Recording(self.rate, bytes(self.pcm), diagnostics)

    def clear(self) -> None:
        self.partial.clear()
        self.pcm.clear()
        self.history.clear()
