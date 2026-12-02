"""One local deadline for validation, generation, retries and fallback."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from random import uniform
from time import monotonic

import httpx

from neon.llm.base import FALLBACK_ERRORS, ProviderError, prefer_provider_fallback
from neon.llm.quota import charge_generation
from neon.llm.voice_budget import BACKOFF, voice_budget


class ProviderDeadlineExceeded(ProviderError):
    def __init__(self) -> None:
        super().__init__("The provider request timed out. Try again.", "timeout")


@dataclass(frozen=True)
class ProviderPolicy:
    attempt_seconds: float
    connect_seconds: float
    total_seconds: float
    retries: int
    backoff_seconds: float
    max_retry_after: float

    @classmethod
    def from_settings(cls, settings, *, default_retries=2):
        return cls(
            settings.LLM_ATTEMPT_TIMEOUT_SECONDS, settings.LLM_CONNECT_TIMEOUT_SECONDS,
            settings.LLM_REQUEST_DEADLINE_SECONDS,
            default_retries if settings.LLM_MAX_RETRIES is None else settings.LLM_MAX_RETRIES,
            settings.LLM_RETRY_BACKOFF_SECONDS, settings.LLM_MAX_RETRY_AFTER_SECONDS,
        )


cancel_provider_request: ContextVar[Callable[[], None] | None] = ContextVar("cancel_provider_request", default=None)
_budget: ContextVar["RequestBudget | None"] = ContextVar("provider_request_budget", default=None)


@dataclass(frozen=True)
class RequestBudget:
    policy: ProviderPolicy
    deadline: float
    continuation: bool

    def remaining(self) -> float:
        voice = voice_budget.get()
        remaining = self.deadline - monotonic()
        return min(remaining, voice.remaining()) if voice is not None else remaining

    def check(self) -> None:
        cancel = cancel_provider_request.get()
        if cancel is not None:
            cancel()
        voice = voice_budget.get()
        if voice is not None:
            voice.check()
        if self.deadline - monotonic() < .001:
            raise ProviderDeadlineExceeded()

    def timeout(self) -> float:
        self.check()
        voice = voice_budget.get()
        limit = min(self.policy.attempt_seconds, voice.attempt_limit) if voice else self.policy.attempt_seconds
        return max(.001, min(limit, self.remaining()))

    def retry(self, category, hint, attempt, *, permitted, limit):
        if not permitted:
            return None, "non_retryable"
        if self.continuation:
            return None, "continuation_not_retried"
        if charge_generation.get() is not None and category in {
            "rate_limit", "personal_rate_limit", "upstream_rate_limit", "daily_quota", "quota",
        }:
            return None, "quota_cooldown"
        if attempt >= limit:
            return None, "attempt_limit"
        if prefer_provider_fallback.get() and category in FALLBACK_ERRORS:
            return None, "eligible_fallback"
        voice = voice_budget.get()
        if voice is not None:
            if self.remaining() <= BACKOFF + .001:
                return None, "request_deadline"
            pause = voice.retry_delay(category, retry_after=hint)
            if pause is None:
                return None, "voice_retry_budget" if hint is None else "server_retry_hint"
        else:
            if hint is not None and hint > self.policy.max_retry_after:
                return None, "server_retry_hint"
            ceiling = self.policy.backoff_seconds * 2**attempt
            pause = max(hint or 0, uniform(ceiling / 2, ceiling))
        if self.remaining() <= pause + .001:
            return None, "request_deadline"
        return pause, "retry"

    def wait(self, delay: float, sleeper) -> None:
        if cancel_provider_request.get() is None:
            sleeper(delay)
        else:
            until = monotonic() + delay
            while (remaining := until - monotonic()) > 0:
                self.check()
                sleeper(min(.05, remaining))
        self.check()


@contextmanager
def provider_request(policy: ProviderPolicy, *, continuation: bool = False):
    existing = _budget.get()
    if existing is not None:
        existing.check()
        yield existing
        return
    budget = RequestBudget(policy, monotonic() + policy.total_seconds, continuation)
    token = _budget.set(budget)
    try:
        budget.check()
        yield budget
    finally:
        _budget.reset(token)


def set_http_timeout(request: httpx.Request) -> None:
    budget = _budget.get()
    if budget is not None:
        timeout = budget.timeout()
        request.extensions["neon_attempt_deadline"] = monotonic() + timeout
        request.extensions["timeout"] = httpx.Timeout(
            timeout, connect=min(timeout, budget.policy.connect_seconds),
        ).as_dict()


def check_provider_request() -> None:
    budget = _budget.get()
    if budget is not None:
        budget.check()


class _CheckedStream(httpx.SyncByteStream):
    def __init__(self, stream: httpx.SyncByteStream, check: Callable[[], None]) -> None:
        self.stream = stream
        self.check = check

    def __iter__(self):
        self.check()
        for chunk in self.stream:
            self.check()
            yield chunk
            self.check()

    def close(self) -> None:
        self.stream.close()


def check_http_response(response: httpx.Response) -> None:
    budget = _budget.get()
    if budget is not None:
        attempt_deadline = response.request.extensions.get("neon_attempt_deadline", budget.deadline)

        def check():
            budget.check()
            if monotonic() >= attempt_deadline:
                raise httpx.ReadTimeout("Provider attempt expired.", request=response.request)

        if not response.is_stream_consumed and isinstance(response.stream, httpx.SyncByteStream):
            response.stream = _CheckedStream(response.stream, check)
        check()
