"""Offline Hey NEON scoring and the handoff to the existing VAD capture."""

import asyncio
import sys
from collections.abc import Callable
from math import isfinite
from pathlib import Path
from threading import Event
from time import monotonic, perf_counter, thread_time

import psutil

from neon.core.config import WAKE_THRESHOLD_DEFAULT, WAKE_THRESHOLD_MAX, WAKE_THRESHOLD_MIN
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import SAMPLE_WIDTH, Recording
from neon.voice.vad import NoSpeechDetected, SpeechCapture

RATE = 16000
FRAME_SAMPLES = 1280
FRAME_BYTES = FRAME_SAMPLES * SAMPLE_WIDTH
SILENT_FRAME = bytes(FRAME_BYTES)
MODEL_DIR = Path(__file__).resolve().parents[2] / "data" / "wake"
MODEL_FILES = ("hey_neon.onnx", "melspectrogram.onnx", "embedding_model.onnx")


def load_prompt():
    try:
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit import PromptSession
        from prompt_toolkit.patch_stdout import patch_stdout
    except ImportError:
        raise AudioError("The interactive voice prompt is unavailable. Install requirements.txt.") from None

    class VoicePrompt(PromptSession):
        def __init__(self, **kwargs):
            if sys.platform == "win32":
                from prompt_toolkit.output.win32 import NoConsoleScreenBufferError

                try:
                    super().__init__(**kwargs)
                except NoConsoleScreenBufferError:
                    raise AudioError("The voice prompt needs an interactive Windows terminal.") from None
            else:
                super().__init__(**kwargs)

        async def prompt_async(self, *args, **kwargs):
            with create_app_session(input=self.app.input, output=self.app.output), patch_stdout():
                return await super().prompt_async(*args, **kwargs)

    return VoicePrompt


def load_detector():
    if not all((MODEL_DIR / filename).is_file() for filename in MODEL_FILES):
        raise AudioError("The local Hey NEON ONNX model files are missing. See README.md for wake-word setup.")
    try:
        import numpy as np
        from openwakeword.model import Model
    except (ImportError, OSError):
        raise AudioError("The wake-word runtime is unavailable. Install requirements-wake.txt.") from None
    try:
        model = Model(
            wakeword_models=[str(MODEL_DIR / MODEL_FILES[0])], inference_framework="onnx",
            melspec_model_path=str(MODEL_DIR / MODEL_FILES[1]),
            embedding_model_path=str(MODEL_DIR / MODEL_FILES[2]), ncpu=1,
        )
    except Exception:
        raise AudioError("The local Hey NEON model could not be loaded. Check the three ONNX files.") from None

    def score(frame: bytes) -> float:
        return float(model.predict(np.frombuffer(frame, dtype="<i2"))["hey_neon"])

    def reset() -> None:
        try:
            model.reset()
            # openWakeWord suppresses its initial predictions while the feature buffer starts up.
            for _ in range(5):
                score(SILENT_FRAME)
        except Exception:
            raise AudioError("The local Hey NEON detector could not reset.") from None

    reset()
    return score, reset, load_prompt()


class WakeDiagnostics:
    def __init__(self, threshold: float = WAKE_THRESHOLD_DEFAULT) -> None:
        self.threshold = threshold
        self.activations = 0
        self.frames = 0
        self.overflows = 0
        self.queue_drops = 0
        self.stream_opens = 0
        self.device: str | None = None
        self.cpu_seconds = 0.0
        self.last_score: float | None = None
        self.latest_score: float | None = None
        self.last_latency = 0.0

    def describe(self) -> str:
        rss = psutil.Process().memory_info().rss / (1024 * 1024)
        last = "none" if self.last_score is None else (
            f"score {self.last_score:.3f}, {self.last_latency * 1000:.1f} ms after scoring frame ended"
        )
        latest = "none" if self.latest_score is None else f"{self.latest_score:.3f}"
        return (f"Activation threshold: {self.threshold:.3f} | Latest score: {latest} | "
                f"Activations this session: {self.activations} | Last activation: {last}\n"
                f"Scored frames: {self.frames} | Scoring thread CPU: {self.cpu_seconds:.3f} s | Process RSS: {rss:.1f} MiB\n"
                f"Selected mic: {self.device or 'none yet'} | Stream opens: {self.stream_opens} | "
                f"Input overflow events: {self.overflows} | Queue drops: {self.queue_drops}")


def pcm_levels(frame: bytes) -> tuple[float, float]:
    import numpy as np

    samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768
    return float(np.sqrt(np.mean(samples**2))), float(np.max(np.abs(samples)))


