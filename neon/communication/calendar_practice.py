"""Local synthetic event invitations/edits; no Google writes or external sharing."""
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from threading import RLock
from time import monotonic
import unicodedata
from uuid import uuid4

from neon.communication.calendar import calendar_zone
from neon.communication.contracts import ConnectorError
from neon.tools.execution import check_tool_cancellation

CALENDAR_ID = "local-neon-practice-calendar"
OWNER = "calendar-owner@practice.invalid"
GUESTS = ("guest-one@practice.invalid", "guest-two@practice.invalid")
MAX_EVENTS = 32
MAX_ATTEMPTS = 32
MAX_WEEKS = 4
PREVIEW_SECONDS = 90.0
UTC = timezone.utc
_OP = re.compile(r"[0-9a-f]{32}")
_EVENT = re.compile(r"(?:practice-event|practice-series|evt-[0-9a-f]{32})")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")

_MESSAGES = {
    "participant": "Use one or both exact synthetic guest addresses, without duplicates.",
    "title": "Use a nonempty plain-text title of at most 160 UTF-8 bytes, without control characters.",
    "time": "Use an explicit local date/time and offset matching the selected IANA timezone; duration must be positive and at most 12 hours.",
    "recurrence": "Choose a single event or 2–4 weekly occurrences; edits preserve recurrence count and require exact event/series scope.",
    "ambiguous": "A recurring local time is ambiguous or nonexistent in the selected timezone. Choose another time.",
    "conflict": "One or more occurrences overlap another fixture event. No change attempted.",
    "identity": "The synthetic calendar, participant, event identity or revision changed. No change attempted.",
    "unchanged": "The proposed event is unchanged. No edit attempted.",
    "busy": "Discard the staged change or reconcile its uncertain receipt first.",
    "missing": "No staged Calendar practice change.",
    "expired": "Calendar practice preview expired. Create a fresh preview.",
    "confirmation": "The exact practice preview and one-time typed confirmation are required.",
    "duplicate": "This Calendar practice operation or identical change was already attempted. No repeat.",
    "limit": "The bounded Calendar practice session is full.",
    "receipt": "No uncertain Calendar practice receipt to reconcile.",
}


class CalendarPracticeError(Exception):
    def __init__(self, code):
        self.code = code if code in _MESSAGES else "identity"
        super().__init__(_MESSAGES[self.code])


def _fail(code):
    raise CalendarPracticeError(code)


def _title(value):
    if (type(value) is not str or not value.strip() or len(value) > 160
            or any(unicodedata.category(ch).startswith("C") for ch in value)):
        _fail("title")
    if len(value.encode("utf-8")) > 160:
        _fail("title")
    return value


def _guests(values):
    if (type(values) is not tuple or not 1 <= len(values) <= len(GUESTS)
            or any(type(v) is not str or v not in GUESTS for v in values)
            or len(set(values)) != len(values)):
        _fail("participant")
    return tuple(sorted(values))


def _zone(name):
    try:
        return calendar_zone(name)
    except ConnectorError as exc:
        if exc.code == "unavailable":
            raise
        _fail("time")


def _moment(text, zone):
    if type(text) is not str or not _STAMP.fullmatch(text) or text.endswith("-00:00"):
        _fail("time")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if not 2000 <= parsed.year <= 2100:
            _fail("time")
        utc = parsed.astimezone(UTC)
        local = utc.astimezone(zone)
        if (local.replace(tzinfo=None) != parsed.replace(tzinfo=None)
                or local.utcoffset() != parsed.utcoffset()):
            _fail("time")
        return utc, local
    except (ValueError, OverflowError):
        _fail("time")


def _unique_local(naive, zone):
    instants = set()
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == naive:
            instants.add(candidate)
    if len(instants) != 1:
        _fail("ambiguous")
    return instants.pop()


@dataclass(frozen=True)
class EventSpec:
    title: str = field(repr=False)
    guests: tuple[str, ...] = field(repr=False)
    zone: str
    start: str = field(repr=False)
    end: str = field(repr=False)
    weeks: int


@dataclass(frozen=True)
class Occurrence:
    start_local: str = field(repr=False)
    end_local: str = field(repr=False)
    start_utc: str = field(repr=False)
    end_utc: str = field(repr=False)


