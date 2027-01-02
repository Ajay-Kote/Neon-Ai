"""Capture and verify a single local screenshot on the interactive Windows desktop."""

import ctypes
import os
import re
import struct
from dataclasses import dataclass, field
from ctypes import wintypes as w
from datetime import datetime, timezone
from itertools import pairwise
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from neon.desktop.applications.identity import normalize_name
from neon.desktop.input.controls import active_input
from neon.desktop.filesystem.native import local_drives
from neon.desktop.input.native import NativeInput
from neon.desktop.windows.native import MAX_HANDLES, WindowUnavailable
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported, check_tool_cancellation
from neon.tools.readings import reading_language

SCREENSHOT_TOOL = "capture_screenshot"
MAX_PIXELS = 40_000_000
_PROTECTED = {"credentialuibroker.exe", "logonui.exe", "consent.exe", "lockapp.exe", "winlogon.exe"}


class Region(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: int = Field(ge=-32768, le=32767)
    y: int = Field(ge=-32768, le=32767)
    width: int = Field(gt=0, le=32768)
    height: int = Field(gt=0, le=32768)


class ScreenshotArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["primary", "all", "monitor", "window", "region"] = "primary"
    monitor: int | None = Field(default=None, ge=1, le=32, description="One-based monitor number, primary first.")
    application: str | None = Field(default=None, min_length=1, max_length=80,
                                    description="Exact named app for a window capture. Omit for the active window.")
    region: Region | None = None

    @model_validator(mode="after")
    def check_target(self):
        if ((self.target == "monitor") != (self.monitor is not None)
                or (self.target == "region") != (self.region is not None)
                or (self.application is not None and self.target != "window")):
            raise ValueError("Supply the selector for the requested screenshot target.")
        return self


_CAPTURE = r"(?:take|capture|save) (?:a |the )?(?:screenshot|screen shot)"
_LOCAL_CAPTURE = r"(?:screenshot|स्क्रीनशॉट) (?:lo|le lo|lekar save karo|save karo|लो|ले लो|लेकर सेव करो)"
_COMPOUND = re.compile(
    rf"(?:open|launch) (?P<app>[\w .-]{{1,80}}?) (?:and|then|and then) "
    rf"{_CAPTURE} of (?:its|that|the) window|"
    rf"(?P<local>[\w .-]{{1,80}}?) (?:kholo|खोलो) (?:aur|और) "
    rf"(?:uski window ka|उसकी विंडो का) {_LOCAL_CAPTURE}"
)
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "pehla": 1, "pehle": 1,
    "dusra": 2, "dusre": 2, "doosra": 2, "doosre": 2, "teesra": 3, "teesre": 3,
    "पहला": 1, "पहले": 1, "दूसरा": 2, "दूसरे": 2, "तीसरा": 3, "तीसरे": 3,
}


def _request_text(text):
    return " ".join(text.casefold().split()).rstrip(".!?।")


def screenshot_launch_target(text):
    match = _COMPOUND.fullmatch(_request_text(text))
    return (match["app"] or match["local"]) if match else None


