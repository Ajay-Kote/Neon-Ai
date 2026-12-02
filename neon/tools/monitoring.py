"""Bounded read-only monitoring of the local host."""

import ctypes
import math
import sys
from pathlib import PureWindowsPath
from time import monotonic, sleep, time
from typing import Literal

import psutil
from pydantic import BaseModel, ConfigDict, Field

from neon.desktop.filesystem.native import local_drives
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolUnsupported, check_tool_cancellation
from neon.tools.registry import ToolRegistry

MAX_PROCESSES = 256
MAX_INTERFACES = 32
MAX_GPUS = 8
PROCESS_SAMPLE_SECONDS = 0.1
PROBE_ERRORS = (OSError, psutil.Error, NotImplementedError)


class DiskArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drive: str | None = Field(default=None, pattern=r"^[A-Za-z]:?$",
                              description="A local Windows drive letter, such as C or C:. Omit to list local drives.")


class ProcessArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sort_by: Literal["memory", "cpu"] = "memory"
    limit: int = Field(default=5, ge=1, le=10)


class TemperatureArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: Literal["cpu", "gpu", "both"] = "both"


def get_disk_usage(drive=None):
    if sys.platform != "win32":
        raise ToolUnsupported("Drive-letter storage monitoring requires Windows.")
    try:
        roots = local_drives()
    except PROBE_ERRORS:
        raise ToolUnsupported("Local drive discovery is unavailable.") from None
    if drive is not None:
        root = drive[0].upper() + ":\\"
        if root not in roots:
            raise ToolUnsupported("The requested local drive is unavailable.")
        roots = {root}
    rows = []
    for root in sorted(roots):
        check_tool_cancellation()
        try:
            usage = psutil.disk_usage(root)
        except PROBE_ERRORS:
            rows.append({"drive": root[:2], "status": "unavailable"})
        else:
            rows.append({"drive": root[:2], "status": "available", "total_bytes": usage.total,
                         "used_bytes": usage.used, "free_bytes": usage.free})
    result = {"drives": rows}
    if not any(row["status"] == "available" for row in rows):
        raise ToolUnsupported("No requested drive usage could be read.", result)
    return result


def get_system_uptime():
    try:
        boot = psutil.boot_time()
    except PROBE_ERRORS:
        raise ToolUnsupported("System uptime is unavailable.") from None
    if type(boot) not in (int, float) or boot <= 0:
        raise ToolUnsupported("System uptime is unavailable.")
    seconds = time() - boot
    if not math.isfinite(seconds) or seconds < 0:
        raise ToolUnsupported("System uptime is unavailable.")
    return {"uptime_seconds": int(seconds)}


def list_process_usage(sort_by="memory", limit=5):
    try:
        pids = psutil.pids()
    except PROBE_ERRORS:
        raise ToolUnsupported("The local process list is unavailable.") from None
    deadline = monotonic() + 0.75
    candidates = []
    attempted = 0
    for pid in pids[:MAX_PROCESSES]:
        check_tool_cancellation()
        if monotonic() >= deadline:
            break
        attempted += 1
        if pid == 0:
            continue
        try:
            process = psutil.Process(pid)
            name = PureWindowsPath(process.name()).name
            memory = process.memory_info().rss
            if sort_by == "cpu":
                process.cpu_percent(interval=None)
        except PROBE_ERRORS:
            continue
        name = "".join(char for char in name if char.isprintable()).strip()[:80]
        if name and type(memory) is int and memory >= 0:
            candidates.append((process, {"name": name, "resident_memory_bytes": memory}))
    rows = []
    if candidates and sort_by == "cpu":
        sleep(PROCESS_SAMPLE_SECONDS)
    deadline = monotonic() + 0.75
    for process, row in candidates:
        check_tool_cancellation()
        if sort_by == "cpu":
            if monotonic() >= deadline:
                break
            try:
                if not process.is_running():
                    continue
                percent = process.cpu_percent(interval=None)
            except PROBE_ERRORS:
                continue
            if not math.isfinite(percent) or percent < 0:
                continue
            row["cpu_percent"] = percent
        rows.append(row)
    key = "cpu_percent" if sort_by == "cpu" else "resident_memory_bytes"
    rows.sort(key=lambda row: (-row[key], row["name"].casefold()))
    result = {"processes": rows[:limit], "sorted_by": sort_by, "sampled_processes": len(rows),
              "skipped_processes": attempted - len(rows), "scan_limited": attempted < len(pids)}
    if not rows:
        raise ToolUnsupported("No local process readings were available.", result)
    return result