class WakeCalibration:
    """Measure peak scores on one stream, using ordinary speech and six separate phrases."""

    def __init__(self, report: Callable[[str], None]) -> None:
        self.report = report
        self.windows = [
            (100, "Speak ordinary sentences aloud for 8 seconds. Avoid the wake phrase."),
            (25, "Pause for 2 seconds."),
            *[(50, f"Attempt {index}/6. Say Hey NEON once now, then pause.") for index in range(1, 7)],
        ]
        self.index = 0
        self.frames = 0
        self.maximum = 0.0
        self.peak = 0.0
        self.negative = 0.0
        self.positives: list[float] = []

    def observe(self, score: float, frame: bytes) -> bool:
        if not isfinite(score):
            raise AudioError("The wake detector returned an invalid calibration score.")
        if self.frames == 0:
            self.report(self.windows[self.index][1])
        self.maximum = max(self.maximum, score)
        self.peak = max(self.peak, pcm_levels(frame)[1])
        self.frames += 1
        if self.frames < self.windows[self.index][0]:
            return False
        if self.index < 2:
            self.negative = max(self.negative, self.maximum)
        else:
            self.positives.append(self.maximum)
            self.report(f"Peak score {self.maximum:.3f} | Mic peak {self.peak:.2%} FS")
        self.index += 1
        self.frames = 0
        self.maximum = self.peak = 0.0
        return self.index == len(self.windows)

    def recommendation(self, threshold: float) -> str:
        hits = sum(score >= threshold for score in self.positives)
        summary = f"{hits}/6 at threshold {threshold:.3f}. Ordinary speech/pause peak {self.negative:.3f}."
        # Leave margin above the observed negatives and below the weakest phrase.
        lower = max(WAKE_THRESHOLD_MIN, self.negative + 0.05)
        upper = min(WAKE_THRESHOLD_MAX, min(self.positives) - 0.05)
        if lower > upper:
            return f"{summary} No threshold with enough separation. Check the mic and repeat at normal volume."
        proposed = min(max(threshold, lower), upper)
        return f"{summary} Suggested session command: /voice wake sensitivity {proposed:.3f}"


class WakeCapture:
    def __init__(
        self, score: Callable[[bytes], float], stop: Event, diagnostics: WakeDiagnostics, *,
        debug: Callable[[str], None] | None = None, on_detection: Callable[[], None] | None = None,
        observe: Callable[[float, bytes], bool] | None = None,
    ) -> None:
        self.score = score
        self.stop = stop
        self.diagnostics = diagnostics
        self.pending = bytearray()
        self.detected = False
        self.debug = debug
        self.on_detection = on_detection
        self.observe = observe
        self.observation_complete = False
        self._next_report = monotonic() + 1
        self._window_score = self._window_rms = self._window_peak = 0.0

    def check_cancelled(self) -> None:
        if self.stop.is_set():
            raise RecordingCancelled("Wake capture cancelled. Audio discarded.")

    def feed(self, data: bytes, end_at: float, speech: SpeechCapture) -> None:
        if self.detected:
            speech.feed(memoryview(data), None, end_at=end_at)
            return
        self.pending.extend(data)
        while len(self.pending) >= FRAME_BYTES:
            self.check_cancelled()
            frame = bytes(self.pending[:FRAME_BYTES])
            del self.pending[:FRAME_BYTES]
            started = thread_time()
            try:
                score = self.score(frame)
            except Exception:
                raise AudioError("Local Hey NEON scoring failed. Wake listening has stopped.") from None
            finally:
                self.diagnostics.cpu_seconds += thread_time() - started
                self.diagnostics.frames += 1
            self.check_cancelled()
            self.diagnostics.latest_score = score if isfinite(score) else None
            if self.observe is not None:
                if self.observe(score, frame):
                    self.observation_complete = True
                    self.stop.set()
                    self.check_cancelled()
                continue
            if self.debug is not None:
                rms, peak = pcm_levels(frame)
                if isfinite(score):
                    self._window_score = max(self._window_score, score)
                self._window_rms = max(self._window_rms, rms)
                self._window_peak = max(self._window_peak, peak)
                if monotonic() >= self._next_report or score >= self.diagnostics.threshold:
                    self.debug(
                        f"Wake score {score:.3f} (window max {self._window_score:.3f}) | "
                        f"Mic RMS max {self._window_rms:.2%} FS | Peak {self._window_peak:.2%} FS | "
                        f"Frames {self.diagnostics.frames} | Threshold {self.diagnostics.threshold:.3f} | "
                        f"Overflows {self.diagnostics.overflows} | Queue drops {self.diagnostics.queue_drops}"
                    )
                    self._next_report = monotonic() + 1
                    self._window_score = self._window_rms = self._window_peak = 0.0
            if isfinite(score) and score >= self.diagnostics.threshold:
                self.detected = True
                self.diagnostics.activations += 1
                self.diagnostics.last_score = score
                self.diagnostics.last_latency = max(0, perf_counter() - end_at + len(self.pending) / (RATE * SAMPLE_WIDTH))
                if self.on_detection is not None:
                    self.on_detection()
                # Keep the detection frame and any following bytes already in this callback.
                speech.feed(memoryview(frame + self.pending), None, end_at=end_at)
                self.pending.clear()
                return


async def prompt_or_record(
    prompt, listen: Callable[[Event], Recording | None], ready: Callable[[], bool], *, followup: bool = False,
) -> str | Recording:
    """Keep terminal input on the main thread and join microphone capture before returning."""
    stop = Event()

    def capture() -> Recording | None:
        try:
            while not stop.is_set():
                if not ready():
                    stop.wait(0.05)
                    continue
                try:
                    return listen(stop)
                except NoSpeechDetected:
                    if followup:
                        return None
        except RecordingCancelled:
            pass
        return None

    typed = asyncio.create_task(prompt.prompt_async("You (follow-up or command)> " if followup else "You> "))
    audio = asyncio.create_task(asyncio.to_thread(capture))
    try:
        await asyncio.wait((typed, audio), return_when=asyncio.FIRST_COMPLETED)
        return typed.result().strip() if typed.done() else (audio.result() or "")
    finally:
        stop.set()
        typed.cancel()
        await asyncio.gather(typed, audio, return_exceptions=True)
