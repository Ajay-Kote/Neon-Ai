"""Fail-closed Win32 input delivery for a small set of local application surfaces."""

from contextlib import contextmanager
import ctypes
import re
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import PureWindowsPath

import psutil

from neon.desktop.platform import _desktop_apis, _session_apis, _session_state
from neon.desktop.windows.native import WindowsBackend
from neon.tools.execution import ToolActionError, ToolExecutionCancelled

POINTER = ctypes.c_size_t
MAX_EDITOR_READBACK_UNITS = 32_000
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
EM_GETSEL = 0x00B0
EM_REPLACESEL = 0x00C2


class Mouse(ctypes.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", POINTER)]


class Key(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", POINTER)]


class InputData(ctypes.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("kind", w.DWORD), ("data", InputData)]


class GUIThread(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("active", w.HWND), ("focus", w.HWND),
                ("capture", w.HWND), ("menu", w.HWND), ("move", w.HWND), ("caret", w.HWND),
                ("rect", w.RECT)]


@dataclass(frozen=True)
class Target:
    identity: tuple
    kind: str
    focus: int


def blocked():
    return ToolActionError("The foreground window or input control could not be verified as eligible.",
                           status="failed")


def keyboard(vk=0, scan=0, flags=0):
    return Input(kind=1, key=Key(vk, scan, flags))


def mouse(flags, data=0):
    return Input(kind=0, mouse=Mouse(0, 0, data & 0xFFFFFFFF, flags))


class NativeInput:
    def __init__(self):
        import win32api
        import win32clipboard
        import win32con
        import win32security
        from win32com.shell import shell, shellcon

        self.windows = WindowsBackend()
        self.gui = self.windows.gui
        self.api = win32api
        self.clip = win32clipboard
        self.con = win32con
        self.security = win32security
        try:
            program_files = shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0)
        except self.windows.error:
            raise WindowUnavailable("Windows could not establish the installed application directory.") from None
        self.package_store = PureWindowsPath(program_files) / "WindowsApps"
        self.probe_errors = (self.windows.error, psutil.Error)
        self.user = ctypes.WinDLL("user32.dll", winmode=0x800)
        for name, args, result in (
            ("SendInput", (w.UINT, ctypes.POINTER(Input), ctypes.c_int), w.UINT),
            ("SendMessageTimeoutW", (w.HWND, w.UINT, POINTER, ctypes.c_void_p, w.UINT, w.UINT,
                                     ctypes.POINTER(POINTER)), ctypes.c_ssize_t),
            ("IsWindowUnicode", (w.HWND,), w.BOOL),
            ("GetGUIThreadInfo", (w.DWORD, ctypes.POINTER(GUIThread)), w.BOOL),
            ("SetThreadDpiAwarenessContext", (ctypes.c_void_p,), ctypes.c_void_p),
            ("GetDoubleClickTime", (), w.UINT),
            ("GetUserObjectInformationW", (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                            ctypes.POINTER(w.DWORD)), w.BOOL),
        ):
            function = getattr(self.user, name)
            function.argtypes = args
            function.restype = result
        self.open_desktop, self.close_desktop = _desktop_apis()
        self.session = _session_apis()

    def available(self):
        if _session_state(*self.session).status != "available":
            return False
        desktop = self.open_desktop(0, False, 1)
        if not desktop:
            return False
        name = ctypes.create_unicode_buffer(128)
        try:
            return bool(self.user.GetUserObjectInformationW(
                desktop, 2, name, ctypes.sizeof(name), None,
            ) and name.value.casefold() == "default")
        finally:
            self.close_desktop(desktop)

    def emergency(self):
        if self.api.GetAsyncKeyState(0x1B) & 0x8000:
            raise ToolExecutionCancelled()

    def modifiers_clear(self):
        return not any(self.api.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C))

    def buttons_clear(self):
        return not any(self.api.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 5, 6))

    @contextmanager
    def physical_pixels(self):
        previous = self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        if not previous:
            raise ToolActionError("Windows could not establish physical-pixel coordinates.", status="failed")
        try:
            yield
        finally:
            self.user.SetThreadDpiAwarenessContext(previous)

    def monitors(self):
        return tuple((rect, bool(self.api.GetMonitorInfo(handle)["Flags"] & 1))
                     for handle, _, rect in self.api.EnumDisplayMonitors())

    def cursor(self):
        return self.gui.GetCursorPos()

    def move(self, point):
        self.api.SetCursorPos(point)
        if self.cursor() != point:
            raise ToolActionError("Windows did not verify the requested cursor position.", status="failed")

    def _standard_integrity(self, pid):
        process = self.api.OpenProcess(0x1000, False, pid)
        try:
            token = self.security.OpenProcessToken(process, self.con.TOKEN_QUERY)
            try:
                sid, _ = self.security.GetTokenInformation(token, self.security.TokenIntegrityLevel)
                return sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1) <= 0x2000
            finally:
                token.Close()
        finally:
            process.Close()

    def _thread_info(self, tid):
        info = GUIThread(size=ctypes.sizeof(GUIThread))
        if not self.user.GetGUIThreadInfo(tid, ctypes.byref(info)) or info.flags & 0x1E:
            raise blocked()
        return info

    def _packaged_calculator(self, hwnd):
        tid, pid = self.windows.process.GetWindowThreadProcessId(hwnd)
        path = PureWindowsPath(psutil.Process(pid).exe())
        package = (self.windows._process_package(pid) or "").casefold()
        if (path.parent.parent != self.package_store or path.name.casefold() != "calculatorapp.exe"
                or not package.startswith("microsoft.windowscalculator_8wekyb3d8bbwe!")
                or not self._standard_integrity(pid)):
            raise blocked()
        return tid

    def _calculator_focus(self, window, focus):
        # UWP Calculator can be hosted by a system ApplicationFrameHost window.
        # Check both the frame and the actual focused Calculator process.
        if not self.gui.IsChild(window.hwnd, focus) and window.hwnd != focus:
            raise blocked()
        if self.gui.GetClassName(focus) != "Windows.UI.Core.CoreWindow":
            raise blocked()
        tid = self._packaged_calculator(focus)
        if self._thread_info(tid).focus != focus:
            raise blocked()
        return focus

    def _notepad_package_path(self, path):
        try:
            directory, *relative = path.relative_to(self.package_store).parts
        except ValueError:
            return False
        return bool(re.fullmatch(r"microsoft\.windowsnotepad_[^\\]+_8wekyb3d8bbwe", directory.casefold())
                    and tuple(part.casefold() for part in relative) in {
                        ("notepad.exe",), ("notepad", "notepad.exe"),
                    })

    def foreground_handle(self):
        return self.gui.GetForegroundWindow()

    def foreground(self):
        window = self.windows.active()
        if window is None or window.state == "minimized" or self.gui.GetWindow(window.hwnd, 4):
            raise blocked()
        path = PureWindowsPath(window.executable)
        system = PureWindowsPath(self.api.GetWindowsDirectory())
        package = (window.package or "").casefold()
        trusted_package_path = path.parent.parent == self.package_store
        if path in (system / "notepad.exe", system / "System32" / "notepad.exe"):
            kind = "editor"
        elif (package.startswith("microsoft.windowsnotepad_8wekyb3d8bbwe!")
              and self._notepad_package_path(path)):
            kind = "editor"
        elif package.startswith("microsoft.windowscalculator_8wekyb3d8bbwe!") and (
            (trusted_package_path and path.name.casefold() == "calculatorapp.exe")
            or (path == system / "System32" / "ApplicationFrameHost.exe"
                and window.window_class == "ApplicationFrameWindow")
        ):
            kind = "calculator"
        elif path == system / "System32" / "calc.exe" and window.window_class == "CalcFrame":
            kind = "calculator"
        else:
            raise blocked()
        if not self._standard_integrity(window.pid):
            raise blocked()
        # Hosted editors can receive keyboard input through a different
        # queue than the one that created the top-level Notepad window.
        info = self._thread_info(0 if kind == "editor" else window.tid)
        if info.active != window.hwnd or not info.focus:
            raise blocked()
        focus = info.focus
        if kind == "calculator" and package:
            focus = self._calculator_focus(window, focus)
        else:
            if self.windows.process.GetWindowThreadProcessId(focus)[1] != window.pid:
                raise blocked()
            if kind == "editor":
                editor_classes = {"edit", "richeditd2dpt", "richedit50w"}
                style = self.gui.GetWindowLong(focus, -16)
                if (not self.gui.IsChild(window.hwnd, focus)
                        or self.windows.process.GetWindowThreadProcessId(focus)[1] != window.pid
                        or self.gui.GetClassName(focus).casefold() not in editor_classes
                        or style & 0x20 or not style & 0x04
                        or self.gui.SendMessageTimeout(focus, 0x00D2, 0, 0, 2, 100)[1]):  # EM_GETPASSWORDCHAR
                    raise blocked()
        if self.gui.GetForegroundWindow() != window.hwnd:
            raise blocked()
        return Target(window.identity, kind, focus)

    def verify_point_target(self, target, point):
        if target.kind != "editor" or self.gui.WindowFromPoint(point) != target.focus:
            raise blocked()

    def send(self, events):
        return self.user.SendInput(len(events), (Input * len(events))(*events), ctypes.sizeof(Input))

    def _editor_message(self, hwnd, message, parameter=0, buffer=None):
        result = POINTER()
        # SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT.
        if not self.user.SendMessageTimeoutW(hwnd, message, parameter, buffer, 0x23, 150, ctypes.byref(result)):
            return None
        return result.value

    def read_editor(self, target):
        hwnd = target.focus
        length = self._editor_message(hwnd, WM_GETTEXTLENGTH)
        if length is None or length > MAX_EDITOR_READBACK_UNITS:
            return None
        buffer = ctypes.create_string_buffer(2 * (length + 1))
        copied = self._editor_message(hwnd, WM_GETTEXT, length + 1, buffer)
        if copied != length or self._editor_message(hwnd, WM_GETTEXTLENGTH) != length:
            return None
        selection = self._editor_message(hwnd, EM_GETSEL)
        if selection is None or selection > 0xFFFFFFFF or selection == 0xFFFFFFFF:
            return None
        start, end = selection & 0xFFFF, selection >> 16
        try:
            text = buffer.raw[:2 * length].decode("utf-16-le")
        except UnicodeError:
            return None
        if self.gui.GetClassName(hwnd).casefold() != "edit":
            # Rich Edit positions use one internal character per line break.
            text = text.replace("\r\n", "\r")
        return text, start, end

    def replace_editor_selection(self, target, text):
        hwnd = target.focus
        if not self.user.IsWindowUnicode(hwnd) or self.gui.GetWindowLong(hwnd, -16) & 0x0800:
            raise ToolActionError("The verified editor is not a writable Unicode control.", status="failed")
        # Supply explicit UTF-16 units. In particular, buffer size must count
        # both units of a supplementary character, plus a null terminator.
        buffer = ctypes.create_string_buffer(text.encode("utf-16-le") + b"\0\0")
        return self._editor_message(hwnd, EM_REPLACESEL, 1, buffer) is not None

    def double_click_delay(self):
        return min(0.04, self.user.GetDoubleClickTime() / 4000)

    @contextmanager
    def clipboard(self):
        self.clip.OpenClipboard()
        try:
            yield
        finally:
            self.clip.CloseClipboard()

    def read_clipboard(self):
        with self.clipboard():
            if self.clip.IsClipboardFormatAvailable(self.con.CF_UNICODETEXT):
                return self.clip.GetClipboardData(self.con.CF_UNICODETEXT)
            return ""

    def write_clipboard(self, text):
        # OpenClipboard requires a real owner HWND for EmptyClipboard followed by SetClipboardData.
        owner = self.gui.CreateWindow("STATIC", "", 0, 0, 0, 0, 0, 0, 0, self.api.GetModuleHandle(None), None)
        try:
            self.clip.OpenClipboard(owner)
            try:
                self.clip.EmptyClipboard()
                if text is not None:
                    for name in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
                        self.clip.SetClipboardData(self.clip.RegisterClipboardFormat(name), bytes(4))
                    self.clip.SetClipboardText(text, self.con.CF_UNICODETEXT)
            finally:
                self.clip.CloseClipboard()
        finally:
            self.gui.DestroyWindow(owner)
