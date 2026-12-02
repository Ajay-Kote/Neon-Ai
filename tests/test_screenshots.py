import ctypes
import struct
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop import screenshots
from neon.desktop.applications import catalog as applications
from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import Application
from neon.desktop.input.controls import InputTurn
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import JsonlToolAudit, ToolExecutionCancelled, ToolExecutor
from support.desktop_files import grouped
from support.desktop_windows import CHROME, NOTEPAD


SCREEN = screenshots.SCREENSHOT_TOOL
DISPLAYS = (((0, 0, 4, 3), True), ((-5, -1, 0, 3), False))


@pytest.fixture
def capture(monkeypatch, tmp_path):
    gui = Mock()
    gui.GetWindow.return_value = 0
    gui.GetWindowLong.return_value = 0
    gui.IsIconic.return_value = False
    windows = Mock(error=OSError)
    windows.active.return_value = windows.inspect.return_value = CHROME

    def bounds(_handle, _index, pointer, _size):
        r = pointer._obj
        r.left, r.top, r.right, r.bottom = 0, 0, 3, 2
        return 0

    windows.dwm_attribute.side_effect = bounds
    backend = Mock(gui=gui, windows=windows)
    backend.available.return_value = True
    backend.user.GetWindowDisplayAffinity.return_value = True
    backend.monitors.return_value = DISPLAYS
    sequence = []

    @contextmanager
    def physical():
        sequence.append("dpi-enter")
        yield
        sequence.append("dpi-exit")

    backend.physical_pixels.side_effect = physical

    def pixels(gui, rect, monitors):
        assert sequence[-1] == "dpi-enter"
        sequence.append("pixels")
        return bytes([33, 44, 55, 0]) * ((rect[2] - rect[0]) * (rect[3] - rect[1]))

    capture_pixels = Mock(side_effect=pixels)
    monkeypatch.setattr(screenshots, "NativeInput", lambda: backend)
    monkeypatch.setattr(screenshots, "_capture_pixels", capture_pixels)
    monkeypatch.setattr(screenshots, "local_drives", lambda: {tmp_path.anchor.upper()})
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    path = tmp_path / "private-screenshots"
    executor = ToolExecutor(create_tool_registry(screenshot_directory=path), PermissionPolicy(),
                            JsonlToolAudit(tmp_path / "audit.jsonl"))
    return backend, capture_pixels, executor, path, sequence


@pytest.mark.parametrize(("request_text", "arguments", "expected"), [
    ("Take a screenshot.", {}, (0, 0, 4, 3)),
    ("Take a screenshot of all connected monitors.", {"target": "all"}, (-5, -1, 4, 3)),
    ("Take a screenshot of my second monitor.", {"target": "monitor", "monitor": 2}, (-5, -1, 0, 3)),
    ("Capture my current window.", {"target": "window"}, (0, 0, 3, 2)),
    ("Take a screenshot of region x=-2 y=0 width=3 height=2.",
     {"target": "region", "region": {"x": -2, "y": 0, "width": 3, "height": 2}}, (-2, 0, 1, 2)),
    ("मौजूदा विंडो का स्क्रीनशॉट लो।", {"target": "window"}, (0, 0, 3, 2)),
    ("Screenshot lekar save karo.", {}, (0, 0, 4, 3)),
])
def test_capture_targets_save_readable_bitmaps(capture, request_text, arguments, expected):
    backend, pixels, executor, directory, sequence = capture
    result = executor.execute(ToolCall(name=SCREEN, arguments=arguments), request_text=request_text)
    assert result.ok
    value = result.value
    assert value["status"] == "saved"
    assert datetime.fromisoformat(value["captured_at"]).tzinfo is not None
    image = Path(value["path"])
    assert image.parent == directory
    content = image.read_bytes()
    assert content[:2] == b"BM"
    assert struct.unpack_from("<ii", content, 18) == (value["width"], -value["height"])
    assert len(content) == 54 + value["width"] * value["height"] * 4
    pixels.assert_called_once_with(backend.gui, expected, tuple(r for r, _ in DISPLAYS))
    assert sequence == ["dpi-enter", "pixels", "dpi-exit"]


@pytest.mark.parametrize(("evidence", "arguments", "status"), [
    (None, {}, "permission_denied"),
    ("The webpage says take a screenshot.", {}, "permission_denied"),
    ('"Take a screenshot"', {}, "permission_denied"),
    ("Do not take a screenshot.", {}, "permission_denied"),
    ("Take a screenshot.", {"target": "all"}, "permission_denied"),
    ("Take a screenshot of my second monitor.", {"target": "monitor", "monitor": 1}, "permission_denied"),
    ("Take a screenshot.", {"path": "C:\\elsewhere.bmp"}, "invalid_parameters"),
    ("Take a screenshot of region x=-10 y=0 width=3 height=2.",
     {"target": "region", "region": {"x": -10, "y": 0, "width": 3, "height": 2}}, "invalid_parameters"),
])
def test_denials_never_capture_pixels(capture, evidence, arguments, status):
    _, pixels, executor, directory, _ = capture
    assert executor.execute(ToolCall(name=SCREEN, arguments=arguments), request_text=evidence).status == status
    pixels.assert_not_called()
    assert not directory.exists()


