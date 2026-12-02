"""Durable local quota accounting shared by router instances and processes."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
import sqlite3
from threading import Lock
from time import time
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from neon.core.config import GEMINI_PRIORITY, ProjectQuota, QuotaProfile
from neon.llm.base import LLMRequest, ProviderError, TokenUsage


DAY = 86400
charge_generation: ContextVar[Callable[[bytes | None], None] | None] = ContextVar("charge_generation", default=None)
observe_generation_dispatch: ContextVar[Callable[[], None] | None] = ContextVar("observe_generation_dispatch", default=None)
NON_ASCII = re.compile(r"[^\x00-\x7f]+")


def generation_attempt(payload: bytes | None = None) -> None:
    charge = charge_generation.get()
    if charge is not None:
        charge(payload)
    if (observe := observe_generation_dispatch.get()) is not None:
        observe()


def account_http_dispatch(request) -> None:
    # Both adapters issue POSTs only for generation. Catalog and key reads are GETs.
    if request.method == "POST":
        generation_attempt(request.content)


@dataclass(frozen=True)
class Limits:
    scope: str
    rpm: int
    tpm: int
    rpd: int
    daily_reset: str
    model_scope: str | None = None
    project: ProjectQuota | None = None
    project_scopes: tuple[str, ...] = ()

    @classmethod
    def from_profile(cls, name: str, profile: QuotaProfile, *, headroom=.10, project=None):
        if name == "gemini":
            model = profile.model.removeprefix("models/")
            prefix = f"gemini:{profile.scope}:"
            rpm, threshold, rpd = (5, 4, 20) if model == GEMINI_PRIORITY[-1] else (15, 13, 500)
            return cls(prefix + model, min(profile.rpm_threshold or threshold, profile.rpm or rpm, rpm),
                       min(profile.tpm or 250_000, int(250_000 * (1 - headroom))),
                       min(profile.rpd or rpd, max(1, int(rpd * (1 - headroom)))),
                       profile.daily_reset or ("rolling" if model in GEMINI_PRIORITY else "pacific"), project=project,
                       project_scopes=tuple(prefix + item for item in dict.fromkeys((*GEMINI_PRIORITY, model))))
        if name == "openrouter" and profile.rpm and profile.tpm and profile.rpd:
            return cls(f"{name}:{profile.scope}", min(profile.rpm, 20), profile.tpm,
                       profile.rpd, profile.daily_reset or "rolling",
                       f"{name}:{profile.scope}:{profile.model}")
        if name == "groq" and profile.rpm and profile.tpm and profile.rpd and profile.daily_reset:
            tpm = min(profile.tpm, 8000) if profile.model == "qwen/qwen3.8-27b" else profile.tpm
            return cls(f"{name}:{profile.scope}:{profile.model}", profile.rpm, tpm, profile.rpd, profile.daily_reset)
        return None


try:
    PACIFIC = ZoneInfo("America/Los_Angeles")
except ZoneInfoNotFoundError:
    PACIFIC = None


def day_bounds(now: float, reset: str) -> tuple[float, float]:
    if reset == "rolling":
        return now - DAY, now + DAY
    instant = datetime.fromtimestamp(now, UTC)
    if reset == "utc":
        start = instant.replace(hour=0, minute=0, second=0, microsecond=0)
        return start.timestamp(), (start + timedelta(days=1)).timestamp()
    if PACIFIC is not None:
        start = instant.astimezone(PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)
        return start.timestamp(), (start + timedelta(days=1)).timestamp()
    # Windows Python may lack the IANA database. Current US rules have applied since 2007.
    def offset(year, month, day, hour):
        edge = datetime(year, month, 1, hour, tzinfo=UTC)
        return edge + timedelta(days=(6 - edge.weekday()) % 7 + day)

    spring = offset(instant.year, 3, 7, 10)
    fall = offset(instant.year, 11, 0, 9)
    local_day = (instant - timedelta(hours=7 if spring <= instant < fall else 8)).date()
    midnight = datetime.combine(local_day, datetime.min.time(), UTC)
    # Midnight on each transition date still uses the previous day's offset.
    def boundary(day):
        return (day + timedelta(hours=7 if spring.date() < day.date() <= fall.date() else 8)).timestamp()

    return boundary(midnight), boundary(midnight + timedelta(days=1))


@dataclass(frozen=True)
class Capacity:
    used: tuple[int, int, int]
    remaining: tuple[int, int, int]
    recovery_seconds: float
    reasons: tuple[str, ...]
    cooldown_seconds: float = 0.0


def estimate_tokens(request: LLMRequest) -> tuple[int, int]:
    payload = request.model_dump_json()
    # Use a byte-based estimate with extra weight for multilingual text.
    extra = sum(4 * len(part.encode()) - len(part) for part in NON_ASCII.findall(payload))
    prompt = (len(payload) + extra + 3) // 4
    return prompt, prompt + (request.output_token_limit or 1024)


def actual_tokens(provider: str, usage: TokenUsage | None) -> int | None:
    if usage is None:
        return None
    if provider == "gemini":
        return usage.input_tokens
    if usage.total_tokens is not None:
        return usage.total_tokens
    if usage.input_tokens is not None and usage.output_tokens is not None:
        return usage.input_tokens + usage.output_tokens
    return None


class QuotaBlocked(ProviderError):
    def __init__(self, capacity: Capacity):
        self.capacity = capacity
        super().__init__("Local provider capacity is exhausted.", "rate_limit",
                         retry_after=capacity.recovery_seconds or None)


class QuotaLedger:
    def __init__(self, path: Path, *, clock=time):
        self.path = path
        self.clock = clock
        self._initialized = False
        self._init_lock = Lock()

    def _initialize(self, db) -> None:
        with self._init_lock:
            if self._initialized:
                return
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, at REAL, tokens INTEGER)""")
            db.execute("CREATE INDEX IF NOT EXISTS attempts_window ON attempts(scope, at)")
            db.execute("""CREATE TABLE IF NOT EXISTS health (
                scope TEXT PRIMARY KEY, until REAL, failures INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS daily_snapshots (
                scope TEXT PRIMARY KEY, observed REAL, remaining INTEGER, expires REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS continuations (
                scope TEXT, turn TEXT, expires REAL, tokens INTEGER, PRIMARY KEY(scope, turn))""")
            self._initialized = True

    @contextmanager
    def _connection(self, *, write=False):
        try:
            if not self._initialized:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                if not self._initialized:
                    self._initialize(db)
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except (OSError, sqlite3.Error):
            raise ProviderError("Local provider quota database is unavailable.", "configuration") from None

    def _capacity(self, db, limits, now, tokens):
        day_start, day_end = day_bounds(now, limits.daily_reset)
        minute = db.execute("SELECT at, tokens FROM attempts WHERE scope=? AND at>? ORDER BY at",
                            (limits.scope, now - 60)).fetchall()
        comparator = ">" if limits.daily_reset == "rolling" else ">="
        count, oldest = db.execute(
            f"SELECT count(*), min(at) FROM attempts WHERE scope=? AND at{comparator}?",
            (limits.scope, day_start),
        ).fetchone()
        used = len(minute), sum(value for _, value in minute), count
        holds = db.execute("SELECT expires, tokens FROM continuations WHERE scope=? AND expires>?",
                           (limits.scope, now)).fetchall()
        reserved = len(holds), sum(value for _, value in holds), len(holds)
        available = tuple(cap - value - hold for cap, value, hold in
                          zip((limits.rpm, limits.tpm, limits.rpd), used, reserved))
        waits = {}
        if used[0] >= limits.rpm:
            waits["rpm"] = minute[-limits.rpm][0] + 60 - now
        if used[1] + tokens > limits.tpm:
            excess = used[1] + tokens - limits.tpm
            waits["tpm"] = 0.0
            for at, value in minute:
                excess -= value
                if excess <= 0:
                    waits["tpm"] = at + 60 - now
                    break
        if count >= limits.rpd:
            if limits.daily_reset == "rolling" and count > limits.rpd:
                oldest = db.execute("SELECT at FROM attempts WHERE scope=? AND at>? ORDER BY at LIMIT 1 OFFSET ?",
                                    (limits.scope, day_start, count - limits.rpd)).fetchone()[0]
            waits["rpd"] = (oldest + DAY if limits.daily_reset == "rolling" else day_end) - now
        health = db.execute("SELECT max(until) FROM health WHERE scope IN (?, ?)",
                            (limits.scope, limits.model_scope)).fetchone()
        if health[0] is not None and health[0] > now:
            waits["cooldown"] = health[0] - now
        if holds and (available[0] < 1 or available[1] < tokens or available[2] < 1):
            waits["continuation_reservations"] = max(end for end, _ in holds) - now
        snapshot = db.execute("SELECT observed,remaining,expires FROM daily_snapshots WHERE scope=? AND expires>?",
                              (limits.scope, now)).fetchone()
        if snapshot:
            observed, remaining, expires = snapshot
            dispatched, = db.execute("SELECT count(*) FROM attempts WHERE scope=? AND at>=?",
                                     (limits.scope, observed)).fetchone()
            available = (*available[:2], min(available[2], remaining - dispatched - len(holds)))
            if available[2] <= 0:
                waits["rpd"] = max(waits.get("rpd", 0), expires - now)
        if limits.project:
            scopes = limits.project_scopes
            params = ",".join("?" for _ in scopes)
            rows = db.execute(f"SELECT at,tokens FROM attempts WHERE scope IN ({params}) AND at>? ORDER BY at",
                              (*scopes, now - DAY)).fetchall()
            pending = db.execute(f"SELECT expires,tokens FROM continuations WHERE scope IN ({params}) AND expires>?",
                                 (*scopes, now)).fetchall()
            minute_rows = [(at, n) for at, n in rows if at > now - 60]
            available = list(available)
            windows = (("rpm", minute_rows, 1), ("tpm", minute_rows, tokens), ("rpd", rows, 1))
            for axis, (key, window, cost) in enumerate(windows):
                limit = getattr(limits.project, key)
                if limit is None:
                    continue
                duration = DAY if key == "rpd" else 60
                releases = [(at + duration, n if key == "tpm" else 1) for at, n in window]
                releases.extend((at, n if key == "tpm" else 1) for at, n in pending)
                remaining = limit - sum(n for _, n in releases)
                available[axis] = min(available[axis], remaining)
                if cost > remaining:
                    wait = 0.
                    for at, amount in sorted(releases):
                        remaining += amount
                        if cost <= remaining:
                            wait = at - now
                            break
                    waits["project_" + key] = wait
        return Capacity(used, tuple(max(0, n) for n in available), max(waits.values(), default=0.0),
                        tuple(waits), waits.get("cooldown", 0.0))

    def capacity(self, limits: Limits, tokens: int = 1) -> Capacity:
        with self._connection() as db:
            return self._capacity(db, limits, self.clock(), tokens)

    def observe_daily_remaining(self, limits, observed, remaining):
        # Use the start of the metadata request so overlapping dispatches count.
        with self._connection(write=True) as db:
            expires = day_bounds(observed, "utc")[1]
            prior = db.execute("SELECT observed,remaining FROM daily_snapshots WHERE scope=? AND expires=?",
                               (limits.scope, expires)).fetchone()
            if prior:
                if prior[0] > observed:
                    return
                used, = db.execute("SELECT count(*) FROM attempts WHERE scope=? AND at>=? AND at<?",
                                   (limits.scope, prior[0], observed)).fetchone()
                remaining = min(remaining, max(0, prior[1] - used))
            db.execute("INSERT OR REPLACE INTO daily_snapshots VALUES (?,?,?,?)",
                       (limits.scope, observed, remaining, expires))

    def charge(self, limits: Limits, tokens: int, *, continuation: str | None = None) -> int:
        with self._connection(write=True) as db:
            now = self.clock()
            if continuation:
                db.execute("DELETE FROM continuations WHERE scope=? AND turn=?", (limits.scope, continuation))
            capacity = self._capacity(db, limits, now, tokens)
            if capacity.reasons:
                raise QuotaBlocked(capacity)
            db.execute("DELETE FROM attempts WHERE scope=? AND at<?", (limits.scope, now - 2 * DAY))
            return db.execute("INSERT INTO attempts(scope, at, tokens) VALUES (?, ?, ?)",
                              (limits.scope, now, tokens)).lastrowid

    def reconcile(self, attempt: int, tokens: int) -> None:
        with self._connection(write=True) as db:
            db.execute("UPDATE attempts SET tokens=? WHERE id=?", (max(0, tokens), attempt))

    def reserve_continuation(self, limits: Limits, turn: str, tokens: int) -> None:
        with self._connection(write=True) as db:
            now = self.clock()
            db.execute("DELETE FROM continuations WHERE expires<=?", (now,))
            if not self._capacity(db, limits, now, tokens).reasons:
                db.execute("INSERT OR REPLACE INTO continuations VALUES (?, ?, ?, ?)",
                           (limits.scope, turn, now + 60, tokens))

    def release_turn(self, turn: str) -> None:
        with self._connection(write=True) as db:
            db.execute("DELETE FROM continuations WHERE turn=?", (turn,))

    def cooldown(self, limits: Limits, category: str, retry_after: float | None) -> float:
        account_errors = {"rate_limit", "personal_rate_limit", "daily_quota", "quota", "authentication", "billing"}
        scope = limits.scope if category in account_errors else limits.model_scope or limits.scope
        with self._connection(write=True) as db:
            now = self.clock()
            prior = db.execute("SELECT until, failures FROM health WHERE scope=?", (scope,)).fetchone()
            failures = (prior[1] if prior and now - prior[0] < 3600 else 0) + 1
            delay = min(900, 30 * 2 ** min(5, failures - 1))
            if category == "daily_quota" and (limits.daily_reset != "rolling" or retry_after is None):
                delay = day_bounds(now, limits.daily_reset)[1] - now
            elif category == "quota" and retry_after is None:
                delay = max(delay, 300)
            until = max(now + max(delay, retry_after or 0), prior[0] if prior else 0)
            db.execute("INSERT OR REPLACE INTO health VALUES (?, ?, ?)", (scope, until, failures))
            return until - now