def _intervals(spec):
    if type(spec) is not EventSpec:
        _fail("identity")
    _title(spec.title)
    if _guests(spec.guests) != spec.guests:
        _fail("participant")
    if type(spec.weeks) is not int or not 1 <= spec.weeks <= MAX_WEEKS:
        _fail("recurrence")
    zone = _zone(spec.zone)
    start, local_start = _moment(spec.start, zone)
    end, local_end = _moment(spec.end, zone)
    if (local_start.isoformat() != spec.start or local_end.isoformat() != spec.end):
        _fail("time")
    slots = []
    for index in range(spec.weeks):
        if spec.weeks == 1:
            first, last = start, end
        else:
            shift = timedelta(weeks=index)
            first = _unique_local(local_start.replace(tzinfo=None) + shift, zone)
            last = _unique_local(local_end.replace(tzinfo=None) + shift, zone)
            if index == 0 and (first != start or last != end):
                _fail("ambiguous")
        if not timedelta(0) < last - first <= timedelta(hours=12):
            _fail("time")
        if slots and first < slots[-1][1]:
            _fail("conflict")
        slots.append((first, last))
    return tuple(slots)


def occurrences(spec):
    slots = _intervals(spec)
    zone = _zone(spec.zone)
    return tuple(Occurrence(a.astimezone(zone).isoformat(), b.astimezone(zone).isoformat(),
                            a.isoformat(), b.isoformat()) for a, b in slots)


def make_spec(title, guests, zone, start, end, weeks):
    if type(weeks) is not int or not 1 <= weeks <= MAX_WEEKS:
        _fail("recurrence")
    tz = _zone(zone)
    _, first = _moment(start, tz)
    _, last = _moment(end, tz)
    spec = EventSpec(_title(title), _guests(guests), zone, first.isoformat(), last.isoformat(), weeks)
    _intervals(spec)
    return spec


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    revision: int
    spec: EventSpec = field(repr=False)


@dataclass(frozen=True)
class CalendarSnapshot:
    calendar_id: str
    owner: str
    revision: int
    events: tuple[EventRecord, ...] = field(repr=False)


@dataclass(frozen=True)
class EventChange:
    operation_id: str
    calendar_id: str
    owner: str
    calendar_revision: int
    snapshot_digest: str = field(repr=False)
    action: str
    scope: str
    target_id: str
    before: EventRecord | None = field(repr=False)
    after: EventSpec = field(repr=False)


@dataclass(frozen=True)
class EventPreview:
    change: EventChange = field(repr=False)
    digest: str
    expires_at: float = field(repr=False)

    @property
    def confirmation(self):
        return "SIMULATE " + self.change.operation_id[:12]


@dataclass(frozen=True)
class CalendarReceipt:
    operation_id: str
    event_id: str
    event_revision: int
    calendar_revision: int
    digest: str = field(repr=False)


@dataclass(frozen=True)
class CalendarOutcome:
    operation_id: str
    state: str


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _change_digest(change):
    value = asdict(change)
    # Bind exact expanded local and UTC occurrences, not only the recurrence rule.
    value["before_occurrences"] = [asdict(x) for x in occurrences(change.before.spec)] if change.before else []
    value["after_occurrences"] = [asdict(x) for x in occurrences(change.after)]
    return _digest(value)


def _logical_digest(change):
    return _digest({"action": change.action, "scope": change.scope,
                    "before": asdict(change.before) if change.before else None,
                    "after": asdict(change.after)})


def _valid_snapshot(snapshot):
    if (type(snapshot) is not CalendarSnapshot or snapshot.calendar_id != CALENDAR_ID
            or snapshot.owner != OWNER or type(snapshot.revision) is not int or snapshot.revision < 0
            or type(snapshot.events) is not tuple or len(snapshot.events) > MAX_EVENTS):
        _fail("identity")
    ids = set()
    for event in snapshot.events:
        if (type(event) is not EventRecord or type(event.event_id) is not str or not _EVENT.fullmatch(event.event_id)
                or event.event_id in ids or type(event.revision) is not int or event.revision < 1):
            _fail("identity")
        ids.add(event.event_id)
        _intervals(event.spec)
    return snapshot


