"""Measure the explicit interruption handoff without monitoring the microphone."""

from time import perf_counter

import psutil

from neon.voice.errors import AudioError


class BargeMetrics:
    def __init__(self) -> None:
        self.requests = 0
        self.cleanup_timeouts = 0
        self.cancel_seconds: float | None = None
        self.cpu_seconds = 0.0
        self.rss_delta = 0

    def cancel(self, jobs) -> None:
        if jobs.status in ("idle", "listing voices"):
            raise AudioError("There is no active speech to interrupt.")
        started = perf_counter()
        process = psutil.Process()
        rss = process.memory_info().rss
        cpu = process.cpu_times()
        if not jobs.stop():
            raise AudioError("Speech already finished.")
        self.requests += 1
        jobs.wait(2)
        closed = jobs.status == "idle"
        self.cancel_seconds = perf_counter() - started if closed else None
        after = process.cpu_times()
        self.cpu_seconds = (after.user + after.system) - (cpu.user + cpu.system)
        self.rss_delta = process.memory_info().rss - rss
        if not closed:
            self.cleanup_timeouts += 1
            raise AudioError("Speech is still closing. Wait for it to finish before recording.")

    def describe(self) -> str:
        if self.requests == 0:
            last = "no samples"
        elif self.cancel_seconds is None:
            last = "cleanup timed out"
        else:
            last = f"{self.cancel_seconds * 1000:.1f} ms (300 ms target)"
        return (
            f"Speech detection latency: unavailable in manual mode | Acoustic triggers: disabled\n"
            f"Interrupt requests: {self.requests} | Cleanup timeouts: {self.cleanup_timeouts} | Last cancellation: {last}\n"
            f"Last cancellation process CPU: {self.cpu_seconds * 1000:.1f} ms | Process RSS change: {self.rss_delta / 1024:+.0f} KiB"
        )
