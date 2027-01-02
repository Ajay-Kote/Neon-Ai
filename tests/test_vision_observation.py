"""Offline Phase 4A fixture tests; no real desktop, input events or providers."""

from dataclasses import asdict, replace
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.desktop import screenshots
from neon.tools.execution import ToolActionError
from neon.vision.cli import VisionCommands
from neon.vision.observation import OBSERVATION_TTL, ObservationSession
from support.desktop_windows import CHROME
from test_screenshots import DISPLAYS, capture  # noqa: F401 - reusable native fixture


def synthetic_frame(**changes):
    defaults = dict(
        bounds=(-5, -1, 0, 3), displays=DISPLAYS,
        captured_at=datetime(2027, 1, 2, tzinfo=timezone.utc),
        window_identity=None, window_dpi=None, pixels=b"\x01\x02\x03\xff" * 20,
    )
    return screenshots.CapturedFrame(**(defaults | changes))


@pytest.fixture
def observer():
    source = Mock()
    source.capture_frame.return_value = synthetic_frame()
    times = [100.0]
    session = ObservationSession(capture=source, clock=lambda: times[0])
    return source, session, times


def test_local_observation_has_physical_origin_and_no_raw_pixels(observer):
    source, session, times = observer
    observation = session.observe("monitor", 2, approved=True)
    source.capture_frame.assert_called_once_with(
        "monitor", 2, max_pixels=16_000_000, measure_window_dpi=False,
    )
    assert observation.bounds == (-5, -1, 0, 3)
    assert observation.width == 5 and observation.height == 4
    assert observation.coordinate_space == "physical_pixels"
    assert observation.dpi_context == "per_monitor_v2"
    assert observation.captured_at.tzinfo is not None
    assert session.latest() is observation
    assert session.remaining() == OBSERVATION_TTL
    assert "pixels" not in asdict(observation)
    assert not hasattr(observation, "pixels")
    times[0] += OBSERVATION_TTL
    assert session.latest() is None
    assert session.remaining() == 0


@pytest.mark.parametrize(("target", "monitor", "approved"), [
    ("primary", None, False),
    ("primary", None, "y"),
    ("all", None, True),
    ("region", None, True),
    ("monitor", None, True),
    ("monitor", -1, True),
    ("monitor", 33, True),
    ("monitor", True, True),
    ("window", 1, True),
])
def test_invalid_or_unapproved_targets_do_not_capture(observer, target, monitor, approved):
    source, session, _ = observer
    with pytest.raises(ToolActionError):
        session.observe(target, monitor, approved=approved)
    assert session.latest() is None
    source.capture_frame.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"pixels": b""},
    {"pixels": b"\0" * 80},
    {"pixels": b"\0\0\0\xff" * 20},
    {"bounds": (0, 0, 0, 0)},
    {"bounds": (0, 0, 40001, 40001)},
    {"coordinate_space": "logical_pixels"},
    {"dpi_context": "unverified"},
])
def test_unreadable_observation_invalidates_previous_handle(observer, changes):
    source, session, _ = observer
    assert session.observe("primary", approved=True)
    source.capture_frame.return_value = synthetic_frame(**changes)
    with pytest.raises(ToolActionError) as exc:
        session.observe("primary", approved=True)
    assert exc.value.status == "unverified"
    assert session.latest() is None


def test_capture_new_handle_and_clear_invalidate_old_metadata(observer):
    _, session, _ = observer
    first = session.observe("primary", approved=True)
    second = session.observe("primary", approved=True)
    assert first.id != second.id
    assert session.latest() is second
    session.clear()
    assert session.latest() is None


def test_native_observation_reuses_capture_without_saving_or_input(capture):
    backend, pixels, _, directory, sequence = capture
    backend.user.GetDpiForWindow.return_value = 144
    session = ObservationSession(capture=screenshots.ScreenshotService(None, directory))
    observation = session.observe("window", approved=True)
    assert observation.window_identity == CHROME.identity
    assert observation.window_dpi == 144
    assert observation.bounds == (0, 0, 3, 2)
    assert sequence == ["dpi-enter", "pixels", "dpi-exit"]
    assert backend.user.GetDpiForWindow.call_count == 2
    pixels.assert_called_once()
    backend.move.assert_not_called()
    backend.user.SendInput.assert_not_called()
    assert not directory.exists()


@pytest.mark.parametrize("condition", ["dpi", "focus", "layout", "occlusion", "short_frame", "unavailable"])
def test_native_changes_or_protected_capture_never_return_handle(capture, condition):
    backend, pixels, _, directory, _ = capture
    backend.user.GetDpiForWindow.return_value = 96
    if condition == "dpi":
        backend.user.GetDpiForWindow.side_effect = [96, 144]
    elif condition == "focus":
        backend.windows.inspect.return_value = replace(CHROME, foreground=False)
    elif condition == "layout":
        backend.monitors.side_effect = [DISPLAYS, DISPLAYS[:1]]
    elif condition == "occlusion":
        backend.gui.GetWindow.side_effect = [0, 50]
        backend.gui.GetWindowRect.return_value = (0, 0, 1, 1)
    elif condition == "short_frame":
        pixels.side_effect = None
        pixels.return_value = b"\x01"
    elif condition == "unavailable":
        backend.available.return_value = False
    session = ObservationSession(capture=screenshots.ScreenshotService(None, directory))
    with pytest.raises(ToolActionError):
        session.observe("window", approved=True)
    assert session.latest() is None
    assert not directory.exists()
    backend.user.SendInput.assert_not_called()


