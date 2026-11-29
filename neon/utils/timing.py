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


@dataclass
class Trace:
    events: list[Event] = field(default_factory=list)


active_trace: ContextVar[Trace | None] = ContextVar("voice_performance", default=None)


def note(stage: str, detail: str = "", *, seconds: float | None = None, failed: bool = False) -> None:
    trace = active_trace.get()
    if trace is not None and len(trace.events) < 256:
        trace.events.append(Event(stage, seconds, detail, failed))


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
        note(stage, detail, seconds=perf_counter() - start, failed=failed)