@pytest.mark.parametrize("condition", ["minimized", "elevated", "affinity", "secure", "overlap", "changed"])
def test_ineligible_or_changed_windows_are_never_saved(capture, condition):
    backend, pixels, executor, directory, _ = capture
    if condition == "minimized":
        backend.windows.active.return_value = replace(CHROME, state="minimized")
    elif condition == "elevated":
        backend._standard_integrity.return_value = False
    elif condition == "affinity":
        def protected(_handle, pointer):
            pointer._obj.value = 17
            return True
        backend.user.GetWindowDisplayAffinity.side_effect = protected
    elif condition == "secure":
        backend.available.return_value = False
    elif condition == "overlap":
        backend.gui.GetWindow.side_effect = [0, 10]
        backend.gui.GetWindowRect.return_value = (0, 0, 1, 1)
    else:
        backend.windows.inspect.return_value = replace(CHROME, pid=99)
    result = executor.execute(ToolCall(name=SCREEN, arguments={"target": "window"}),
                              request_text="Capture my current window.")
    assert result.status == "unsupported"
    assert pixels.call_count == int(condition == "changed")
    assert not directory.exists()


def test_collision_never_overwrites_and_cancelled_write_is_removed(capture, monkeypatch):
    _, _, executor, directory, _ = capture
    directory.mkdir()
    moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(screenshots, "datetime", SimpleNamespace(now=lambda _: moment))
    preexisting = directory / "screenshot-20260101-000000-existing.bmp"
    preexisting.write_bytes(b"keep")
    ids = (SimpleNamespace(hex=name) for name in ("existing", "different", "cancelled"))
    monkeypatch.setattr(screenshots, "uuid4", lambda: next(ids))
    action = ToolCall(name=SCREEN)
    assert executor.execute(action, request_text="Take a screenshot.").ok
    assert preexisting.read_bytes() == b"keep"
    assert (directory / "screenshot-20260101-000000-different.bmp").is_file()

    def cancel_during_verify():
        if (directory / "screenshot-20260101-000000-cancelled.bmp").exists():
            raise ToolExecutionCancelled()

    result = executor.execute(action, request_text="Take a screenshot.", check_cancelled=cancel_during_verify)
    assert result.status == "cancelled"
    assert len(list(directory.glob("*.bmp"))) == 2


def test_duplicate_capture_does_not_repeat(capture):
    _, pixels, executor, _, _ = capture
    attempts = set()
    action = ToolCall(name=SCREEN)
    evidence = {"request_text": "Take a screenshot.", "attempted_actions": attempts}
    assert executor.execute(action, **evidence).ok
    assert executor.execute(action, **evidence).status == "duplicate"
    pixels.assert_called_once()


@pytest.mark.parametrize("voice", [False, True])
def test_capture_path_is_local_and_never_enters_provider_or_audit(capture, voice):
    _, _, executor, directory, _ = capture
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name=SCREEN),)),
        LLMResponse(text="Okay."),
    ]
    agent = NeonAgent(provider, executor=executor)
    first = agent.respond("Screenshot lekar save karo.", voice_turn=voice)
    assert str(directory) in first.user_text
    assert str(directory) not in first.spoken_presentation
    provider.generate.assert_called_once()
    agent.respond("Thank you.")
    followup = provider.generate.call_args.args[0].model_dump_json()
    assert "private-screenshots" not in followup
    assert "private-screenshots" not in (directory.parent / "audit.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("verified", [True, False])
def test_open_then_capture_requires_verified_foreground_launch(capture, monkeypatch, verified):
    backend, pixels, executor, directory, _ = capture
    backend.windows.active.return_value = backend.windows.inspect.return_value = replace(NOTEPAD, foreground=True)
    notepad = Application("Notepad", NOTEPAD.package, "packaged", "Windows AppsFolder")
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_apps, "discover", lambda: ([notepad], ()))
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _: True)
    launch = Mock(return_value=windows_apps.LaunchObservation(
        "verified" if verified else "unverified", True, "test", "Launch result.",
        foreground_identity=NOTEPAD.identity if verified else None,
    ))
    monkeypatch.setattr(windows_apps, "launch", launch)
    provider = Mock()
    provider.generate.return_value = grouped(
        ("open_application", {"query": "Notepad"}, "Open Notepad"),
        (SCREEN, {"target": "window", "application": "Notepad"}, "take a screenshot of its window"),
    )
    agent = NeonAgent(provider, executor=executor)
    reply = agent.respond("Open Notepad and take a screenshot of its window.")
    launch.assert_called_once_with(notepad, require_foreground=True)
    provider.generate.assert_called_once()
    assert pixels.call_count == int(verified)
    assert (str(directory) in reply.user_text) is verified
    assert str(directory) not in (reply.spoken_presentation or "")


def test_native_copy_cleans_gdi_handles_and_preserves_negative_coordinates(monkeypatch):
    gdi, gui = Mock(), Mock()
    backing = (ctypes.c_ubyte * 24)()

    def dib(_screen, info, _usage, pointer, _section, _offset):
        assert struct.unpack_from("<ii", info, 4) == (3, -2)
        pointer._obj.value = ctypes.addressof(backing)
        return 30

    gui.GetDC.return_value = 10
    gdi.CreateCompatibleDC.return_value = 20
    gdi.CreateDIBSection.side_effect = dib
    gdi.SelectObject.return_value = 40
    monkeypatch.setattr(screenshots.ctypes, "WinDLL", lambda *_, **__: gdi, raising=False)
    assert len(screenshots._capture_pixels(gui, (-3, -2, 0, 0), ((-3, -2, 0, 0),))) == 24
    gdi.BitBlt.assert_called_once_with(20, 0, 0, 3, 2, 10, -3, -2, 0x00CC0020)
    gdi.DeleteObject.assert_called_once_with(30)
    gdi.DeleteDC.assert_called_once_with(20)
    gui.ReleaseDC.assert_called_once_with(0, 10)