def test_native_negative_monitor_geometry_is_preserved(capture):
    backend, pixels, _, directory, _ = capture
    session = ObservationSession(capture=screenshots.ScreenshotService(None, directory))
    observation = session.observe("monitor", 2, approved=True)
    assert observation.bounds == (-5, -1, 0, 3)
    assert observation.window_identity is None
    pixels.assert_called_once_with(backend.gui, (-5, -1, 0, 3), tuple(r for r, _ in DISPLAYS))
    assert not directory.exists()


def test_native_unavailable_is_reported_cleanly(monkeypatch):
    def unavailable():
        raise ImportError("pywin32 is not installed")

    monkeypatch.setattr(screenshots, "NativeInput", unavailable)
    with pytest.raises(ToolActionError) as exc:
        ObservationSession().observe("primary", approved=True)
    assert exc.value.status == "unsupported"


def test_window_command_prompts_before_countdown_and_capture(observer):
    source, session, _ = observer
    source.capture_frame.return_value = synthetic_frame(window_identity=CHROME.identity, window_dpi=144)
    console = Mock()
    events = []
    console.input.side_effect = lambda _: events.append("confirm") or "y"
    wait = lambda seconds: events.append(f"wait:{seconds}")
    source.capture_frame.side_effect = lambda *a, **kw: (
        events.append("capture") or synthetic_frame(window_identity=CHROME.identity, window_dpi=144)
    )
    commands = VisionCommands(console, session=session, wait=wait)
    commands.handle("observe window")
    assert events == ["confirm", "wait:3", "capture"]
    printed = " ".join(call.args[0] for call in console.print.call_args_list)
    assert "physical pixels" in printed and "window DPI 144" in printed
    assert "pixels were discarded" in printed and "No text or controls retained" in printed
    assert str(CHROME.identity) not in printed
    commands.handle("clear")
    assert session.latest() is None


@pytest.mark.parametrize("answer", ["", "no", "yes", KeyboardInterrupt, EOFError])
def test_cli_decline_or_cancel_never_captures(observer, answer):
    source, session, _ = observer
    console, wait = Mock(), Mock()
    if isinstance(answer, str):
        console.input.return_value = answer
    else:
        console.input.side_effect = answer
    VisionCommands(console, session=session, wait=wait).handle("observe window")
    assert session.latest() is None
    source.capture_frame.assert_not_called()
    wait.assert_not_called()


def test_cli_cancelled_countdown_does_not_capture(observer):
    source, session, _ = observer
    console = Mock()
    console.input.return_value = "y"
    VisionCommands(console, session=session, wait=Mock(side_effect=KeyboardInterrupt)).handle("observe window")
    assert session.latest() is None
    source.capture_frame.assert_not_called()


def test_main_vision_commands_do_not_enter_provider_or_audit(monkeypatch, observer, tmp_path):
    source, session, _ = observer
    console = Mock()
    console.input.side_effect = [
        "/vision observe monitor 2", "y", "/vision status", "/clear", "/vision status", "/exit"
    ]
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "VisionCommands", lambda c: VisionCommands(c, session=session))

    assert main.main() == 0
    provider.generate.assert_not_called()
    provider.close.assert_called_once()
    source.capture_frame.assert_called_once()
    assert session.latest() is None
    assert any("No current screen observation" in call.args[0] for call in console.print.call_args_list)
    assert not (tmp_path / "logs" / "tool-executions.jsonl").exists()


@pytest.mark.parametrize("deadline", [99, 100, float("inf"), float("nan"), "115", True])
def test_recovery_deadline_invalid_or_expired_never_captures(observer, deadline):
    source, session, _ = observer
    with pytest.raises(ToolActionError):
        session.observe("window", approved=True, expected_window_identity=CHROME.identity,
                        expires_no_later_than=deadline)
    source.capture_frame.assert_not_called()
    assert session.latest() is None


def test_recovery_deadline_requires_specific_window(observer):
    source, session, _ = observer
    for target in ("window", "primary"):
        with pytest.raises(ToolActionError):
            session.observe(target, approved=True, expires_no_later_than=115)
    source.capture_frame.assert_not_called()


def test_recovery_deadline_discard_capture_that_finishes_late(observer):
    source, session, times = observer
    def late(*args, **kwargs):
        times[0] = 115
        return synthetic_frame(window_identity=CHROME.identity, window_dpi=96)
    source.capture_frame.side_effect = late
    with pytest.raises(ToolActionError, match="expired"):
        session.observe("window", approved=True, expected_window_identity=CHROME.identity,
                        expires_no_later_than=115)
    assert session.latest() is None


def test_recovery_never_extends_regular_ttl(observer):
    source, session, _ = observer
    source.capture_frame.return_value = synthetic_frame(window_identity=CHROME.identity, window_dpi=96)
    result = session.observe("window", approved=True, expected_window_identity=CHROME.identity,
                             expires_no_later_than=1000)
    assert result.expires_at == 100 + OBSERVATION_TTL