def _validate_change(snapshot, change):
    _valid_snapshot(snapshot)
    if (type(change) is not EventChange or type(change.operation_id) is not str
            or not _OP.fullmatch(change.operation_id) or change.calendar_id != CALENDAR_ID
            or change.owner != OWNER or type(change.calendar_revision) is not int
            or change.calendar_revision != snapshot.revision
            or change.snapshot_digest != _digest(asdict(snapshot))):
        _fail("identity")
    slots = _intervals(change.after)
    current = next((event for event in snapshot.events if event.event_id == change.target_id), None)
    if change.action == "invite":
        if (change.before is not None or current is not None or change.target_id != "evt-" + change.operation_id
                or change.scope != ("series" if change.after.weeks > 1 else "event")):
            _fail("identity")
        if len(snapshot.events) >= MAX_EVENTS:
            _fail("limit")
    elif change.action == "edit":
        if current is None or change.before != current:
            _fail("identity")
        if (change.scope != ("series" if current.spec.weeks > 1 else "event")
                or change.after.weeks != current.spec.weeks):
            _fail("recurrence")
        if current.spec == change.after:
            _fail("unchanged")
    else:
        _fail("identity")
    for existing in snapshot.events:
        if existing.event_id == change.target_id:
            continue
        for a, b in _intervals(existing.spec):
            if any(start < b and a < end for start, end in slots):
                _fail("conflict")
    return CalendarReceipt(change.operation_id, change.target_id,
                           current.revision + 1 if current else 1, snapshot.revision + 1,
                           _change_digest(change))


def _seed():
    # Deterministic fixture; no actual calendar or wall-clock lookup.
    return (
        EventRecord("practice-event", 1, EventSpec("Practice planning", (GUESTS[0],), "Asia/Kolkata",
                    "2027-01-06T18:00:00+05:30", "2027-01-06T19:00:00+05:30", 1)),
        EventRecord("practice-series", 1, EventSpec("Practice weekly review", (GUESTS[1],), "Asia/Kolkata",
                    "2027-01-08T18:00:00+05:30", "2027-01-08T18:30:00+05:30", 3)),
    )


@dataclass(frozen=True)
class _FixtureState:
    snapshot: CalendarSnapshot = field(repr=False)
    receipts: dict = field(repr=False)
    content: frozenset = field(repr=False)


class CalendarFixture:
    """Disposable in-memory state; validated changes and atomic receipt recording."""

    def __init__(self):
        self._lock = RLock()
        self.clear()

    def clear(self):
        with self._lock:
            self._state = _FixtureState(CalendarSnapshot(CALENDAR_ID, OWNER, 0, _seed()), {}, frozenset())

    def snapshot(self):
        with self._lock:
            return deepcopy(self._state.snapshot)

    def apply(self, change, digest):
        with self._lock:
            if (type(change) is not EventChange or type(change.operation_id) is not str
                    or not _OP.fullmatch(change.operation_id)):
                _fail("identity")
            state = self._state
            if change.operation_id in state.receipts:
                _fail("duplicate")
            if len(state.receipts) >= MAX_ATTEMPTS:
                _fail("limit")
            receipt = _validate_change(state.snapshot, change)
            logical = _logical_digest(change)
            if logical in state.content:
                _fail("duplicate")
            if receipt.digest != digest:
                _fail("identity")
            record = EventRecord(receipt.event_id, receipt.event_revision, deepcopy(change.after))
            events = state.snapshot.events
            events = (events + (record,) if change.action == "invite"
                      else tuple(record if x.event_id == receipt.event_id else x for x in events))
            replacement = _FixtureState(
                CalendarSnapshot(CALENDAR_ID, OWNER, receipt.calendar_revision, events),
                {**state.receipts, receipt.operation_id: receipt},
                state.content | {logical},
            )
            check_tool_cancellation()
            # One publication under the lock: state and receipt cannot diverge.
            self._state = replacement
            return deepcopy(receipt)

    def lookup(self, operation_id):
        with self._lock:
            return deepcopy(self._state.receipts.get(operation_id))


