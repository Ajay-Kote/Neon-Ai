"""Opt-in, metadata-only timing for a single voice interaction."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter


@dataclass(frozen=True)
class Event:
    stage: str
    seconds: float | None
    detail: str = ""
    failed: bool = False
    offset_seconds: float | None = None


@dataclass
class Trace:
    events: list[Event] = field(default_factory=list)
    started_at: float = field(default_factory=perf_counter)
    turn_id: str | None = None


active_trace: ContextVar[Trace | None] = ContextVar("voice_performance", default=None)


def note(stage: str, detail: str = "", *, seconds: float | None = None, failed: bool = False,
         at: float | None = None) -> None:
    trace = active_trace.get()
    if trace is not None and len(trace.events) < 256:
        trace.events.append(Event(stage, seconds, detail, failed, at - trace.started_at if at is not None else None))


def mark(stage: str, *, failed: bool = False) -> None:
    trace = active_trace.get()
    if trace is not None:
        now = perf_counter()
        note(stage, "elapsed from voice trace start", seconds=now - trace.started_at, failed=failed, at=now)


@contextmanager
def measure(stage: str, detail: str = ""):
    if active_trace.get() is None:
        yield
        return
    start = perf_counter()
    failed = True
    try:
        yield
        failed = False
    finally:
        note(stage, detail, seconds=perf_counter() - start, failed=failed, at=start)


def trace_record(events) -> list[dict]:
    """Export stage names and measurements only, with no trace details."""
    return [{"stage": event.stage, "seconds": event.seconds, "offset_seconds": event.offset_seconds,
             "failed": event.failed} for event in events]
