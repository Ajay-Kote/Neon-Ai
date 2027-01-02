"""Primary Google Calendar read-only preview, no event creation or guest changes."""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
import re
from importlib.resources import files
from time import monotonic
from zoneinfo import ZoneInfo

from neon.communication.contracts import (
    AccessToken, CALENDAR_SCOPES, ConnectorError, canonical_email, safe_header,
)
from neon.communication.google_http import GoogleReadTransport
from neon.communication.oauth import authorize_calendar
from neon.tools.execution import check_tool_cancellation

CALENDAR_BASE = "https://www.googleapis.com/calendar/v3"
PROFILE_PATH = "/users/me/calendarList/primary"
EVENT_PATH = "/calendars/primary/events"
EVENT_LIMIT = 10
WINDOW_DAYS = 7
READ_BUDGET_SECONDS = 32.0
PLAN_SECONDS = 90.0
_ZONE = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*")
_ID = re.compile(r"[A-Za-z0-9_-]{1,1024}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)")
UTC = timezone.utc


def _invalid():
    return ConnectorError("calendar_response")


def calendar_zone(value):
    # No filesystem paths, offset guesses, or unknown timezone fallback.
    if not isinstance(value, str) or len(value) > 100 or not _ZONE.fullmatch(value):
        raise _invalid()
    # Use the pinned optional tzdata package on both Windows and Linux;
    # host databases can disagree on future rule changes.
    try:
        source = files("tzdata.zoneinfo").joinpath(*value.split("/"))
        with source.open("rb") as stream:
            return ZoneInfo.from_file(stream, key=value)
    except ModuleNotFoundError:
        raise ConnectorError("unavailable") from None
    except (ValueError, OSError):
        raise _invalid() from None


def _local_midnight(day, zone):
    naive = datetime.combine(day, time.min)
    candidates = set()
    for fold in (0, 1):
        instant = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == naive:
            candidates.add(instant)
    # Some IANA zones have midnight transitions or skip an entire date.
    if len(candidates) != 1:
        raise _invalid()
    return candidates.pop()


def _parse_moment(value, zone):
    """Return (all_day, exact UTC instant, display form); no offsetless guesses."""
    if not isinstance(value, dict) or set(value) - {"date", "dateTime", "timeZone"}:
        raise _invalid()
    if "timeZone" in value:
        calendar_zone(value["timeZone"])
    try:
        if "date" in value and "dateTime" not in value:
            raw = value["date"]
            if not isinstance(raw, str) or not _DATE.fullmatch(raw):
                raise _invalid()
            day = date.fromisoformat(raw)
            return True, _local_midnight(day, zone), day.isoformat()
        if "dateTime" in value and "date" not in value:
            raw = value["dateTime"]
            if not isinstance(raw, str) or not _TIMESTAMP.fullmatch(raw) or raw.endswith("-00:00"):
                raise _invalid()
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            instant = moment.astimezone(UTC)
            # Offset-bearing provider timestamp is authoritative; the event's
            # recurrence timezone can differ from the response display zone.
            return False, instant, instant.astimezone(zone).isoformat()
    except (ValueError, OverflowError):
        raise _invalid() from None
    raise _invalid()


@dataclass(frozen=True)
class CalendarIdentity:
    email: str = field(repr=False)
    zone: str
    expires_at: float = field(repr=False)


@dataclass(frozen=True)
class ReadPlan:
    account: CalendarIdentity = field(repr=False)
    start: datetime = field(repr=False)
    end: datetime = field(repr=False)
    expires_at: float = field(repr=False)


@dataclass(frozen=True)
class CalendarEvent:
    title: str = field(repr=False)
    start: str = field(repr=False)
    end: str = field(repr=False)
    all_day: bool
    recurring: bool
    tentative: bool


@dataclass(frozen=True)
class CalendarPreview:
    plan: ReadPlan = field(repr=False)
    events: tuple[CalendarEvent, ...] = field(repr=False)
    more_available: bool


def _event_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise _invalid()
    return value


def _validate_window(start, end):
    if (type(start) is not datetime or type(end) is not datetime
            or start.tzinfo is not UTC or end.tzinfo is not UTC
            or start.microsecond or end.microsecond or end - start != timedelta(days=WINDOW_DAYS)):
        raise ConnectorError("calendar_plan")


