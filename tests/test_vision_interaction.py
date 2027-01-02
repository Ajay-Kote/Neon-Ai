"""Phase 4C: one approved, scoped, independently verified practice action."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.desktop.screenshots import CapturedFrame
from neon.tools.execution import ToolActionError, ToolExecutionCancelled
from neon.vision import interaction as i
from neon.vision.cli import VisionCommands
from neon.vision.grounding import GroundedControl, InspectionResult, WindowScope
from neon.vision.observation import ObservationSession
from neon.vision.recovery import PracticeStep, ReadingTimeout
from neon.vision.practice_fixture import CLASS_NAME, BUTTON_LABEL, SAMPLE_TEXT

IDENTITY = (11, 22, 33, 12345.0, CLASS_NAME)
BOUNDS = (0, 0, 100, 100)
DISPLAYS = ((BOUNDS, True),)
BUTTON = i.Control(12, (5, 5, 30, 20))
EDIT = i.Control(13, (5, 40, 80, 60))
COUNTER = i.Control(14, (40, 5, 90, 20))
INITIAL = i.PracticeState(BUTTON, EDIT, COUNTER, "0", "")
SCOPE = WindowScope(identity=IDENTITY, bounds=BOUNDS, displays=DISPLAYS, window_dpi=96)


def grounded():
    return InspectionResult(controls=(
        GroundedControl(role="button", label=BUTTON_LABEL, bounds=BUTTON.bounds, enabled=True),
        GroundedControl(role="edit", label="", bounds=EDIT.bounds, enabled=True),
    ), limited=False, visited=2)


@pytest.fixture
def scenario():
    time = [100.]
    capture = Mock()
    capture.capture_frame.return_value = CapturedFrame(
        BOUNDS, DISPLAYS, datetime.now(timezone.utc), IDENTITY, 96, b"\x01\x02\x03\xff" * 10000,
    )
    session = ObservationSession(capture=capture, clock=lambda: time[0])
    process = Mock(pid=22)
    launch_enter, launch_exit = Mock(), Mock()

    @contextmanager
    def launcher(token):
        launch_enter(token)
        try:
            yield process
        finally:
            launch_exit()

    native = Mock()
    native.locate.return_value = IDENTITY
    native.snapshot.return_value = INITIAL
    grounding = Mock()
    grounding.inspect.return_value = grounded()
    service = i.PracticeService(launch=launcher, native=lambda: native, session=lambda: session,
                                grounding=lambda: grounding, clock=lambda: time[0],
                                wait=lambda seconds: time.__setitem__(0, time[0] + seconds))
    return SimpleNamespace(service=service, native=native, grounding=grounding, session=session,
                           capture=capture, launch=launch_enter, close=launch_exit, process=process, time=time)


@pytest.mark.parametrize("action,after", [
    ("click", replace(INITIAL, count="1")),
    ("type", replace(INITIAL, value=SAMPLE_TEXT)),
])
def test_one_approved_action_and_independent_postcondition(scenario, action, after):
    s = scenario
    s.native.snapshot.side_effect = [INITIAL, after]
    result = s.service.run(action, approved=True)
    assert result.action == action and result.verified
    assert result.outcome == "verified"
    assert result.steps == (*tuple(PracticeStep(step, "ok") for step in (
        "launch", "foreground", "observe", "ground", "precheck", "deliver", "verify",
    )), PracticeStep("cleanup", "requested"), PracticeStep("discard", "ok"))
    s.launch.assert_called_once()
    s.close.assert_called_once()
    s.capture.capture_frame.assert_called_once_with("window", None, max_pixels=16_000_000,
                                                    measure_window_dpi=True, expected_window_identity=IDENTITY)
    s.grounding.inspect.assert_called_once_with(s.session, approved=True)
    s.native.perform.assert_called_once()
    process, token, scope, selected, previous, _ = s.native.perform.call_args.args
    assert process is s.process and token == s.launch.call_args.args[0]
    assert scope == SCOPE and selected == action and previous == INITIAL
    assert s.native.snapshot.call_count == 2
    assert s.session.latest() is None


@pytest.mark.parametrize("action,approved", [("click", False), ("type", 1), ("send", True)])
def test_no_effect_without_exact_approval(scenario, action, approved):
    with pytest.raises(ToolActionError):
        scenario.service.run(action, approved=approved)
    scenario.launch.assert_not_called()
    scenario.native.perform.assert_not_called()


@pytest.mark.parametrize("change", ["limited", "duplicate", "disabled", "wrong_label", "wrong_bounds",
                                    "counter_changed", "edit_not_empty", "expired", "different_identity"])
def test_rejects_uncertain_or_changed_grounding(scenario, change):
    s = scenario
    known = grounded()
    if change == "limited":
        s.grounding.inspect.return_value = known.model_copy(update={"limited": True})
    elif change == "duplicate":
        s.grounding.inspect.return_value = known.model_copy(update={"controls": known.controls+(known.controls[0],), "visited": 3})
    elif change in {"disabled", "wrong_label", "wrong_bounds"}:
        data = {"disabled": {"enabled": False}, "wrong_label": {"label": "Other"},
                "wrong_bounds": {"bounds": (5, 5, 31, 20)}}[change]
        s.grounding.inspect.return_value = known.model_copy(update={"controls": (known.controls[0].model_copy(update=data),)})
    elif change == "counter_changed":
        s.native.snapshot.return_value = replace(INITIAL, count="1")
    elif change == "edit_not_empty":
        s.native.snapshot.return_value = replace(INITIAL, value="other")
    elif change == "expired":
        def late(*args, **kwargs):
            s.time[0] += 20
            return known
        s.grounding.inspect.side_effect = late
    else:
        s.capture.capture_frame.return_value = replace(s.capture.capture_frame.return_value,
                                                       window_identity=(99, 22, 33, 12345., CLASS_NAME))
    result = s.service.run("click", approved=True)
    assert result.outcome == "not_delivered" and not result.verified
    s.native.perform.assert_not_called()
    s.close.assert_called_once()
    assert s.session.latest() is None


def test_focus_wait_is_bounded_and_does_not_capture_another_window(scenario):
    s = scenario
    s.native.locate.return_value = None
    result = s.service.run("click", approved=True)
    assert result.outcome == "not_delivered"
    assert PracticeStep("foreground", "blocked") in result.steps
    assert s.time[0] >= 110 and s.native.locate.call_count <= 102
    s.capture.capture_frame.assert_not_called()
    s.native.perform.assert_not_called()
    s.close.assert_called_once()


@pytest.mark.parametrize("after", [
    INITIAL, replace(INITIAL, count="2"), replace(INITIAL, count="1", value="unexpected"),
    replace(INITIAL, button=i.Control(99, BUTTON.bounds), count="1"),
    ToolActionError("focus changed", status="unverified"), RuntimeError("private platform error"),
])
def test_no_retry_and_no_success_claim_if_postcondition_not_proven(scenario, after):
    scenario.native.snapshot.side_effect = [INITIAL, after]
    result = scenario.service.run("click", approved=True)
    assert result.outcome == "uncertain" and not result.verified
    assert PracticeStep("verify", "uncertain") in result.steps
    scenario.native.perform.assert_called_once()
    scenario.close.assert_called_once()
    assert scenario.session.latest() is None


@pytest.mark.parametrize("error", [ToolExecutionCancelled(), ToolActionError("unknown delivery", status="unverified"),
                                  RuntimeError("private platform exception")])
def test_delivery_failure_never_retries_or_leaks_platform_exception(scenario, error):
    scenario.native.perform.side_effect = error
    result = scenario.service.run("type", approved=True)
    assert result.outcome == "uncertain" and not result.verified
    assert PracticeStep("deliver", "uncertain") in result.steps
    assert "private" not in repr(result)
    scenario.native.perform.assert_called_once()
    scenario.native.snapshot.assert_called_once()
    scenario.close.assert_called_once()


@pytest.fixture
def native_fixture(monkeypatch):
    backend = Mock()
    gui = backend.gui
    process = Mock(pid=22)
    process.poll.return_value = None
    backend.available.return_value = True
    backend.physical_pixels.side_effect = nullcontext
    gui.FindWindow.return_value = 11
    gui.GetForegroundWindow.return_value = 11
    token = "a" * 32
    backend.windows.inspect.return_value = SimpleNamespace(pid=22, window_class=CLASS_NAME, identity=IDENTITY)
    gui.GetWindowText.return_value = i.title_for(token)
    gui.GetDlgItem.side_effect = lambda _, ident: {i.BUTTON_ID: 12, i.EDIT_ID: 13, i.COUNTER_ID: 14}[ident]
    gui.GetParent.return_value = 11
    backend.windows.process.GetWindowThreadProcessId.return_value = (33, 22)
    gui.GetClassName.side_effect = lambda hwnd: {12: "Button", 13: "Edit", 14: "Static"}[hwnd]
    gui.IsWindowVisible.return_value = gui.IsWindowEnabled.return_value = True
    gui.GetWindowRect.side_effect = lambda hwnd: {12: BUTTON.bounds, 13: EDIT.bounds, 14: COUNTER.bounds}[hwnd]
    backend.user.IsWindowUnicode.return_value = True
    gui.WindowFromPoint.side_effect = lambda point: 12 if point[1] < 20 else 13
    gui.GetWindowLong.return_value = 0
    values = {12: BUTTON_LABEL, 13: "", 14: "0"}
    delivered = []

    def message(hwnd, msg, param=0, buffer=None):
        if msg == i.WM_GETTEXTLENGTH:
            return len(values[hwnd])
        if msg == i.WM_GETTEXT:
            raw = values[hwnd].encode("utf-16-le")
            buffer.raw = raw + b"\0\0"
            return len(values[hwnd])
        if msg == 0x00D2:
            return 0
        if msg == i.BM_CLICK:
            delivered.append((hwnd, msg))
            values[14] = "1"
            return 0
        if msg == i.WM_SETTEXT:
            delivered.append((hwnd, msg))
            values[hwnd] = buffer.raw.decode("utf-16-le").rstrip("\0")
            return 1
        pytest.fail("Unexpected message")
    backend._editor_message.side_effect = message
    monkeypatch.setattr(i, "NativeInput", lambda: backend)
    scope_check = Mock()
    monkeypatch.setattr(i, "verify_scope", scope_check)
    return SimpleNamespace(native=i.NativePractice(), backend=backend, gui=gui, process=process, token=token,
                           values=values, delivered=delivered, scope_check=scope_check)


@pytest.mark.parametrize("action,hwnd,message,expected_value", [
    ("click", 12, i.BM_CLICK, ("1", "")), ("type", 13, i.WM_SETTEXT, ("0", SAMPLE_TEXT)),
])
def test_native_messages_target_only_exact_fixture_control(native_fixture, action, hwnd, message, expected_value):
    n = native_fixture
    before = n.native.snapshot(n.process, n.token, SCOPE, action)
    assert before == INITIAL
    n.native.perform(n.process, n.token, SCOPE, action, before, lambda: True)
    after = n.native.snapshot(n.process, n.token, SCOPE, action)
    assert n.delivered == [(hwnd, message)]
    assert (after.count, after.value) == expected_value
    n.backend.user.SendInput.assert_not_called()
    n.backend.move.assert_not_called()
    n.backend.write_clipboard.assert_not_called()
    assert n.scope_check.call_count >= 6


@pytest.mark.parametrize("change", ["foreign_pid", "wrong_class", "wrong_parent", "disabled", "hidden",
                                    "covered", "invalid_bounds", "password", "read_only", "not_unicode",
                                    "focus", "closed", "expired", "changed_value", "escape", "scope"])
def test_native_revalidates_and_refuses_unsafe_delivery(native_fixture, change):
    n = native_fixture
    n.native.snapshot(n.process, n.token, SCOPE, "type")
    if change == "foreign_pid":
        n.backend.windows.process.GetWindowThreadProcessId.return_value = (33, 99)
    elif change == "wrong_class":
        n.gui.GetClassName.side_effect = None
        n.gui.GetClassName.return_value = "Other"
    elif change == "wrong_parent":
        n.gui.GetParent.return_value = 99
    elif change == "disabled":
        n.gui.IsWindowEnabled.return_value = False
    elif change == "hidden":
        n.gui.IsWindowVisible.return_value = False
    elif change == "covered":
        n.gui.WindowFromPoint.side_effect = None
        n.gui.WindowFromPoint.return_value = 99
    elif change == "invalid_bounds":
        n.gui.GetWindowRect.side_effect = None
        n.gui.GetWindowRect.return_value = (-1, 0, 100, 101)
    elif change == "password":
        n.gui.GetWindowLong.return_value = 0x20
    elif change == "read_only":
        n.gui.GetWindowLong.return_value = 0x800
    elif change == "not_unicode":
        n.backend.user.IsWindowUnicode.return_value = False
    elif change == "focus":
        n.gui.GetForegroundWindow.return_value = 99
    elif change == "closed":
        n.process.poll.return_value = 0
    elif change == "changed_value":
        n.values[13] = "already changed"
    elif change == "escape":
        n.backend.emergency.side_effect = ToolExecutionCancelled()
    elif change == "scope":
        n.scope_check.side_effect = ToolActionError("geometry changed", status="unverified")
    with pytest.raises((ToolActionError, ToolExecutionCancelled)):
        n.native.perform(n.process, n.token, SCOPE, "type", INITIAL, lambda: change != "expired")
    assert not n.delivered


@pytest.mark.parametrize("answer", ["", "n", "yes", KeyboardInterrupt(), EOFError()])
def test_cli_decline_or_cancel_does_not_start_practice(answer):
    console, practice = Mock(), Mock()
    if isinstance(answer, str):
        console.input.return_value = answer
    else:
        console.input.side_effect = answer
    VisionCommands(console, practice=practice).handle("practice click")
    practice.run.assert_not_called()


def test_cli_invalid_action_does_not_start_practice():
    console, practice = Mock(), Mock()
    VisionCommands(console, practice=practice).handle("practice click 999 999")
    console.input.assert_not_called()
    practice.run.assert_not_called()


def test_cli_privacy_and_verified_presentation(monkeypatch):
    console, practice = Mock(), Mock()
    console.input.side_effect = ["/vision practice type", "y", "/exit"]
    practice.run.return_value = i.PracticeResult("type", "verified", (PracticeStep("verify", "ok"),))
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "VisionCommands", lambda c: VisionCommands(c, practice=practice))
    assert main.main() == 0
    provider.generate.assert_not_called()
    practice.run.assert_called_once()
    assert practice.run.call_args.args == ("type",)
    assert practice.run.call_args.kwargs["approved"] is True
    assert any("sample value matches" in str(call) for call in console.print.call_args_list)


def test_fixture_token_validation_is_exact():
    assert i.title_for("a"*32).endswith("a"*32)
    for token in ("", "a"*33, "../bad", "A"*32, "a"*31+"\n"):
        with pytest.raises(ValueError):
            i.title_for(token)


def test_expiry_after_delivery_is_not_verified(scenario):
    s = scenario
    def deliver(*args):
        assert args[-1]()
        s.time[0] += 20
    s.native.perform.side_effect = deliver
    s.native.snapshot.side_effect = [INITIAL, replace(INITIAL, count="1")]
    assert s.service.run("click", approved=True).outcome == "uncertain"
    s.native.perform.assert_called_once()


def test_delivery_timeout_is_ambiguous_without_retry(native_fixture):
    n = native_fixture
    normal = n.backend._editor_message.side_effect
    n.backend._editor_message.side_effect = lambda hwnd, msg, *args, **kwargs: (
        None if msg == i.WM_SETTEXT else normal(hwnd, msg, *args, **kwargs))
    with pytest.raises(ToolActionError, match="may have occurred"):
        n.native.perform(n.process, n.token, SCOPE, "type", INITIAL, lambda: True)
    sent = [x for x in n.backend._editor_message.call_args_list if x.args[1] == i.WM_SETTEXT]
    assert len(sent) == 1 and sent[0].args[0] == EDIT.hwnd


def test_launch_is_fixed_and_cleans_up_only_the_owned_process(monkeypatch):
    import sys
    process = Mock()
    process.poll.return_value = None
    popen = Mock(return_value=process)
    monkeypatch.setattr(i, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    monkeypatch.setattr(i.subprocess, "Popen", popen)
    with i.launch_fixture("a"*32) as child:
        assert child is process
    assert popen.call_args.args[0] == [sys.executable, "-E", "-m", "neon.vision.practice_fixture", "a"*32]
    assert popen.call_args.kwargs["shell"] is False
    process.terminate.assert_called_once()
    process.wait.assert_called_once_with(timeout=2)


def test_fixture_wndproc_only_changes_counter_for_its_exact_button(monkeypatch):
    import ctypes
    import sys
    from neon.vision import practice_fixture as f

    # Exercise the actual fixture callback with a fake Win32 message pump;
    # no OS window or global interaction is launched from the test.
    constants = SimpleNamespace(
        WM_COMMAND=0x111, WM_TIMER=0x113, WM_DESTROY=2, IDC_ARROW=32512, COLOR_WINDOW=5,
        WS_OVERLAPPED=0, WS_CAPTION=1, WS_SYSMENU=2, WS_MINIMIZEBOX=4, CW_USEDEFAULT=0,
        WS_CHILD=8, WS_VISIBLE=16, WS_TABSTOP=32, BS_PUSHBUTTON=0, WS_BORDER=64, ES_AUTOHSCROLL=128,
        SW_SHOWNORMAL=1,
    )
    gui, api, user = Mock(), Mock(), Mock()
    gui.WNDCLASS.side_effect = SimpleNamespace
    gui.CreateWindow.side_effect = lambda *args: args[8] if args[8] else 100
    user.SetTimer.return_value = 1
    api.GetModuleHandle.return_value = 1
    monkeypatch.setattr(f, "sys", SimpleNamespace(platform="win32", argv=[]))
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setitem(sys.modules, "win32con", constants)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: user, raising=False)

    def pump():
        callback = gui.RegisterClass.call_args.args[0].lpfnWndProc
        callback(100, constants.WM_COMMAND, f.BUTTON_ID, 999)  # forged sender
        callback(100, constants.WM_COMMAND, f.BUTTON_ID | 0x10000, f.BUTTON_ID)  # wrong notification
        gui.SetWindowText.assert_not_called()
        callback(100, constants.WM_COMMAND, f.BUTTON_ID, f.BUTTON_ID)
        gui.SetWindowText.assert_called_once_with(f.COUNTER_ID, "1")
        callback(100, constants.WM_TIMER, 1, 0)
        gui.DestroyWindow.assert_called_once_with(100)
    gui.PumpMessages.side_effect = pump
    assert f.main(["b"*32]) == 0
    user.SetTimer.assert_called_once_with(100, 1, 60000, None)


def test_native_checks_control_again_at_delivery_boundary(native_fixture):
    n = native_fixture
    normal = n.gui.GetDlgItem.side_effect
    seen = []
    def changing(root, ident):
        if ident == i.EDIT_ID:
            seen.append(ident)
            if len(seen) > 1:
                return 99
        return normal(root, ident)
    n.gui.GetDlgItem.side_effect = changing
    original_class = n.gui.GetClassName.side_effect
    original_bounds = n.gui.GetWindowRect.side_effect
    n.gui.GetClassName.side_effect = lambda hwnd: "Edit" if hwnd == 99 else original_class(hwnd)
    n.gui.GetWindowRect.side_effect = lambda hwnd: EDIT.bounds if hwnd == 99 else original_bounds(hwnd)
    n.gui.WindowFromPoint.side_effect = lambda point: 99 if len(seen) > 1 else 13 if point[1] >= 20 else 12
    with pytest.raises(ToolActionError):
        n.native.perform(n.process, n.token, SCOPE, "type", INITIAL, lambda: True)
    assert not n.delivered


@pytest.mark.parametrize("action,after", [
    ("click", replace(INITIAL, count="1")),
    ("type", replace(INITIAL, value=SAMPLE_TEXT)),
])
def test_4d_single_read_retry_has_fresh_same_scope_and_original_deadline(scenario, action, after):
    s = scenario
    inspected = []

    def inspect(session, *, approved):
        assert approved is True
        observation = session.latest()
        inspected.append(observation)
        if len(inspected) == 1:
            s.time[0] += 12
            session.clear()  # actual worker drops a timed-out response
            raise ReadingTimeout()
        assert session.remaining() == 3
        return grounded()

    s.grounding.inspect.side_effect = inspect
    s.native.snapshot.side_effect = [INITIAL, INITIAL, after]
    progress = Mock()
    result = s.service.run(action, approved=True, progress=progress)
    assert result.verified
    assert [step for step in result.steps if step.name in {"ground", "recover"}] == [
        PracticeStep("ground", "retry"), PracticeStep("recover", "ok"), PracticeStep("ground", "ok"),
    ]
    assert inspected[0].id != inspected[1].id
    assert inspected[0].window_identity == inspected[1].window_identity == IDENTITY
    assert inspected[0].expires_at == inspected[1].expires_at == 115
    assert s.capture.capture_frame.call_count == 2
    assert all(call.kwargs["expected_window_identity"] == IDENTITY
               for call in s.capture.capture_frame.call_args_list)
    s.native.perform.assert_called_once()
    s.launch.assert_called_once()
    s.close.assert_called_once()
    assert s.session.latest() is None
    assert any("one bounded retry" in call.args[0] for call in progress.call_args_list)


@pytest.mark.parametrize("change", ["expired", "changed_focus", "changed_initial_value", "changed_identity",
                                    "changed_bounds", "changed_dpi", "changed_displays",
                                    "blank_capture", "recapture_expired", "cancelled"])
def test_4d_retry_scope_is_fail_closed(scenario, change):
    s = scenario
    frame = s.capture.capture_frame.return_value

    def inspect(session, *, approved):
        s.time[0] += 16 if change == "expired" else 12
        session.clear()
        if change == "changed_focus":
            s.native.snapshot.side_effect = i.rejected()
        elif change == "changed_initial_value":
            s.native.snapshot.return_value = replace(INITIAL, value="other")
        elif change == "changed_identity":
            s.capture.capture_frame.return_value = replace(frame, window_identity=(99, 22, 33, 12345., CLASS_NAME))
        elif change == "changed_bounds":
            s.capture.capture_frame.return_value = replace(frame, bounds=(1, 1, 101, 101))
        elif change == "changed_dpi":
            s.capture.capture_frame.return_value = replace(frame, window_dpi=144)
        elif change == "changed_displays":
            s.capture.capture_frame.return_value = replace(frame, displays=(((0, 0, 200, 200), True),))
        elif change == "blank_capture":
            s.capture.capture_frame.return_value = replace(frame, pixels=b"\0" * 40000)
        elif change == "recapture_expired":
            def late(*args, **kwargs):
                s.time[0] += 4
                return frame
            s.capture.capture_frame.side_effect = late
        elif change == "cancelled":
            s.native.snapshot.side_effect = ToolExecutionCancelled()
        raise ReadingTimeout()

    s.grounding.inspect.side_effect = inspect
    result = s.service.run("click", approved=True)
    assert result.outcome == ("cancelled" if change == "cancelled" else "not_delivered")
    assert not result.verified
    assert PracticeStep("ground", "retry") in result.steps
    assert PracticeStep("recover", "cancelled" if change == "cancelled" else "blocked") in result.steps
    assert s.grounding.inspect.call_count == 1
    s.native.perform.assert_not_called()
    s.close.assert_called_once()
    assert s.session.latest() is None
    if change in {"expired", "changed_focus", "changed_initial_value", "cancelled"}:
        s.capture.capture_frame.assert_called_once()


def test_4d_second_read_timeout_is_never_retried(scenario):
    s = scenario
    s.grounding.inspect.side_effect = ReadingTimeout()
    result = s.service.run("click", approved=True)
    assert result.outcome == "not_delivered"
    assert result.steps.count(PracticeStep("ground", "retry")) == 1
    assert PracticeStep("ground", "timeout") in result.steps
    assert s.capture.capture_frame.call_count == 2
    assert s.grounding.inspect.call_count == 2
    s.native.perform.assert_not_called()
    s.close.assert_called_once()


@pytest.mark.parametrize("error", [i.rejected(), i.ToolUnsupported("private platform path"),
                                  RuntimeError("private UI data"), ToolExecutionCancelled(), KeyboardInterrupt()])
def test_4d_other_read_failures_are_not_recoverable(scenario, error):
    s = scenario
    s.grounding.inspect.side_effect = error
    result = s.service.run("click", approved=True)
    cancelled = isinstance(error, (KeyboardInterrupt, ToolExecutionCancelled))
    assert result.outcome == ("cancelled" if cancelled else "not_delivered")
    status = "cancelled" if cancelled else "unavailable" if isinstance(error, i.ToolUnsupported) else "blocked"
    assert PracticeStep("ground", status) in result.steps
    assert "private" not in repr(result)
    s.capture.capture_frame.assert_called_once()
    s.grounding.inspect.assert_called_once()
    s.native.perform.assert_not_called()
    s.close.assert_called_once()


def test_4d_changed_native_control_after_recovery_is_blocked(scenario):
    s = scenario
    s.grounding.inspect.side_effect = [ReadingTimeout(), grounded()]
    s.native.snapshot.side_effect = [INITIAL, replace(INITIAL, counter=i.Control(99, COUNTER.bounds))]
    result = s.service.run("click", approved=True)
    assert result.outcome == "not_delivered"
    assert PracticeStep("precheck", "blocked") in result.steps
    s.native.perform.assert_not_called()


@pytest.mark.parametrize("error", [ReadingTimeout(), ToolExecutionCancelled(), KeyboardInterrupt()])
def test_4d_no_retry_even_for_read_timeout_or_cancel_after_effect(scenario, error):
    s = scenario
    s.native.snapshot.side_effect = [INITIAL, error]
    result = s.service.run("type", approved=True)
    assert result.outcome == "uncertain"
    assert PracticeStep("verify", "uncertain") in result.steps
    assert not any(step.name == "recover" for step in result.steps)
    s.native.perform.assert_called_once()
    s.capture.capture_frame.assert_called_once()
    s.close.assert_called_once()


@pytest.mark.parametrize("outcome,expected", [
    ("not_delivered", "No effect attempted"),
    ("cancelled", "cancelled before delivery"),
    ("uncertain", "may have occurred. No retry."),
])
def test_4d_cli_reports_partial_outcome_without_sensitive_content(outcome, expected):
    console, practice = Mock(), Mock()
    console.input.return_value = "y"
    practice.run.return_value = i.PracticeResult("click", outcome, (
        PracticeStep("ground", "retry"), PracticeStep("recover", "blocked"), PracticeStep("discard", "ok"),
    ))
    VisionCommands(console, practice=practice).handle("practice click")
    printed = "\n".join(call.args[0] for call in console.print.call_args_list)
    assert expected in printed and "Practice step report" in printed
    assert "timeout, recovery considered" in printed and "Discard observation: completed" in printed
    assert "Practice action verified" not in printed
    assert "one same-window read-only retry" in console.input.call_args.args[0]
    practice.run.assert_called_once()


def test_4d_integration_real_reader_second_worker_has_remaining_budget(scenario, monkeypatch):
    import sys
    import subprocess
    from neon.vision import grounding

    s = scenario
    monkeypatch.setattr(grounding, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    calls = []
    def worker(*args, **kwargs):
        calls.append(kwargs)
        assert s.session.latest() is not None
        if len(calls) == 1:
            s.time[0] += 12
            raise subprocess.TimeoutExpired("worker", 12)
        return SimpleNamespace(returncode=0, stdout=grounded().model_dump_json().encode())
    s.service._grounding = lambda: grounding.GroundingService(run=worker)
    s.native.snapshot.side_effect = [INITIAL, INITIAL, replace(INITIAL, count="1")]
    result = s.service.run("click", approved=True)
    assert result.verified and [call["timeout"] for call in calls] == [12, 3]
    assert calls[0]["input"] == calls[1]["input"]
    s.native.perform.assert_called_once()


def test_4d_cancellation_before_launch_does_not_create_window(scenario, monkeypatch):
    s = scenario
    monkeypatch.setattr(i, "check_tool_cancellation", Mock(side_effect=ToolExecutionCancelled()))
    result = s.service.run("click", approved=True)
    assert result.outcome == "cancelled"
    assert result.steps == (PracticeStep("launch", "cancelled"), PracticeStep("discard", "ok"))
    s.launch.assert_not_called()
    s.native.perform.assert_not_called()


def test_4d_expiry_during_delivery_preview_does_not_attempt_effect(scenario):
    s = scenario
    def progress(message):
        if "Delivering one" in message:
            s.time[0] += 16
    result = s.service.run("click", approved=True, progress=progress)
    assert result.outcome == "not_delivered"
    assert PracticeStep("deliver", "blocked") in result.steps
    assert PracticeStep("cleanup", "requested") in result.steps
    s.native.perform.assert_not_called()


def test_4d_cleanup_failure_does_not_claim_complete_success(scenario):
    s = scenario
    s.close.side_effect = RuntimeError("private cleanup failure")
    s.native.snapshot.side_effect = [INITIAL, replace(INITIAL, count="1")]
    result = s.service.run("click", approved=True)
    assert result.outcome == "uncertain"
    assert PracticeStep("verify", "ok") in result.steps
    assert PracticeStep("cleanup", "uncertain") in result.steps
    assert PracticeStep("discard", "ok") in result.steps
    assert "private" not in repr(result)
    s.native.perform.assert_called_once()
