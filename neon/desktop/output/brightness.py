"""Windows WMI panel brightness and DXVA2 monitor brightness."""

from __future__ import annotations

import ctypes
import hashlib
import re
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from itertools import islice
from math import ceil

MAX_DISPLAYS = 8


def _id(key: str) -> str:
    return "display_" + hashlib.sha256(key.casefold().encode("utf-8")).hexdigest()[:16]


def _monitor_key(value: str) -> str:
    canonical = value.upper().removeprefix("\\\\?\\").replace("#", "\\")
    return re.sub(r"_\d+$", "", "\\".join(canonical.split("\\")[:3]))


@dataclass(frozen=True)
class Display:
    identifier: str
    kind: str
    read: Callable[[], int] | None
    write: Callable[[int, int], int] | None


def _wmi_display(session, row, writer, error, cleanup: ExitStack) -> Display:
    instance = str(row.InstanceName)
    path = row.Path_.RelPath
    levels = sorted({int(value) for value in (row.Level or ()) if 0 <= int(value) <= 100})
    writable = writer is not None and bool(levels)
    references = [session, writer]
    cleanup.callback(references.clear)

    def read() -> int:
        try:
            current = references[0].Get(path)
            value = int(current.CurrentBrightness)
            if not current.Active or current.InstanceName != instance or not 0 <= value <= 100:
                raise OSError("Display state is unavailable.")
            return value
        except error:
            raise OSError("Display state is unavailable.") from None

    def write(percent: int, floor: int) -> int:
        allowed = [level for level in levels if level >= floor]
        if not allowed:
            raise OSError("The display cannot meet the configured brightness minimum.")
        expected = min(allowed, key=lambda level: (abs(level - percent), -level))
        read()  # Confirm the panel is still active before invoking its WMI method.
        try:
            writer = references[1]
            method = writer.Methods_.Item("WmiSetBrightness")
            arguments = method.InParameters.SpawnInstance_()
            arguments.Properties_.Item("Timeout").Value = 0
            arguments.Properties_.Item("Brightness").Value = expected
            result = writer.ExecMethod_("WmiSetBrightness", arguments)
            if result is not None and int(result.Properties_.Item("ReturnValue").Value) != 0:
                raise OSError("Windows rejected the brightness request.")
        except error:
            raise OSError("Windows rejected the brightness request.") from None
        return expected

    return Display(_id("wmi:" + instance), "internal", read, write if writable else None)