def requested_screenshot(text):
    text = _request_text(text)
    if re.fullmatch(rf"{_CAPTURE}(?: and save it)?|{_LOCAL_CAPTURE}", text):
        return ScreenshotArguments()
    if re.fullmatch(r"(?:capture|screenshot) (?:my |the )?(?:current|active) window", text):
        return ScreenshotArguments(target="window")
    if app := screenshot_launch_target(text):
        return ScreenshotArguments(target="window", application=app)
    if match := re.fullmatch(rf"{_CAPTURE} (?:of )?(?P<target>.+)|(?P<local>.+?) (?:ka|ke|का|के) {_LOCAL_CAPTURE}", text):
        target = re.sub(r"^(?:my|the) ", "", match["target"] or match["local"])
        if target in {"primary screen", "primary monitor", "main screen", "screen", "entire screen",
                      "primary display", "मुख्य स्क्रीन"}:
            return ScreenshotArguments()
        if target in {"all monitors", "all connected monitors", "all screens", "sab monitors", "सभी मॉनिटर"}:
            return ScreenshotArguments(target="all")
        if target in {"current window", "active window", "abhi ki window", "मौजूदा विंडो", "सक्रिय विंडो"}:
            return ScreenshotArguments(target="window")
        monitor = re.fullmatch(r"(?:(\w+) (?:monitor|मॉनिटर)|(?:monitor|मॉनिटर) (\d{1,2}))", target)
        if monitor:
            value = monitor[1] or monitor[2]
            number = int(value) if value.isdecimal() else _ORDINALS.get(value, 0)
            if 1 <= number <= 32:
                return ScreenshotArguments(target="monitor", monitor=number)
            return None
        region = re.fullmatch(r"(?:region )?x=(-?\d{1,5}) y=(-?\d{1,5}) width=(\d{1,5}) height=(\d{1,5})", target)
        if region:
            x, y, width, height = map(int, region.groups())
            if -32768 <= x <= 32767 and -32768 <= y <= 32767 and 0 < width <= 32768 and 0 < height <= 32768:
                return ScreenshotArguments(target="region", region=Region(x=x, y=y, width=width, height=height))
            return None
        target = target.removesuffix(" window")
        if re.fullmatch(r"[\w .-]{1,80}", target):
            return ScreenshotArguments(target="window", application=target)
    return None


def screenshot_matches(arguments, text):
    expected = requested_screenshot(text)
    proposed = arguments
    if proposed.application:
        proposed = proposed.model_copy(update={"application": normalize_name(proposed.application)})
    if expected and expected.application:
        expected = expected.model_copy(update={"application": normalize_name(expected.application)})
    return expected == proposed


def screenshot_permission(arguments, text, semantic_intent):
    turn = active_input.get()
    if screenshot_matches(arguments, text) and (
        not screenshot_launch_target(text) or (semantic_intent and turn is not None and turn.launched is not None)
    ):
        return PermissionLevel.LOW_RISK, None
    return PermissionLevel.BLOCKED, None


def _intersection(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    return (left, top, right, bottom) if left < right and top < bottom else None


def _covered(rect, monitors):
    clips = [clip for monitor in monitors if (clip := _intersection(rect, monitor))]
    edges = sorted({rect[0], rect[2], *(x for clip in clips for x in (clip[0], clip[2]))})
    for left, right in pairwise(edges):
        end = rect[1]
        for top, bottom in sorted((a[1], a[3]) for a in clips if a[0] <= left and right <= a[2]):
            if top > end:
                break
            end = max(end, bottom)
        if end < rect[3]:
            return False
    return True


def _bitmap_info(width, height):
    return struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)


