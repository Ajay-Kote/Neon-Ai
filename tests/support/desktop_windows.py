"""Desktop windows fixtures and helpers."""

from dataclasses import replace
from pathlib import PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.desktop.windows import service as windows
from neon.desktop.applications import catalog as applications
from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import Application
from neon.desktop.windows.native import Window, WindowObservation, WindowSnapshot
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor


CHROME_PATH = r"C:\Private\Browser\chrome.exe"


CHROME = Window(20, 5, 11, 10.0, "Chrome_WidgetWin_1", CHROME_PATH, "normal", foreground=True)


SECOND = replace(CHROME, hwnd=30, state="minimized", foreground=False)


EDGE = Window(40, 6, 12, 20.0, "Chrome_WidgetWin_1", r"C:\Private\Edge\msedge.exe", "maximized")


APP = Application("Google Chrome", CHROME_PATH, "win32", "App Paths")


NOTEPAD = Window(50, 9, 21, 30.0, "Notepad", r"C:\Private\Notepad.exe", "maximized",
                 package="Microsoft.WindowsNotepad_8wekyb3d8bbwe!App")


@pytest.fixture
def service(monkeypatch):
    backend = Mock()
    backend.snapshot.return_value = WindowSnapshot((CHROME, EDGE))
    backend.active.return_value = CHROME
    backend.running_apps.return_value = ({PureWindowsPath(CHROME_PATH)}, set())
    backend.perform.return_value = WindowObservation("verified", "foreground")
    backend.show_desktop.return_value = WindowObservation("verified", "visible_application_windows_minimized")
    monkeypatch.setattr(windows, "WindowsBackend", Mock(return_value=backend))
    ready = SimpleNamespace(status="available")
    monkeypatch.setattr(windows, "detect_platform", lambda: SimpleNamespace(interactive_session=ready, interactive_desktop=ready))
    monkeypatch.setattr(windows_apps, "discover", lambda: ([APP], ()))
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="win32"))
    registry = create_tool_registry()
    audit = Mock()
    confirm = Mock(return_value=True)
    executor = ToolExecutor(registry, PermissionPolicy(confirm, confirm_low_risk=True), audit)
    return backend, executor, confirm, audit