def _wmi_displays(cleanup: ExitStack, get_object, error) -> tuple[list[Display], set[str]]:
    found = []
    keys = set()
    try:
        wmi = get_object(r"winmgmts:{impersonationLevel=impersonate}!\\.\root\wmi")
        try:
            methods = {row.InstanceName: row for row in wmi.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods")}
        except error:
            methods = {}
        for panel in islice(wmi.ExecQuery("SELECT * FROM WmiMonitorBrightness WHERE Active = TRUE"), MAX_DISPLAYS):
            try:
                found.append(_wmi_display(wmi, panel, methods.get(panel.InstanceName), error, cleanup))
                keys.add(_monitor_key(panel.InstanceName))
            except (AttributeError, TypeError, ValueError, error):
                continue
    except (AttributeError, TypeError, ValueError, error):
        pass
    return found, keys


class _PhysicalMonitor(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("description", wintypes.WCHAR * 128)]


def _dxva() -> object:
    dll = ctypes.WinDLL("dxva2.dll", winmode=0x800)
    dword_ptr = ctypes.POINTER(wintypes.DWORD)
    physical_ptr = ctypes.POINTER(_PhysicalMonitor)
    signatures = {
        "GetNumberOfPhysicalMonitorsFromHMONITOR": (wintypes.HANDLE, dword_ptr),
        "GetPhysicalMonitorsFromHMONITOR": (wintypes.HANDLE, wintypes.DWORD, physical_ptr),
        "DestroyPhysicalMonitors": (wintypes.DWORD, physical_ptr),
        "GetMonitorBrightness": (wintypes.HANDLE, dword_ptr, dword_ptr, dword_ptr),
        "SetMonitorBrightness": (wintypes.HANDLE, wintypes.DWORD),
    }
    for name, arguments in signatures.items():
        method = getattr(dll, name)
        method.argtypes = arguments
        method.restype = wintypes.BOOL
    return dll


def _ddc_values(dll, handle) -> tuple[int, int, int]:
    lo, value, hi = (wintypes.DWORD() for _ in range(3))
    if (not dll.GetMonitorBrightness(handle, ctypes.byref(lo), ctypes.byref(value), ctypes.byref(hi))
            or not lo.value <= value.value <= hi.value or hi.value == lo.value):
        raise OSError("The monitor did not report a supported brightness range.")
    return lo.value, value.value, hi.value


def _ddc_display(dll, handle, identifier: str) -> Display:
    try:
        _ddc_values(dll, handle)
    except OSError:
        return Display(identifier, "external", None, None)

    def read() -> int:
        lo, value, hi = _ddc_values(dll, handle)
        return round((value - lo) * 100 / (hi - lo))

    def write(percent: int, floor: int) -> int:
        lo, _, hi = _ddc_values(dll, handle)
        scale = hi - lo
        raw = lo + max(ceil(floor * scale / 100), round(percent * scale / 100))
        if not dll.SetMonitorBrightness(handle, raw):
            raise OSError("The monitor rejected the brightness request.")
        return round((raw - lo) * 100 / scale)

    return Display(identifier, "external", read, write)


@contextmanager
def displays():
    if sys.platform != "win32":
        raise OSError("Windows monitor interfaces are unavailable.")
    import pythoncom
    import pywintypes
    import win32api
    from win32com.client import GetObject

    owns_com = True
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except pywintypes.com_error as exc:
        if exc.hresult != -2147417850:  # RPC_E_CHANGED_MODE
            raise OSError("Windows could not initialize display management.") from None
        owns_com = False
    with ExitStack() as cleanup:
        if owns_com:
            cleanup.callback(pythoncom.CoUninitialize)
        found, panel_keys = _wmi_displays(cleanup, GetObject, pywintypes.com_error)

        try:
            dll = _dxva()
            for monitor, _, _ in win32api.EnumDisplayMonitors()[:MAX_DISPLAYS]:
                if len(found) >= MAX_DISPLAYS:
                    break
                display = win32api.GetMonitorInfo(monitor)["Device"]
                try:
                    key = win32api.EnumDisplayDevices(display, 0, 1).DeviceID
                except pywintypes.error:
                    key = ""
                if key and _monitor_key(key) in panel_keys:
                    continue
                count = wintypes.DWORD()
                identity = _id(f"ddc:{display}:{key}")
                # Without a monitor mapping, a DXVA2 entry might duplicate an existing WMI panel.
                if (panel_keys and not key or not dll.GetNumberOfPhysicalMonitorsFromHMONITOR(int(monitor), ctypes.byref(count))
                        or not 1 <= count.value <= MAX_DISPLAYS):
                    found.append(Display(identity, "external", None, None))
                    continue
                physical = (_PhysicalMonitor * count.value)()
                if not dll.GetPhysicalMonitorsFromHMONITOR(int(monitor), count.value, physical):
                    found.append(Display(identity, "external", None, None))
                    continue
                cleanup.callback(dll.DestroyPhysicalMonitors, count.value, physical)
                descriptions = Counter(item.description for item in physical)
                for index, item in enumerate(physical[:MAX_DISPLAYS - len(found)]):
                    monitor_id = _id(f"{identity}:{index}:{item.description}")
                    if descriptions[item.description] > 1:
                        # Mirrored identical physical monitors cannot be selected reliably by this logical monitor.
                        found.append(Display(monitor_id, "external", None, None))
                    else:
                        found.append(_ddc_display(dll, item.handle, monitor_id))
        except (OSError, AttributeError, pywintypes.error):
            pass
        yield tuple(found)
