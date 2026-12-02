"""Bounded Win32 window discovery and verified operations."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass
from itertools import islice
from pathlib import PureWindowsPath
from time import monotonic, sleep
from typing import Literal

import psutil

from neon.utils.timing import mark

WindowState = Literal["normal", "minimized", "maximized"]
WindowAction = Literal["focus", "minimize", "maximize", "restore", "close"]
MAX_HANDLES = 384
VERIFY_SECONDS = 0.6
_EXCLUDED_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "ApplicationManager_DesktopShellWindow"}


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    tid: int
    created_at: float
    window_class: str
    executable: str
    state: WindowState
    package: str | None = None
    foreground: bool = False

    @property
    def identity(self) -> tuple[int, int, int, float, str]:
        return self.hwnd, self.pid, self.tid, self.created_at, self.window_class


@dataclass(frozen=True)
class WindowSnapshot:
    windows: tuple[Window, ...]
    complete: bool = True


@dataclass(frozen=True)
class WindowObservation:
    status: Literal["verified", "unverified", "failed"]
    evidence: str


class WindowUnavailable(RuntimeError):
    """Windows could not provide usable window APIs."""


class WindowsBackend:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise WindowUnavailable("Window management requires Windows.")
        try:
            import pywintypes
            import win32gui
            import win32process

            self.gui = win32gui
            self.process = win32process
            self.error = pywintypes.error
            user32 = ctypes.WinDLL("user32.dll", winmode=0x800)
            self.show_async = user32.ShowWindowAsync
            self.show_async.argtypes = (wintypes.HWND, ctypes.c_int)
            self.show_async.restype = wintypes.BOOL
            self.zoomed = user32.IsZoomed
            self.zoomed.argtypes = (wintypes.HWND,)
            self.zoomed.restype = wintypes.BOOL
            dwm = ctypes.WinDLL("dwmapi.dll", winmode=0x800)
            self.dwm_attribute = dwm.DwmGetWindowAttribute
            self.dwm_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
            self.dwm_attribute.restype = ctypes.c_long
            kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
            self.open_process = kernel.OpenProcess
            self.open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            self.open_process.restype = wintypes.HANDLE
            self.close_handle = kernel.CloseHandle
            self.close_handle.argtypes = (wintypes.HANDLE,)
            self.close_handle.restype = wintypes.BOOL
            self.application_id = kernel.GetApplicationUserModelId
            self.application_id.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR)
            self.application_id.restype = ctypes.c_long
        except (AttributeError, ImportError, OSError):
            raise WindowUnavailable("Required Windows window APIs are unavailable.") from None

    def _eligible(self, hwnd: int) -> bool:
        if not self.gui.IsWindowVisible(hwnd) or self.gui.GetClassName(hwnd) in _EXCLUDED_CLASSES:
            return False
        style = self.gui.GetWindowLong(hwnd, -20)  # GWL_EXSTYLE
        if style & (0x80 | 0x08000000) or (not style & 0x40000 and self.gui.GetWindow(hwnd, 4)):
            # WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_APPWINDOW, GW_OWNER
            return False
        if not style & 0x40000 and not self.gui.GetWindowTextLength(hwnd):
            window_style = self.gui.GetWindowLong(hwnd, -16)  # GWL_STYLE
            # Some user-facing windows are untitled during startup. Require a caption or a resize frame.
            if (window_style & 0x00C00000) != 0x00C00000 and not window_style & 0x00040000:
                return False
        cloaked = wintypes.DWORD()
        if self.dwm_attribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) != 0:  # DWMWA_CLOAKED
            raise WindowUnavailable("Windows could not determine whether a window is cloaked.")
        return not cloaked.value

    @staticmethod
    def _package_identity(hwnd: int) -> str | None:
        try:
            import pythoncom
            from win32com.propsys import propsys, pscon
        except ImportError:
            return None
        pythoncom.CoInitialize()
        try:
            store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            value = store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
            return value if isinstance(value, str) and "!" in value else None
        except (AttributeError, pythoncom.com_error):
            return None
        finally:
            pythoncom.CoUninitialize()

    def _process_package(self, pid: int) -> str | None:
        handle = self.open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(256)
            length = wintypes.UINT(len(buffer))
            if self.application_id(handle, ctypes.byref(length), buffer) == 0 and "!" in buffer.value:
                return buffer.value
        finally:
            self.close_handle(handle)
        return None

    def _window_package(self, hwnd: int, pid: int, executable: str, window_class: str) -> str | None:
        if window_class == "ApplicationFrameWindow":
            package = self._package_identity(hwnd)
            if package is not None:
                return package
            children = set()
            def collect(child, _):
                if len(children) < 12:
                    children.add(self.process.GetWindowThreadProcessId(child)[1])
                return True
            self.gui.EnumChildWindows(hwnd, collect, None)
            identities = {value for child in children - {pid, 0} if (value := self._process_package(child))}
            return next(iter(identities)) if len(identities) == 1 else None
        if "windowsapps" in {part.casefold() for part in PureWindowsPath(executable).parts}:
            return self._process_package(pid) or self._package_identity(hwnd)
        return None

    def inspect(self, hwnd: int, processes: dict[int, tuple[float, str]] | None = None) -> Window | None:
        if not hwnd:
            return None
        try:
            if not self._eligible(hwnd):
                return None
            tid, pid = self.process.GetWindowThreadProcessId(hwnd)
            cached = processes.get(pid) if processes is not None else None
            if cached is None:
                process = psutil.Process(pid)
                cached = process.create_time(), process.exe()
                if processes is not None:
                    processes[pid] = cached
            created_at, executable = cached
            if not executable or not tid or not pid:
                return None
            state = "minimized" if self.gui.IsIconic(hwnd) else "maximized" if self.zoomed(hwnd) else "normal"
            window_class = self.gui.GetClassName(hwnd)
            return Window(hwnd, pid, tid, created_at, window_class, executable, state,
                          self._window_package(hwnd, pid, executable, window_class),
                          self.gui.GetForegroundWindow() == hwnd)
        except (self.error, psutil.Error, OSError, WindowUnavailable):
            return None

    def snapshot(self) -> WindowSnapshot:
        handles = []
        count = 0

        def collect(hwnd, _):
            nonlocal count
            count += 1
            if len(handles) < MAX_HANDLES:
                handles.append(hwnd)
            return True

        try:
            self.gui.EnumWindows(collect, None)
        except self.error:
            raise WindowUnavailable("Windows could not enumerate top-level windows.") from None
        windows = []
        complete = count <= MAX_HANDLES
        processes: dict[int, tuple[float, str]] = {}
        for hwnd in handles:
            try:
                if not self._eligible(hwnd):
                    continue
            except (self.error, WindowUnavailable):
                complete = False
                continue
            window = self.inspect(hwnd, processes)
            if window is not None:
                windows.append(window)
            else:
                complete = False
        return WindowSnapshot(tuple(windows), complete)

    def active(self) -> Window | None:
        try:
            return self.inspect(self.gui.GetForegroundWindow())
        except self.error:
            return None

    def running_apps(self) -> tuple[set[PureWindowsPath], set[str]]:
        images: set[PureWindowsPath] = set()
        packages: set[str] = set()
        for process in islice(psutil.process_iter(["exe"]), MAX_HANDLES):
            if executable := process.info.get("exe"):
                path = PureWindowsPath(executable)
                images.add(path)
                if "windowsapps" in {part.casefold() for part in path.parts}:
                    if package := self._process_package(process.pid):
                        packages.add(package.casefold())
        return images, packages

    def _same_window(self, window: Window) -> Window | None:
        current = self.inspect(window.hwnd)
        return current if current is not None and current.identity == window.identity else None

    def _wait_for(self, observed) -> bool:
        from neon.tools.execution import check_tool_cancellation

        deadline = monotonic() + VERIFY_SECONDS
        while True:
            check_tool_cancellation()
            if observed():
                return True
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            sleep(min(0.035, remaining))

    def perform(self, window: Window, action: WindowAction) -> WindowObservation:
        from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation

        current = self._same_window(window)
        if current is None:
            return WindowObservation("failed", "stale_or_inaccessible")
        wanted = {"minimize": "minimized", "maximize": "maximized", "restore": "normal"}.get(action)
        dispatched = False
        try:
            check_tool_cancellation()
            if action == "focus":
                if current.state == "minimized":
                    if not self.show_async(window.hwnd, 9):  # SW_RESTORE
                        return WindowObservation("failed", "restore_rejected")
                    dispatched = True
                    if not self._wait_for(lambda: (target := self._same_window(window)) is not None and target.state != "minimized"):
                        return WindowObservation("unverified", "restore_unverified")
                current = self._same_window(window)
                if current is None:
                    return WindowObservation("failed", "stale_or_inaccessible")
                if not current.foreground:
                    check_tool_cancellation()
                    mark("Windows window dispatch requested")
                    self.gui.SetForegroundWindow(window.hwnd)
                    dispatched = True
                observed = lambda: (target := self._same_window(window)) is not None and target.foreground
            elif action == "close":
                mark("Windows window dispatch requested")
                self.gui.PostMessage(window.hwnd, 0x0010, 0, 0)  # WM_CLOSE
                dispatched = True
                observed = lambda: not self.gui.IsWindow(window.hwnd)
            else:
                if current.state != wanted:
                    mark("Windows window dispatch requested")
                    if not self.show_async(window.hwnd, {"minimize": 7, "maximize": 3, "restore": 1}[action]):
                        return WindowObservation("failed", "state_request_rejected")
                    dispatched = True
                observed = lambda: (target := self._same_window(window)) is not None and target.state == wanted
            if self._wait_for(observed):
                return WindowObservation("verified", "foreground" if action == "focus" else wanted or "window_gone")
        except ToolExecutionCancelled:
            if not dispatched:
                raise
            return WindowObservation("unverified", "verification_cancelled_after_dispatch")
        except self.error:
            if action == "focus":
                return WindowObservation("unverified", "foreground_not_observed")
            return WindowObservation("failed", "windows_rejected_request")
        return WindowObservation("unverified", "foreground_not_observed" if action == "focus" else "requested_state_not_observed")

    def show_desktop(self) -> WindowObservation:
        from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation

        before = self.snapshot()
        dispatched = False

        def visible_windows_minimized() -> bool:
            after = self.snapshot()
            return after.complete and all(window.state == "minimized" for window in after.windows)

        try:
            for window in before.windows:
                check_tool_cancellation()
                current = self._same_window(window)
                if current is not None and current.state != "minimized":
                    mark("Windows window dispatch requested")
                    dispatched = self.show_async(window.hwnd, 7) or dispatched  # SW_SHOWMINNOACTIVE
            if before.complete and self._wait_for(visible_windows_minimized):
                return WindowObservation("verified", "visible_application_windows_minimized")
        except ToolExecutionCancelled:
            if not dispatched:
                raise
            return WindowObservation("unverified", "verification_cancelled_after_dispatch")
        return WindowObservation("unverified", "desktop_state_not_observed")