def get_network_status():
    try:
        stats = psutil.net_if_stats()
    except PROBE_ERRORS:
        raise ToolUnsupported("Local network link status is unavailable.") from None
    try:
        counters = psutil.net_io_counters(pernic=True, nowrap=False) or {}
    except PROBE_ERRORS:
        counters = {}
    rows = []
    for index, name in enumerate(sorted(stats)[:MAX_INTERFACES], 1):
        link, traffic = stats[name], counters.get(name)
        speed = link.speed if type(link.speed) is int and link.speed > 0 else None
        rows.append({"interface": index, "link_up": link.isup, "speed_mbps": speed,
                     "bytes_sent": traffic.bytes_sent if traffic is not None else None,
                     "bytes_received": traffic.bytes_recv if traffic is not None else None})
    return {"interfaces": rows, "interfaces_limited": len(stats) > MAX_INTERFACES, "internet_reachability": None}


def _nvidia_temperatures():
    # NVML uses the C calling convention. Load only from Windows System32.
    library = ctypes.CDLL("nvml.dll", winmode=0x800)
    if library.nvmlInit_v2() != 0:
        return []
    try:
        count = ctypes.c_uint()
        if library.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
            return []
        values = []
        for index in range(min(count.value, MAX_GPUS)):
            check_tool_cancellation()
            handle, temperature = ctypes.c_void_p(), ctypes.c_uint()
            if (library.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)) == 0
                    and library.nvmlDeviceGetTemperature(handle, 0, ctypes.byref(temperature)) == 0
                    and 0 < temperature.value <= 150):
                values.append(temperature.value)
        return values
    finally:
        library.nvmlShutdown()


def get_hardware_temperatures(component="both"):
    keys = {"cpu": ("coretemp", "k10temp", "zenpower", "cpu_thermal"),
            "gpu": ("amdgpu", "nouveau", "nvidia")}
    try:
        readings = (psutil.sensors_temperatures() or {}) if hasattr(psutil, "sensors_temperatures") else {}
    except PROBE_ERRORS:
        readings = {}
    result = {}
    for name in (keys if component == "both" else (component,)):
        values = [sensor.current for driver in keys[name] for sensor in readings.get(driver, ())
                  if type(sensor.current) in (int, float) and 0 < sensor.current <= 150]
        if name == "gpu" and not values and sys.platform == "win32":
            try:
                values = _nvidia_temperatures()
            except (OSError, AttributeError):
                pass
        result[name] = {"status": "available", "max_celsius": max(values)} if values else {"status": "unsupported"}
    if all(value["status"] == "unsupported" for value in result.values()):
        raise ToolUnsupported("No reliable sensor reading is available for the requested hardware.", result)
    return result


MONITORING_TOOLS = ("get_disk_usage", "get_system_uptime", "list_process_usage",
                    "get_network_status", "get_hardware_temperatures")


def register_monitoring_tools(registry: ToolRegistry, empty_schema):
    for handler, schema, description in (
        (get_disk_usage, DiskArguments, "Read total, used, and free bytes by local Windows drive letter."),
        (get_system_uptime, empty_schema, "Read elapsed seconds since the local operating system booted."),
        (list_process_usage, ProcessArguments,
         "Rank sampled running processes by resident memory or recent CPU usage. Results may be partial."),
        (get_network_status, empty_schema,
         "Read local interface link status, reported speed, and cumulative traffic. Internet reachability is not tested."),
        (get_hardware_temperatures, TemperatureArguments,
         "Read the highest available CPU or GPU sensor temperature in Celsius. Unsupported sensors are reported."),
    ):
        registry.tool(handler.__name__, description, schema, category="system",
                      capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY)(handler)