class CalendarReadAPI(GoogleReadTransport):
    """Only two fixed Calendar GET endpoints and allowlisted partial fields."""

    def profile(self, token, deadline):
        result = self._get(CALENDAR_BASE + PROFILE_PATH, token,
                           {"fields": "id,primary,accessRole,timeZone"}, deadline)
        if set(result) != {"id", "primary", "accessRole", "timeZone"}:
            raise _invalid()
        if result["primary"] is not True or result["accessRole"] != "owner":
            raise ConnectorError("calendar_identity")
        try:
            email = canonical_email(result["id"])
        except ConnectorError:
            raise _invalid() from None
        calendar_zone(result["timeZone"])
        return email, result["timeZone"]

    def events(self, token, deadline, *, start, end, zone_name, still_authorized):
        _validate_window(start, end)
        zone = calendar_zone(zone_name)
        still_authorized()
        moment_fields = "date,dateTime,timeZone"
        result = self._get(CALENDAR_BASE + EVENT_PATH, token, {
            "fields": f"timeZone,accessRole,nextPageToken,items(id,summary,status,start({moment_fields}),end({moment_fields}),recurringEventId,originalStartTime({moment_fields}))",
            "timeMin": start.isoformat().replace("+00:00", "Z"),
            "timeMax": end.isoformat().replace("+00:00", "Z"),
            "timeZone": zone_name, "maxResults": str(EVENT_LIMIT),
            "singleEvents": "true", "showDeleted": "false",
            "showHiddenInvitations": "false", "orderBy": "startTime",
        }, deadline)
        if set(result) - {"timeZone", "accessRole", "nextPageToken", "items"}:
            raise _invalid()
        if result.get("timeZone") != zone_name or result.get("accessRole") != "owner":
            raise ConnectorError("calendar_identity")
        # Calendar may return an empty first page with a continuation.
        rows, page = result.get("items", []), result.get("nextPageToken")
        if (not isinstance(rows, list) or len(rows) > EVENT_LIMIT
                or page is not None and (not isinstance(page, str) or not 1 <= len(page) <= 2048)):
            raise _invalid()
        ids, origins, events = set(), set(), []
        previous = None
        for row in rows:
            still_authorized()
            if (not isinstance(row, dict)
                    or set(row) - {"id", "summary", "status", "start", "end", "recurringEventId", "originalStartTime"}
                    or not {"id", "status", "start", "end"} <= set(row)
                    or row["status"] not in ("confirmed", "tentative")):
                raise _invalid()
            eid = _event_id(row["id"])
            if eid in ids:
                raise _invalid()
            ids.add(eid)
            all_day, begins, start_label = _parse_moment(row["start"], zone)
            all_day_end, finishes, end_label = _parse_moment(row["end"], zone)
            if (all_day != all_day_end or finishes <= begins or begins >= end or finishes <= start
                    or previous is not None and begins < previous):
                raise _invalid()
            previous = begins
            recurring = "recurringEventId" in row
            if recurring != ("originalStartTime" in row):
                raise _invalid()
            if recurring:
                master = _event_id(row["recurringEventId"])
                original_day, original, _ = _parse_moment(row["originalStartTime"], zone)
                key = (master, original)
                if master == eid or original_day != all_day or key in origins:
                    raise _invalid()
                origins.add(key)
            events.append(CalendarEvent(safe_header(row.get("summary", "")), start_label, end_label,
                                        all_day, recurring, row["status"] == "tentative"))
        still_authorized()
        return tuple(events), page is not None


@dataclass(frozen=True)
class _Grant:
    account: CalendarIdentity = field(repr=False)
    token: str = field(repr=False)