class CalendarPractice:
    """One-time confirmed fixture changes; ambiguity is receipt-only, never retry."""

    def __init__(self, *, fixture=None, clock=monotonic):
        self._lock = RLock()
        self._fixture = fixture if fixture is not None else CalendarFixture()
        self._clock = clock
        self._pending = None
        self._digest = None
        self._expiry = 0.0
        self._attempts = {}
        self._content = set()
        self._last = None

    def _drop(self):
        self._pending = self._digest = None
        self._expiry = 0.0

    def _expire(self):
        if self._pending is not None and self._clock() >= self._expiry:
            self._last = CalendarOutcome(self._pending.change.operation_id, "expired")
            self._drop()

    def snapshot(self):
        with self._lock:
            check_tool_cancellation()
            return _valid_snapshot(self._fixture.snapshot())

    def clear(self):
        with self._lock:
            self._drop()
            self._attempts.clear()
            self._content.clear()
            self._last = None
            self._fixture.clear()

    def stage(self, spec, *, before=None, scope=None):
        with self._lock:
            self._expire()
            if self._pending is not None or self._last and self._last.state == "uncertain":
                _fail("busy")
            if len(self._attempts) >= MAX_ATTEMPTS:
                _fail("limit")
            _intervals(spec)
            snapshot = self.snapshot()
            if before is not None and type(before) is not EventRecord:
                _fail("identity")
            op = uuid4().hex
            if op in self._attempts:
                _fail("duplicate")
            change = EventChange(op, CALENDAR_ID, OWNER, snapshot.revision, _digest(asdict(snapshot)),
                                 "invite" if before is None else "edit",
                                 ("series" if spec.weeks > 1 else "event") if before is None else scope,
                                 "evt-" + op if before is None else before.event_id,
                                 deepcopy(before), deepcopy(spec))
            if _logical_digest(change) in self._content:
                _fail("duplicate")
            receipt = _validate_change(snapshot, change)
            check_tool_cancellation()
            self._digest = receipt.digest
            self._expiry = self._clock() + PREVIEW_SECONDS
            self._pending = EventPreview(change, receipt.digest, self._expiry)
            self._last = CalendarOutcome(op, "staged")
            return self._pending

    def _validate_preview(self, preview):
        self._expire()
        if (type(preview) is EventPreview and type(preview.change) is EventChange
                and type(preview.change.operation_id) is str and preview.change.operation_id in self._attempts):
            _fail("duplicate")
        if self._pending is None:
            _fail("expired" if self._last and self._last.state == "expired" else "missing")
        if (preview is not self._pending or type(preview.change) is not EventChange
                or preview.digest != self._digest or preview.expires_at != self._expiry
                or _change_digest(preview.change) != self._digest):
            _fail("identity")
        return preview.change

    def preview(self):
        with self._lock:
            self._expire()
            if self._pending:
                self._validate_preview(self._pending)
            return self._pending

    def status(self):
        with self._lock:
            self._expire()
            return self._last

    def discard(self):
        with self._lock:
            self._expire()
            if self._pending is not None:
                self._last = CalendarOutcome(self._pending.change.operation_id, "discarded")
                self._drop()
            return self._last

    def apply(self, preview, typed_confirmation):
        with self._lock:
            change = self._validate_preview(preview)
            if typed_confirmation != preview.confirmation:
                _fail("confirmation")
            # Consume the confirmed preview even if preflight later fails.
            expiry, digest = self._expiry, self._digest
            self._drop()
            try:
                check_tool_cancellation()
                expected = _validate_change(self.snapshot(), change)
                if expected.digest != digest or self._clock() >= expiry:
                    _fail("identity")
                check_tool_cancellation()
            except (Exception, KeyboardInterrupt):
                self._last = CalendarOutcome(change.operation_id, "not_attempted")
                return self._last
            # Mark before the possible effect. Never retry, including after timeout.
            self._attempts[change.operation_id] = expected
            self._content.add(_logical_digest(change))
            self._last = CalendarOutcome(change.operation_id, "uncertain")
            try:
                receipt = self._fixture.apply(deepcopy(change), digest)
                check_tool_cancellation()
                if type(receipt) is CalendarReceipt and receipt == expected:
                    self._last = CalendarOutcome(change.operation_id, "simulated_applied")
            except (Exception, KeyboardInterrupt):
                pass
            return self._last

    def reconcile(self):
        with self._lock:
            if not self._last or self._last.state != "uncertain":
                _fail("receipt")
            expected = self._attempts[self._last.operation_id]
            try:
                check_tool_cancellation()
                receipt = self._fixture.lookup(expected.operation_id)
                check_tool_cancellation()
                if type(receipt) is CalendarReceipt and receipt == expected:
                    self._last = CalendarOutcome(expected.operation_id, "simulated_applied")
            except (Exception, KeyboardInterrupt):
                pass
            return self._last
