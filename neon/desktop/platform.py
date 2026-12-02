"""Detect native Windows prerequisites without changing the desktop."""

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass
from importlib.util import find_spec
from typing import Literal

Availability = Literal["available", "unavailable", "unverified", "not_applicable"]


@dataclass(frozen=True)
class Probe:
    status: Availability
    reason: str


@dataclass(frozen=True)
class PlatformReport:
    operating_system: str
    windows_compatible: bool
    windows_build: int | None
    interactive_session: Probe
    interactive_desktop: Probe
    native_apis: dict[str, Probe]
    optional_dependencies: dict[str, Probe]


def _optional_dependency(module: str) -> Probe:
    try:
        found = find_spec(module) is not None
    except (ImportError, OSError, ValueError):
        return Probe("unverified", "Python could not inspect this module.")
    if found:
        return Probe("available", "Python can locate the module. Loading and operation were not tested.")
    return Probe("unavailable", "Python could not locate the optional module.")


def _desktop_apis():
    user32 = ctypes.WinDLL("user32.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    open_desktop = user32.OpenInputDesktop
    open_desktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_desktop.restype = wintypes.HANDLE
    close_desktop = user32.CloseDesktop
    close_desktop.argtypes = (wintypes.HANDLE,)
    close_desktop.restype = wintypes.BOOL
    return open_desktop, close_desktop


def _session_apis():
    wts = ctypes.WinDLL("wtsapi32.dll", winmode=0x800)
    query = wts.WTSQuerySessionInformationW
    query.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
    )
    query.restype = wintypes.BOOL
    free = wts.WTSFreeMemory
    free.argtypes = (ctypes.c_void_p,)
    free.restype = None
    return query, free


def _session_state(query, free) -> Probe:
    buffer = ctypes.c_void_p()
    size = wintypes.DWORD()
    try:
        # Local server, current process session, WTSConnectState.
        if query(None, 0xFFFFFFFF, 8, ctypes.byref(buffer), ctypes.byref(size)):
            if buffer.value and size.value == ctypes.sizeof(ctypes.c_int):
                state = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_int)).contents.value
                if state in (0, 3):  # WTSActive or WTSShadow
                    return Probe("available", "Windows reported an active or shadowed process session.")
                if 1 <= state <= 9:
                    return Probe("unavailable", "Windows reported that the process session is inactive.")
    except OSError:
        pass
    finally:
        if buffer.value:
            free(buffer)
    return Probe("unverified", "Windows did not provide a recognized connection state.")


def detect_platform() -> PlatformReport:
    if sys.platform != "win32":
        skipped = Probe("not_applicable", "This probe requires Windows.")
        return PlatformReport(
            sys.platform, False, None, skipped, skipped,
            {"user32": skipped, "wtsapi32": skipped}, {"win32api": skipped},
        )

    version = sys.getwindowsversion()
    dependencies = {"win32api": _optional_dependency("win32api")}
    try:
        open_desktop, close_desktop = _desktop_apis()
    except (AttributeError, OSError):
        native = Probe("unavailable", "Windows could not load OpenInputDesktop and CloseDesktop from user32.")
        desktop = Probe("unverified", "The native desktop probe is unavailable.")
    else:
        native = Probe("available", "OpenInputDesktop and CloseDesktop are present.")
        try:
            handle = open_desktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
            if handle:
                closed = close_desktop(handle)
                desktop = (
                    Probe("available", "The process opened and closed a read handle to the input desktop.")
                    if closed else Probe("unverified", "Windows did not confirm release of the probe handle.")
                )
            else:
                desktop = Probe("unavailable", "The input desktop could not be opened by this process.")
        except OSError:
            desktop = Probe("unverified", "Windows returned an error during the input desktop probe.")
    try:
        query, free = _session_apis()
    except (AttributeError, OSError):
        session_native = Probe("unavailable", "Windows could not load the session APIs from wtsapi32.")
        session = Probe("unverified", "The native session probe is unavailable.")
    else:
        session_native = Probe("available", "WTSQuerySessionInformationW and WTSFreeMemory are present.")
        session = _session_state(query, free)
    return PlatformReport(
        "win32", True, version.build, session, desktop,
        {"user32": native, "wtsapi32": session_native}, dependencies,
    )