class CalendarSession:
    """Separate exact-scope grant; each read requires a fresh one-time plan."""

    def __init__(self, *, api=None, authenticate=authorize_calendar, clock=monotonic,
                 wall_clock=lambda: datetime.now(UTC)):
        self._clock, self._wall_clock, self._authenticate = clock, wall_clock, authenticate
        self._api = api if api is not None else CalendarReadAPI(clock=clock)
        self._grant = None
        self._pending = None
        self._expected = None

    def discard_plan(self):
        self._pending = self._expected = None

    def clear(self):
        self.discard_plan()
        self._grant = None

    def status(self):
        if self._grant and self._clock() >= self._grant.account.expires_at:
            self.clear()
        return self._grant.account if self._grant else None

    def connect(self, expected_email, client_path, *, approved=False):
        if approved is not True:
            raise ConnectorError("not_approved")
        expected = canonical_email(expected_email)
        if self.status() is not None:
            raise ConnectorError("already_connected")
        check_tool_cancellation()
        token = self._authenticate(client_path)
        if not isinstance(token, AccessToken):
            raise ConnectorError("auth")
        token.validate(expected_scopes=CALENDAR_SCOPES)
        expiry = self._clock() + token.expires_in
        check_tool_cancellation()
        deadline = min(expiry, self._clock() + READ_BUDGET_SECONDS)
        email, zone = self._api.profile(token.value, deadline)
        check_tool_cancellation()
        if self._clock() >= expiry:
            raise ConnectorError("expired")
        if self._clock() >= deadline:
            raise ConnectorError("network")
        if email != expected:
            raise ConnectorError("calendar_identity")
        calendar_zone(zone)
        account = CalendarIdentity(email, zone, expiry)
        self._grant = _Grant(account, token.value)
        return account

    def prepare(self, account):
        self.discard_plan()
        if self.status() is None:
            raise ConnectorError("calendar_missing")
        if account is not self.status():
            raise ConnectorError("calendar_identity")
        check_tool_cancellation()
        start = self._wall_clock()
        if type(start) is not datetime or start.tzinfo is not UTC:
            raise ConnectorError("calendar_plan")
        start = start.replace(microsecond=0)
        end = start + timedelta(days=WINDOW_DAYS)
        expiry = min(account.expires_at, self._clock() + PLAN_SECONDS)
        plan = ReadPlan(account, start, end, expiry)
        self._pending = plan
        self._expected = (account, start, end, expiry, account.email, account.zone, account.expires_at)
        return plan

    def read(self, plan, *, approved=False):
        pending, expected = self._pending, self._expected
        self.discard_plan()  # one use, even on denial or malformed input
        if approved is not True:
            raise ConnectorError("not_approved")
        if (type(plan) is not ReadPlan or plan is not pending or expected is None
                or plan.account is not expected[0]
                or (plan.start, plan.end, plan.expires_at, plan.account.email,
                    plan.account.zone, plan.account.expires_at) != expected[1:]
                or self._clock() >= plan.expires_at):
            raise ConnectorError("calendar_plan")
        account = plan.account
        if self.status() is not account:
            raise ConnectorError("calendar_missing")
        _validate_window(plan.start, plan.end)
        grant = self._grant
        deadline = min(account.expires_at, self._clock() + READ_BUDGET_SECONDS)
        start, end, _, email, zone_name, _ = expected[1:]

        def still_authorized():
            if self.status() is not account or self._grant is not grant:
                raise ConnectorError("expired")
            if (plan.account is not account or (plan.start, plan.end, plan.expires_at, account.email,
                    account.zone, account.expires_at) != expected[1:]):
                raise ConnectorError("calendar_identity")
            if self._clock() >= deadline:
                raise ConnectorError("network")
            check_tool_cancellation()

        def verify():
            still_authorized()
            if self._api.profile(grant.token, deadline) != (email, zone_name):
                raise ConnectorError("calendar_identity")
            still_authorized()

        try:
            verify()
            events, more = self._api.events(grant.token, deadline, start=start, end=end,
                                            zone_name=zone_name, still_authorized=still_authorized)
            verify()
            return CalendarPreview(plan, events, more)
        except ConnectorError as exc:
            if self._grant is grant and (exc.code in {"expired", "permission", "calendar_identity"}
                                         or self._clock() >= account.expires_at):
                self.clear()
            raise

    def revoke(self, account, *, approved=False):
        if approved is not True:
            raise ConnectorError("not_approved")
        if self.status() is None:
            raise ConnectorError("calendar_missing")
        if self.status() is not account:
            raise ConnectorError("calendar_identity")
        grant = self._grant
        try:
            check_tool_cancellation()
            self._api.revoke(grant.token, min(account.expires_at, self._clock() + READ_BUDGET_SECONDS))
        finally:
            if self._grant is grant:
                self.clear()