def _capture_pixels(gui, rect, monitors):
    """Read a top-down 32-bit DIB in physical coordinates."""
    gdi = ctypes.WinDLL("gdi32.dll", winmode=0x800)
    for name, args, result in (
        ("CreateCompatibleDC", (w.HDC,), w.HDC),
        ("DeleteDC", (w.HDC,), w.BOOL),
        ("CreateDIBSection", (w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD), w.HANDLE),
        ("SelectObject", (w.HDC, w.HANDLE), w.HANDLE),
        ("DeleteObject", (w.HANDLE,), w.BOOL),
        ("BitBlt", (w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD), w.BOOL),
        ("GdiFlush", (), w.BOOL),
    ):
        function = getattr(gdi, name)
        function.argtypes, function.restype = args, result
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    size = width * height * 4
    screen = gui.GetDC(0)
    if not screen:
        raise ToolUnsupported("The desktop capture surface is unavailable.")
    compatible = bitmap = previous = None
    try:
        compatible = gdi.CreateCompatibleDC(screen)
        pixels = ctypes.c_void_p()
        if compatible:
            bitmap = gdi.CreateDIBSection(screen, _bitmap_info(width, height), 0, ctypes.byref(pixels), None, 0)
        if bitmap:
            previous = gdi.SelectObject(compatible, bitmap)
        if not previous or not pixels:
            raise ToolUnsupported("Windows could not allocate a screenshot surface.")
        ctypes.memset(pixels, 0, size)
        for monitor in monitors:
            check_tool_cancellation()
            if clip := _intersection(rect, monitor):
                x, y, x2, y2 = clip
                if not gdi.BitBlt(compatible, x - left, y - top, x2 - x, y2 - y, screen, x, y, 0x00CC0020):
                    raise ToolUnsupported("Windows could not read part of the desktop.")
        if not gdi.GdiFlush():
            raise ToolUnsupported("Windows could not finish capturing the desktop.")
        return ctypes.string_at(pixels, size)
    finally:
        if previous:
            gdi.SelectObject(compatible, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if compatible:
            gdi.DeleteDC(compatible)
        gui.ReleaseDC(0, screen)


@dataclass(frozen=True)
class CapturedFrame:
    """Local capture data. Never serialize or put pixels into a tool result."""

    bounds: tuple[int, int, int, int]
    displays: tuple[tuple[tuple[int, int, int, int], bool], ...]
    captured_at: datetime
    window_identity: tuple[int, int, int, float, str] | None
    window_dpi: int | None
    pixels: bytes = field(repr=False)
    coordinate_space: str = "physical_pixels"
    dpi_context: str = "per_monitor_v2"

    @property
    def width(self) -> int:
        return self.bounds[2] - self.bounds[0]

    @property
    def height(self) -> int:
        return self.bounds[3] - self.bounds[1]


def _window_dpi(backend, window):
    read = backend.user.GetDpiForWindow
    read.argtypes, read.restype = (w.HWND,), w.UINT
    dpi = read(window.hwnd)
    if not isinstance(dpi, int) or dpi <= 0:
        raise ToolUnsupported("Windows could not verify the window's effective DPI.")
    return dpi


class ScreenshotService:
    def __init__(self, windows, directory):
        self.windows = windows
        self.directory = directory

    def _window_bounds(self, backend, window):
        if (window is None or window.state == "minimized" or not window.foreground
                or PureWindowsPath(window.executable).name.casefold() in _PROTECTED
                or backend.gui.GetWindow(window.hwnd, 4) or not backend._standard_integrity(window.pid)):
            raise ToolUnsupported("The window must be visible, in the foreground, and eligible for capture.")
        affinity = w.DWORD()
        read_affinity = backend.user.GetWindowDisplayAffinity
        read_affinity.argtypes, read_affinity.restype = (w.HWND, ctypes.POINTER(w.DWORD)), w.BOOL
        if (read_affinity(window.hwnd, ctypes.byref(affinity)) and affinity.value
                or backend.gui.GetWindowLong(window.hwnd, -20) & 0x80000):
            raise ToolUnsupported("Windows protects this window from capture.")
        bounds = w.RECT()
        if backend.windows.dwm_attribute(window.hwnd, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)) != 0:
            raise ToolUnsupported("Windows could not verify the window bounds.")
        rect = bounds.left, bounds.top, bounds.right, bounds.bottom
        # A desktop crop is safe for a window only if no higher visible window overlaps it.
        above = window.hwnd
        for _ in range(MAX_HANDLES):
            above = backend.gui.GetWindow(above, 3)  # GW_HWNDPREV
            if not above:
                return rect
            if (backend.gui.IsWindowVisible(above) and not backend.gui.IsIconic(above)
                    and _intersection(rect, backend.gui.GetWindowRect(above))):
                raise ToolUnsupported("The window is covered. Uncover it and try again.")
        raise ToolUnsupported("Windows could not verify that the window is unobstructed.")

    def capture(self, target="primary", monitor=None, application=None, region=None):
        frame = self.capture_frame(target, monitor, application, region)
        path = self._save(frame.captured_at, frame.width, frame.height, frame.pixels)
        return {"status": "saved", "width": frame.width, "height": frame.height,
                "captured_at": frame.captured_at.isoformat(), "path": str(path)}

    def capture_frame(self, target="primary", monitor=None, application=None, region=None, *,
                      max_pixels=MAX_PIXELS, measure_window_dpi=False,
                      expected_window_identity=None) -> CapturedFrame:
        """Capture once using existing native safety checks, without saving or uploading."""
        if expected_window_identity is not None and target != "window":
            raise ToolActionError("An expected window requires a window capture.", status="invalid_parameters")
        if target not in {"primary", "all", "monitor", "region", "window"}:
            raise ToolActionError("Unknown capture target.", status="invalid_parameters")
        if (target == "monitor" and (type(monitor) is not int or not 1 <= monitor <= 32)
                or target == "region" and region is None):
            raise ToolActionError("Missing or invalid capture selector.", status="invalid_parameters")
        if type(max_pixels) is not int or not 1 <= max_pixels <= MAX_PIXELS:
            raise ToolActionError("Invalid capture size limit.", status="invalid_parameters")
        try:
            backend = NativeInput()
        except (WindowUnavailable, OSError, AttributeError, ImportError):
            raise ToolUnsupported("Windows screenshot APIs are unavailable.") from None
        try:
            with backend.physical_pixels():
                if not backend.available():
                    raise ToolUnsupported("The interactive desktop is unavailable.")
                displays = backend.monitors()
                ordered = sorted(displays, key=lambda item: (not item[1], item[0]))
                if not ordered:
                    raise ToolUnsupported("No connected monitor could be verified.")
                monitors = tuple(rect for rect, _ in ordered)
                window = None
                window_dpi = None
                if target == "primary":
                    if not ordered[0][1]:
                        raise ToolUnsupported("The primary monitor could not be verified.")
                    rect = monitors[0]
                elif target == "all":
                    rect = (min(r[0] for r in monitors), min(r[1] for r in monitors),
                            max(r[2] for r in monitors), max(r[3] for r in monitors))
                elif target == "monitor":
                    if monitor > len(monitors):
                        raise ToolActionError("Which connected monitor should I capture?", status="invalid_parameters")
                    rect = monitors[monitor - 1]
                elif target == "region":
                    rect = region.x, region.y, region.x + region.width, region.y + region.height
                else:
                    turn = active_input.get()
                    if turn is not None and turn.launched is not None:
                        window = backend.windows.active()
                        if window is None or window.identity != turn.launched:
                            raise ToolUnsupported("The launched window is no longer in the foreground.")
                    elif application:
                        matches, complete = self.windows._windows(application)
                        if not complete or len(matches) != 1:
                            raise ToolActionError("Which window should I capture? Bring it forward and request the active window.",
                                                  status="invalid_parameters")
                        window = backend.windows.inspect(matches[0].hwnd)
                        if window is None or window.identity != matches[0].identity:
                            raise ToolUnsupported("The requested window is no longer available.")
                    else:
                        window = backend.windows.active()
                    if expected_window_identity is not None and (
                            window is None or window.identity != expected_window_identity):
                        raise ToolActionError("The expected foreground window changed.", status="unverified")
                    rect = self._window_bounds(backend, window)
                    if measure_window_dpi:
                        window_dpi = _window_dpi(backend, window)
                width, height = rect[2] - rect[0], rect[3] - rect[1]
                if min(width, height) <= 0 or width * height > max_pixels or (
                    target != "all" and not _covered(rect, monitors)
                ):
                    raise ToolActionError("The capture rectangle is outside the connected displays or is too large.",
                                          status="invalid_parameters")
                check_tool_cancellation()
                data = _capture_pixels(backend.gui, rect, monitors)
                captured = datetime.now(timezone.utc)
                if not isinstance(data, bytes) or len(data) != width * height * 4:
                    raise ToolActionError("Windows returned an incomplete screenshot.", status="unverified")
                if not backend.available() or backend.monitors() != displays:
                    raise ToolUnsupported("Desktop access or monitor layout changed during capture.")
                if window is not None:
                    current = backend.windows.inspect(window.hwnd)
                    if current is None or current.identity != window.identity or self._window_bounds(backend, current) != rect:
                        raise ToolUnsupported("The window changed during capture.")
                    if measure_window_dpi and _window_dpi(backend, current) != window_dpi:
                        raise ToolUnsupported("The window DPI changed during capture.")
                check_tool_cancellation()
        except (OSError, AttributeError, backend.windows.error):
            raise ToolUnsupported("Windows could not capture the requested target.") from None
        return CapturedFrame(rect, tuple(ordered), captured, window.identity if window else None,
                             window_dpi, data)

    def _save(self, captured, width, height, pixels):
        header = _bitmap_info(width, height)
        if len(pixels) != width * height * 4:
            raise ToolActionError("Windows returned an incomplete screenshot.", status="unverified")
        header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54) + header
        try:
            directory = (self.directory or Path.home() / "Pictures" / "NEON Screenshots").expanduser().absolute()
            drives = local_drives()
            if directory.anchor.upper() not in drives:
                raise OSError("Non-local destination")
            directory = directory.resolve()
            if directory.anchor.upper() not in drives:
                raise OSError("Non-local destination")
            directory.mkdir(parents=True, exist_ok=True)
            for _ in range(4):
                check_tool_cancellation()
                path = directory / f"screenshot-{captured:%Y%m%d-%H%M%S}-{uuid4().hex}.bmp"
                try:
                    stream = path.open("x+b")
                except FileExistsError:
                    continue
                identity = None
                try:
                    with stream:
                        identity = os.fstat(stream.fileno())
                        stream.write(header)
                        stream.write(pixels)
                        stream.flush()
                        stream.seek(0)
                        if stream.read(len(header)) != header:
                            raise OSError("Unverified bitmap header")
                        for offset in range(0, len(pixels), 1024 * 1024):
                            check_tool_cancellation()
                            chunk = pixels[offset:offset + 1024 * 1024]
                            if stream.read(len(chunk)) != chunk:
                                raise OSError("Unverified bitmap pixels")
                        check_tool_cancellation()
                    observed = path.stat()
                    if not os.path.samestat(observed, identity) or observed.st_size != 54 + len(pixels):
                        raise OSError("The saved image changed")
                    return path
                except BaseException:
                    try:
                        if identity is not None and os.path.samestat(path.stat(), identity):
                            path.unlink()
                    except OSError:
                        pass
                    raise
        except OSError:
            raise ToolActionError("The screenshot could not be saved and verified in the local directory.",
                                  status="unverified") from None
        raise ToolActionError("Could not select a unique screenshot filename.", status="failed")


def format_screenshot(result, prompt):
    choose = reading_language(prompt)
    if result.ok:
        value = result.value
        size = f"{value['width']} × {value['height']}"
        spoken = choose(f"Screenshot saved locally. {size} pixels.", f"स्क्रीनशॉट सेव हो गया। {size} पिक्सेल।",
                        f"Screenshot local folder mein save ho gaya. {size} pixels.")
        return f"{spoken}\n{value['path']}", spoken
    if result.status in {"invalid_parameters", "permission_denied"}:
        message = choose("Which screen, monitor, or window should I capture?", "किस स्क्रीन, मॉनिटर या विंडो का स्क्रीनशॉट लूँ?",
                         "Kis screen, monitor ya window ka screenshot loon?")
    else:
        message = choose("A screenshot could not be saved.", "स्क्रीनशॉट सेव नहीं हो सका।", "Screenshot save nahi ho saka.")
    return "\n".join(filter(None, (message, result.error))), message
