"""Phase 5C2: only a disposable synthetic calendar, never real calendar writes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import socket
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.communication import calendar_practice as p
from neon.communication.cli import CommunicationCommands
from neon.tools.execution import ToolExecutionCancelled

TITLE = "Synthetic meeting [bold]"


def spec(**kwargs):
    return p.make_spec(**({
        "title": TITLE, "guests": (p.GUESTS[0],), "zone": "Asia/Kolkata",
        "start": "2027-01-09T10:00:00+05:30", "end": "2027-01-09T11:00:00+05:30",
        "weeks": 1,
    } | kwargs))


@pytest.fixture
def scenario():
    clock = [100.0]
    real = p.CalendarFixture()
    fixture = Mock(wraps=real)
    service = p.CalendarPractice(fixture=fixture, clock=lambda: clock[0])
    return service, fixture, real, clock


def stage(service, **kwargs):
    return service.stage(spec(**kwargs))


def accept(service, preview):
    return service.apply(preview, preview.confirmation)


def test_invite_exact_preview_one_application_and_duplicate(scenario):
    service, fixture, real, _ = scenario
    initial = service.snapshot()
    assert initial.revision == 0 and len(initial.events) == 2
    preview = stage(service, guests=(p.GUESTS[1], p.GUESTS[0]))
    change = preview.change
    assert change.action == "invite" and change.scope == "event"
    assert change.owner == p.OWNER and change.calendar_id == p.CALENDAR_ID
    assert change.before is None and change.after.guests == p.GUESTS
    assert change.target_id == "evt-" + change.operation_id
    assert preview.digest == p._change_digest(change)
    assert TITLE not in repr(preview) + repr(change) + repr(change.after)
    assert service.snapshot() == initial
    fixture.apply.assert_not_called()
    assert service.preview() is preview and service.status().state == "staged"
    assert accept(service, preview).state == "simulated_applied"
    snapshot = service.snapshot()
    assert snapshot.revision == 1 and len(snapshot.events) == 3
    record = snapshot.events[-1]
    assert record.event_id == change.target_id and record.revision == 1 and record.spec == change.after
    assert record.spec is not change.after
    receipt = real.lookup(change.operation_id)
    assert receipt == p.CalendarReceipt(change.operation_id, change.target_id, 1, 1, preview.digest)
    assert service.preview() is None
    with pytest.raises(p.CalendarPracticeError, match="already attempted"):
        accept(service, preview)
    with pytest.raises(p.CalendarPracticeError, match="already attempted"):
        stage(service, guests=p.GUESTS)
    fixture.apply.assert_called_once()


@pytest.mark.parametrize("guests", [
    (), ("real@example.com",), ("guest-one",), ("Guest-one@practice.invalid",),
    (p.GUESTS[0], p.GUESTS[0]), (p.GUESTS[0], "external@example.com"),
    (p.OWNER,), (p.GUESTS[0], p.GUESTS[1], p.GUESTS[0]), [p.GUESTS[0]],
    ("Guest One <guest-one@practice.invalid>",), (p.GUESTS[0] + "\n",),
    (p.GUESTS[0] + "," + p.GUESTS[1],), (None,),
])
def test_exact_fixture_participants_only(guests):
    with pytest.raises(p.CalendarPracticeError) as err:
        spec(guests=guests)
    assert err.value.code == "participant"


@pytest.mark.parametrize("title", ["", "  ", "x" * 161, "é" * 81, "x\ny", "x\x1by", "x\u202ey", "\ud800", None])
def test_plain_bounded_title(title):
    with pytest.raises(p.CalendarPracticeError) as err:
        spec(title=title)
    assert err.value.code == "title"


def test_unicode_title_is_exact_and_safe():
    assert spec(title="नमस्ते NEON [bold] ").title == "नमस्ते NEON [bold] "


@pytest.mark.parametrize("updates", [
    {"zone": "Mars/Unknown"}, {"zone": "../secret"}, {"zone": 7}, {"start": "2027-01-09T10:00:00"},
    {"start": "2027-01-09T10:00:00Z"}, {"start": "2027-01-09T10:00:00-00:00"},
    {"start": "2027-01-09T10:00:00+05:60"}, {"start": "2027-01-09T10:00:00+25:30"},
    {"start": "2027-02-30T10:00:00+05:30"}, {"start": "2027-01-09"},
    {"start": "2027-01-09T10:00:00.1+05:30"}, {"start": "1999-01-09T10:00:00+05:30"},
    {"end": "2027-01-09T10:00:00+05:30"}, {"end": "2027-01-09T09:00:00+05:30"},
    {"end": "2027-01-09T22:01:00+05:30"}, {"end": "2027-01-10T11:00:00+05:30"},
    {"end": "2027-01-09T11:00:00+05:00"},
])
def test_invalid_dates_offsets_timezone_and_duration(updates):
    with pytest.raises(p.CalendarPracticeError) as err:
        spec(**updates)
    assert err.value.code == "time"


@pytest.mark.parametrize("weeks", [0, 5, -1, True, 1.0, "2", None])
def test_bounded_recurrence(weeks):
    with pytest.raises(p.CalendarPracticeError) as err:
        spec(weeks=weeks)
    assert err.value.code == "recurrence"


def test_recurrence_preserves_wall_clock_and_shows_dst_shift():
    request = spec(zone="America/New_York", weeks=3, start="2024-03-03T10:00:00-05:00",
                   end="2024-03-03T11:00:00-05:00")
    slots = p.occurrences(request)
    assert [(x.start_local, x.start_utc) for x in slots] == [
        ("2024-03-03T10:00:00-05:00", "2024-03-03T15:00:00+00:00"),
        ("2024-03-10T10:00:00-04:00", "2024-03-10T14:00:00+00:00"),
        ("2024-03-17T10:00:00-04:00", "2024-03-17T14:00:00+00:00"),
    ]


@pytest.mark.parametrize("start,end", [
    ("2024-03-03T02:15:00-05:00", "2024-03-03T03:15:00-05:00"),
    ("2024-10-27T01:15:00-04:00", "2024-10-27T02:15:00-04:00"),
    ("2024-11-03T01:15:00-04:00", "2024-11-03T02:15:00-05:00"),
])
def test_series_blocks_future_or_initial_dst_gap_overlap(start, end):
    with pytest.raises(p.CalendarPracticeError) as err:
        spec(zone="America/New_York", weeks=2, start=start, end=end)
    assert err.value.code == "ambiguous"


def test_single_ambiguous_time_requires_and_honors_explicit_offset():
    early = spec(zone="America/New_York", start="2024-11-03T01:15:00-04:00", end="2024-11-03T01:45:00-04:00")
    late = spec(zone="America/New_York", start="2024-11-03T01:15:00-05:00", end="2024-11-03T01:45:00-05:00")
    assert p.occurrences(early)[0].start_utc == "2024-11-03T05:15:00+00:00"
    assert p.occurrences(late)[0].start_utc == "2024-11-03T06:15:00+00:00"
    with pytest.raises(p.CalendarPracticeError):
        spec(zone="America/New_York", start="2024-03-10T02:15:00-05:00", end="2024-03-10T03:45:00-04:00")


@pytest.mark.parametrize("updates", [
    {"start": "2027-01-06T18:30:00+05:30", "end": "2027-01-06T19:30:00+05:30"},
    {"zone": "UTC", "start": "2027-01-06T12:45:00Z", "end": "2027-01-06T13:00:00Z"},
    {"start": "2027-01-01T18:15:00+05:30", "end": "2027-01-01T18:45:00+05:30", "weeks": 2},
    {"start": "2027-01-22T18:15:00+05:30", "end": "2027-01-22T18:45:00+05:30", "guests": (p.GUESTS[0],)},
])
def test_any_conflict_including_later_occurrence_or_cross_timezone(scenario, updates):
    service, fixture, _, _ = scenario
    with pytest.raises(p.CalendarPracticeError) as err:
        stage(service, **updates)
    assert err.value.code == "conflict" and service.preview() is None
    fixture.apply.assert_not_called()


def test_adjacent_intervals_do_not_overlap(scenario):
    service, fixture, _, _ = scenario
    preview = stage(service, start="2027-01-06T19:00:00+05:30", end="2027-01-06T20:00:00+05:30")
    assert accept(service, preview).state == "simulated_applied"
    fixture.apply.assert_called_once()


@pytest.mark.parametrize("which,scope", [(0, "event"), (1, "series")])
def test_exact_single_or_whole_series_edit_shows_before_after(scenario, which, scope):
    service, fixture, _, _ = scenario
    snapshot = service.snapshot()
    old = snapshot.events[which]
    changed = replace(old.spec, title="Changed synthetic title", guests=p.GUESTS)
    preview = service.stage(changed, before=old, scope=scope)
    assert preview.change.action == "edit" and preview.change.before == old
    assert preview.change.after == changed and preview.change.target_id == old.event_id
    assert len(p.occurrences(old.spec)) == len(p.occurrences(changed)) == old.spec.weeks
    assert service.snapshot() == snapshot
    assert accept(service, preview).state == "simulated_applied"
    new = service.snapshot()
    assert new.revision == 1 and len(new.events) == len(snapshot.events)
    assert new.events[which] == p.EventRecord(old.event_id, old.revision + 1, changed)
    assert new.events[1 - which] == snapshot.events[1 - which]
    fixture.apply.assert_called_once()


@pytest.mark.parametrize("mode", ["wrong_id", "stale_revision", "wrong_scope", "single_occurrence", "change_count", "unchanged",
                                  "wrong_content", "conflict"])
def test_edit_fails_for_wrong_target_revision_scope_or_recurrence(scenario, mode):
    service, fixture, _, _ = scenario
    old = service.snapshot().events[1]
    changed = replace(old.spec, title="New title")
    scope = "series"
    if mode == "wrong_id":
        old = replace(old, event_id="unknown")
    elif mode == "stale_revision":
        old = replace(old, revision=2)
    elif mode == "wrong_scope":
        scope = "event"
    elif mode == "single_occurrence":
        scope = "occurrence"
    elif mode == "change_count":
        changed = replace(changed, weeks=2)
    elif mode == "unchanged":
        changed = old.spec
    elif mode == "wrong_content":
        old = replace(old, spec=replace(old.spec, title="Other event"))
    elif mode == "conflict":
        changed = spec(title="Conflict", start="2027-01-06T18:15:00+05:30", end="2027-01-06T18:45:00+05:30", weeks=3)
    with pytest.raises(p.CalendarPracticeError):
        service.stage(changed, before=old, scope=scope)
    fixture.apply.assert_not_called()


@pytest.mark.parametrize("mode", ["wrong_code", "blank", "replaced_preview", "other_preview", "mutated_title",
                                  "mutated_guest", "mutated_start", "mutated_scope", "mutated_digest", "mutated_expiry",
                                  "expired", "discarded", "cleared"])
def test_confirmation_is_exact_preview_and_expiry_bound(scenario, mode):
    service, fixture, _, clock = scenario
    preview = stage(service)
    code = preview.confirmation
    if mode == "wrong_code":
        code = "SIMULATE bad"
    elif mode == "blank":
        code = ""
    elif mode == "replaced_preview":
        preview = replace(preview)
    elif mode == "other_preview":
        preview = stage(p.CalendarPractice())
    elif mode == "mutated_title":
        object.__setattr__(preview.change.after, "title", "Different")
    elif mode == "mutated_guest":
        object.__setattr__(preview.change.after, "guests", (p.GUESTS[1],))
    elif mode == "mutated_start":
        object.__setattr__(preview.change.after, "start", "2027-01-09T09:00:00+05:30")
    elif mode == "mutated_scope":
        object.__setattr__(preview.change, "scope", "series")
    elif mode == "mutated_digest":
        object.__setattr__(preview, "digest", "x" * 64)
    elif mode == "mutated_expiry":
        object.__setattr__(preview, "expires_at", preview.expires_at + 100)
    elif mode == "expired":
        clock[0] += p.PREVIEW_SECONDS
    elif mode == "discarded":
        service.discard()
    elif mode == "cleared":
        service.clear()
    with pytest.raises(p.CalendarPracticeError):
        service.apply(preview, code)
    fixture.apply.assert_not_called()
    assert service.snapshot().revision == 0


def test_wrong_confirmation_then_exact_does_one_attempt(scenario):
    service, fixture, _, _ = scenario
    preview = stage(service)
    with pytest.raises(p.CalendarPracticeError):
        service.apply(preview, "no")
    assert accept(service, preview).state == "simulated_applied"
    fixture.apply.assert_called_once()


def test_pending_preview_cannot_be_overwritten_and_expiry_not_renewed(scenario):
    service, fixture, _, clock = scenario
    preview = stage(service)
    with pytest.raises(p.CalendarPracticeError, match="Discard"):
        stage(service, title="Second")
    clock[0] += 40
    assert service.preview() is preview and preview.expires_at == 190
    clock[0] = 190
    assert service.preview() is None and service.status().state == "expired"
    fixture.apply.assert_not_called()


def test_same_fixture_revision_changed_after_preview_no_apply(scenario):
    service, fixture, real, _ = scenario
    first = stage(service)
    other = p.CalendarPractice(fixture=real)
    second = stage(other, start="2027-01-10T10:00:00+05:30", end="2027-01-10T11:00:00+05:30")
    assert accept(other, second).state == "simulated_applied"
    assert accept(service, first).state == "not_attempted"
    fixture.apply.assert_not_called()
    assert service.snapshot().revision == 1


@pytest.mark.parametrize("changed", ["owner", "calendar", "event_revision", "event_content", "snapshot_revision"])
def test_changed_fixture_identity_or_snapshot_fails_preflight(scenario, changed):
    service, fixture, real, _ = scenario
    preview = stage(service)
    snapshot = real.snapshot()
    if changed == "owner":
        snapshot = replace(snapshot, owner="other@practice.invalid")
    elif changed == "calendar":
        snapshot = replace(snapshot, calendar_id="other")
    elif changed == "event_revision":
        snapshot = replace(snapshot, events=(replace(snapshot.events[0], revision=2), snapshot.events[1]))
    elif changed == "event_content":
        snapshot = replace(snapshot, events=(replace(snapshot.events[0], spec=replace(snapshot.events[0].spec, title="Other")), snapshot.events[1]))
    else:
        snapshot = replace(snapshot, revision=1)
    fixture.snapshot.return_value = snapshot
    assert accept(service, preview).state == "not_attempted"
    fixture.apply.assert_not_called()
    assert real.snapshot().revision == 0


@pytest.mark.parametrize("mode", ["timeout_after", "cancel_after", "wrong_receipt", "timeout_before"])
def test_uncertain_change_receipt_only_never_second_apply(scenario, mode):
    service, fixture, real, _ = scenario
    preview = stage(service)

    def possibly_apply(change, digest):
        if mode == "timeout_before":
            raise TimeoutError("private")
        receipt = real.apply(change, digest)
        if mode == "timeout_after":
            raise TimeoutError("private")
        if mode == "cancel_after":
            raise ToolExecutionCancelled()
        return replace(receipt, digest="wrong")

    fixture.apply.side_effect = possibly_apply
    assert accept(service, preview).state == "uncertain"
    assert service.preview() is None
    assert service.discard().state == "uncertain"
    with pytest.raises(p.CalendarPracticeError, match="reconcile"):
        stage(service, title="New")
    with pytest.raises(p.CalendarPracticeError, match="already attempted"):
        accept(service, preview)
    result = service.reconcile()
    assert result.state == ("uncertain" if mode == "timeout_before" else "simulated_applied")
    fixture.lookup.assert_called_once_with(preview.change.operation_id)
    fixture.apply.assert_called_once()
    assert real.snapshot().revision == (0 if mode == "timeout_before" else 1)


@pytest.mark.parametrize("mode", ["mismatch", "lookup_error", "absent"])
def test_uncertain_receipt_mismatch_does_not_claim_success(scenario, mode):
    service, fixture, real, _ = scenario
    preview = stage(service)
    fixture.apply.side_effect = TimeoutError("private")
    assert accept(service, preview).state == "uncertain"
    if mode == "mismatch":
        fixture.lookup.return_value = p.CalendarReceipt(preview.change.operation_id, "other", 1, 1, preview.digest)
    elif mode == "lookup_error":
        fixture.lookup.side_effect = TimeoutError()
    else:
        fixture.lookup.return_value = None
    assert service.reconcile().state == "uncertain"
    fixture.apply.assert_called_once()
    assert real.snapshot().revision == 0


def test_cancel_before_effect_does_not_enter_fixture(monkeypatch, scenario):
    service, fixture, _, _ = scenario
    preview = stage(service)
    monkeypatch.setattr(p, "check_tool_cancellation", Mock(side_effect=ToolExecutionCancelled()))
    assert accept(service, preview).state == "not_attempted"
    fixture.apply.assert_not_called()


def test_concurrent_duplicate_confirmation_only_one_application(scenario):
    service, fixture, _, _ = scenario
    preview = stage(service)

    def call():
        try:
            return accept(service, preview).state
        except p.CalendarPracticeError as err:
            return err.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: call(), range(2)))
    assert sorted(outcomes) == ["duplicate", "simulated_applied"]
    fixture.apply.assert_called_once()


def test_fixture_direct_duplicate_corrupt_or_stale_operation_rejected(scenario):
    service, _, real, _ = scenario
    preview = stage(service)
    with pytest.raises(p.CalendarPracticeError):
        real.apply(preview.change, "wrong_digest")
    assert real.snapshot().revision == 0
    real.apply(preview.change, preview.digest)
    with pytest.raises(p.CalendarPracticeError, match="already attempted"):
        real.apply(preview.change, preview.digest)
    assert real.snapshot().revision == 1


def test_clear_resets_only_synthetic_session(scenario):
    service, fixture, _, _ = scenario
    preview = stage(service)
    accept(service, preview)
    service.clear()
    fixture.clear.assert_called_once()
    assert service.snapshot().revision == 0 and len(service.snapshot().events) == 2
    assert service.preview() is None and service.status() is None
    assert stage(service).change.operation_id != preview.change.operation_id


def test_limits_and_no_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("Calendar practice must not access the network")
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    service = p.CalendarPractice()
    preview = stage(service)
    assert accept(service, preview).state == "simulated_applied"
    monkeypatch.setattr(p, "MAX_ATTEMPTS", 1)
    with pytest.raises(p.CalendarPracticeError, match="full"):
        stage(service, title="Other")
    # Limit fixed at the fixture's current event count, no invite allowed.
    monkeypatch.setattr(p, "MAX_ATTEMPTS", 32)
    monkeypatch.setattr(p, "MAX_EVENTS", 3)
    with pytest.raises(p.CalendarPracticeError, match="full"):
        stage(service, title="Other", start="2027-01-10T10:00:00+05:30", end="2027-01-10T11:00:00+05:30")


def test_cli_create_edit_list_and_main_never_model_or_google(monkeypatch, scenario):
    service, fixture, _, clock = scenario
    console, gmail, calendar = Mock(), Mock(), Mock()
    inputs = iter([
        "/comm calendar practice list", "/comm calendar practice invite", p.GUESTS[0], TITLE,
        "Asia/Kolkata", "2027-01-09T10:00:00+05:30", "2027-01-09T11:00:00+05:30", "2",
        "/comm calendar practice apply", "/comm calendar practice edit", "practice-series", "series",
        p.GUESTS[0] + "," + p.GUESTS[1], "Reschedule practice", "Asia/Kolkata",
        "2027-01-08T19:00:00+05:30", "2027-01-08T19:30:00+05:30",
        "/comm calendar practice apply", "/comm calendar practice status", "/clear",
        "/comm calendar practice status", "/exit",
    ])

    def user_input(prompt):
        if prompt.startswith("Type SIMULATE"):
            return service.preview().confirmation
        return next(inputs)

    console.input.side_effect = user_input
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "CommunicationCommands", lambda c: CommunicationCommands(
        c, session=gmail, calendar=calendar, calendar_practice=service, clock=lambda: clock[0]))
    assert main.main() == 0
    provider.generate.assert_not_called()
    gmail.connect.assert_not_called()
    calendar.connect.assert_not_called()
    calendar.read.assert_not_called()
    assert fixture.apply.call_count == 2
    output = "\n".join(call.args[0] for call in console.print.call_args_list)
    assert "BEFORE: Practice weekly review" in output and "AFTER: Reschedule practice" in output
    assert TITLE in output and "UTC:" in output and "No real calendar event" in output
    assert "No active Calendar practice operation" in output
    assert service.snapshot().revision == 0
    assert all(call.kwargs.get("markup") is False for call in console.print.call_args_list if TITLE in call.args[0])


@pytest.mark.parametrize("mode", ["bad_target", "bad_scope", "bad_guests", "cancel"])
def test_cli_rejects_bad_edit_and_cancel_without_effect(scenario, mode):
    service, fixture, _, clock = scenario
    console = Mock()
    args = {
        "bad_target": ["not-found"],
        "bad_scope": ["practice-series", "occurrence"],
        "bad_guests": ["outside@example.com", TITLE, "Asia/Kolkata", "2027-01-09T10:00:00+05:30", "2027-01-09T11:00:00+05:30", "1"],
        "cancel": [KeyboardInterrupt()],
    }[mode]
    console.input.side_effect = args
    cli = CommunicationCommands(console, calendar_practice=service, clock=lambda: clock[0])
    cli.handle("calendar practice edit" if mode in {"bad_target", "bad_scope"} else "calendar practice invite")
    fixture.apply.assert_not_called()
    assert service.preview() is None
