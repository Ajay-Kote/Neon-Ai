"""Bounded, session-only summaries of successful and unsuccessful voice turns."""

from collections import deque
from dataclasses import dataclass
from math import ceil
from statistics import mean, median
from threading import Lock

from neon.utils.timing import Event, trace_record


@dataclass(frozen=True)
class Sample:
    outcome: str
    timings: tuple[tuple[str, float], ...]
    events: tuple[Event, ...]
    turn_id: str | None = None

    @property
    def requests(self) -> int | None:
        count = sum(event.stage == "Model request" for event in self.events)
        return count if count or not any(event.stage == "Agent model round" for event in self.events) else None

    def describe(self) -> str:
        lines = [f"Outcome: {self.outcome}", f"Measured model requests: {self.requests if self.requests is not None else 'unavailable'}"]
        lines.extend(f"{label}: {seconds:.3f} s" for label, seconds in self.timings)
        for event in self.events:
            elapsed = f" · {event.seconds:.3f} s" if event.seconds is not None else ""
            detail = f" · {event.detail}" if event.detail else ""
            lines.append(f"{event.stage}{detail}{elapsed}{' · failed' if event.failed else ''}")
        return "\n".join(lines)

    def record(self) -> dict:
        return {"outcome": self.outcome, "turn_id": self.turn_id, "timings_seconds": dict(self.timings),
                "events": trace_record(self.events)}


class PerformanceHistory:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._samples: deque[Sample] = deque(maxlen=capacity)
        self._lock = Lock()

    def append(self, sample: Sample) -> None:
        with self._lock:
            self._samples.append(sample)

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()

    def last(self) -> Sample | None:
        with self._lock:
            return self._samples[-1] if self._samples else None

    def summary(self) -> str:
        with self._lock:
            samples = tuple(self._samples)
        completed = [sample for sample in samples if sample.outcome.startswith("Completed")
                     or sample.outcome in {"Verified", "Verified (text only)"}]
        recovered = sum(sample.outcome.startswith("Recovered") for sample in samples)
        partial = sum(sample.outcome.startswith("Partially completed") for sample in samples)
        cancelled = sum(sample.outcome.startswith(("Cancelled", "Spoken reply cancelled")) for sample in samples)
        failed = len(samples) - len(completed) - cancelled - recovered - partial
        lines = [
            f"Retained: {len(samples)}/{self.capacity} | Completed: {len(completed)} | Failed: {failed} | "
            f"Cancelled: {cancelled} | Recovered: {recovered} | Partially completed: {partial}",
            "Latency averages use completed interactions only. Missing stages are excluded.",
        ]
        totals = sorted(dict(sample.timings)["Total"] for sample in completed)
        if totals:
            lines.append(
                f"Total (n={len(totals)}): average {mean(totals):.3f} s, median {median(totals):.3f} s, "
                f"min {totals[0]:.3f} s, max {totals[-1]:.3f} s"
            )
            if len(totals) >= 20:
                lines.append(f"P95 (nearest rank, n={len(totals)}): {totals[ceil(.95 * len(totals)) - 1]:.3f} s")
        for label in ("Recording", "STT", "AI processing", "TTS synthesis", "Playback",
                      "Recording end to playback start", "Estimated speech end to playback start"):
            values = [seconds for sample in completed for stage, seconds in sample.timings if stage == label]
            lines.append(f"{label}: {f'{mean(values):.3f} s (n={len(values)})' if values else 'unavailable'}")
        counts = [sample.requests for sample in completed if sample.requests is not None]
        lines.append(f"Average model requests: {f'{mean(counts):.2f} (n={len(counts)})' if counts else 'unavailable'}")
        return "\n".join(lines)
