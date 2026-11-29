"""Voice-only budget shared by model attempts, retries and provider routing."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic

import httpx

from neon.llm.base import ProviderError
from neon.utils.timing import note

RETRYABLE = frozenset({"timeout", "network", "transient", "overload"})
BACKOFF = 0.150


class VoiceDeadlineExceeded(ProviderError):
    def __init__(self) -> None:
        super().__init__("Voice AI request budget expired. Try again or adjust the voice AI timeout.", "timeout")


@dataclass
class VoiceBudget:
    attempt_limit: float
    deadline: float
    retries_remaining: int
    prefer_fallback: bool = False

    def remaining(self) -> float:
        return self.deadline - monotonic()

    def check(self) -> None:
        if self.remaining() < 0.001:
            note("Voice AI deadline", "exhausted", failed=True)
            raise VoiceDeadlineExceeded()

    def timeout(self) -> float:
        self.check()
        return min(self.attempt_limit, max(0.001, self.remaining()))

    def retry_delay(self, category: str, *, retry_after: float | None) -> float | None:
        if (category not in RETRYABLE or retry_after is not None or self.prefer_fallback
                or not self.retries_remaining or self.remaining() <= BACKOFF):
            return None
        self.retries_remaining -= 1
        return BACKOFF


voice_budget: ContextVar[VoiceBudget | None] = ContextVar("voice_ai_budget", default=None)


@contextmanager
def voice_request_budget(attempt: float, total: float, retries: int):
    budget = VoiceBudget(attempt, monotonic() + total, retries)
    token = voice_budget.set(budget)
    try:
        note("Voice AI budget", f"{total:g} s total · {attempt:g} s per attempt · {retries} retry max")
        yield
    finally:
        note("Voice AI retries scheduled", str(retries - budget.retries_remaining))
        voice_budget.reset(token)


def transport_failure(exc: httpx.TransportError) -> str:
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect timeout"
    if isinstance(exc, httpx.ReadTimeout):
        return "read timeout"
    if isinstance(exc, httpx.WriteTimeout):
        return "write timeout"
    if isinstance(exc, httpx.PoolTimeout):
        return "pool timeout"
    if isinstance(exc, httpx.TimeoutException):
        return "transport timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connection error"
    return "transport error"
