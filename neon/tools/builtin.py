"""Built-in, trusted tools available to NEON in the terminal."""

import ctypes
import sys
from datetime import datetime

import psutil
from pydantic import BaseModel, ConfigDict

from neon.security.permissions import PermissionLevel
from neon.tools.registry import ToolRegistry


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ac_line_status", ctypes.c_uint8),
        ("battery_flag", ctypes.c_uint8),
        ("battery_life_percent", ctypes.c_uint8),
        ("system_status_flag", ctypes.c_uint8),
        ("battery_life_time", ctypes.c_uint32),
        ("battery_full_life_time", ctypes.c_uint32),
    ]


def _power_flags() -> tuple[bool | None, bool | None]:
    """Read charging and AC connection independently from one Windows snapshot."""
    if sys.platform != "win32":
        return None, None
    status = _SystemPowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None, None
    charging = None if status.battery_flag == 255 or status.battery_flag & 128 else bool(status.battery_flag & 8)
    connected = bool(status.ac_line_status) if status.ac_line_status in {0, 1} else None
    return charging, connected


def create_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()

    @registry.tool(
        "get_local_time", "Get the current date and time from the host Windows clock.",
        NoArguments, category="system", permission=PermissionLevel.READ_ONLY,
    )
    def get_local_time() -> dict[str, str]:
        return {"local_time": datetime.now().astimezone().isoformat(timespec="seconds")}

    @registry.tool(
        "get_battery_status",
        "Read the host battery percentage, active charging, and AC connection status. "
        "Null readings indicate unavailable information.",
        NoArguments, category="system", permission=PermissionLevel.READ_ONLY,
    )
    def get_battery_status() -> dict[str, bool | float | None]:
        battery = psutil.sensors_battery()
        charging, ac_connected = _power_flags()
        if battery is None:
            return {"battery_available": False, "percent": None, "charging": None, "ac_connected": ac_connected}
        percent = battery.percent
        return {
            "battery_available": True,
            "percent": percent if isinstance(percent, (int, float)) and 0 <= percent <= 100 else None,
            "charging": charging,
            "ac_connected": ac_connected,
        }

    @registry.tool(
        "get_memory_usage", "Read total, used, and available physical RAM in bytes and RAM usage percentage.",
        NoArguments, category="system", permission=PermissionLevel.READ_ONLY,
    )
    def get_memory_usage() -> dict[str, int | float]:
        memory = psutil.virtual_memory()
        return {
            "total_bytes": memory.total,
            "used_bytes": memory.used,
            "available_bytes": memory.available,
            "percent": memory.percent,
        }

    @registry.tool(
        "get_cpu_usage", "Read system-wide CPU utilization percentage and logical CPU core count.",
        NoArguments, category="system", permission=PermissionLevel.READ_ONLY,
    )
    def get_cpu_usage() -> dict[str, int | float | None]:
        return {
            "percent": psutil.cpu_percent(interval=0.1),
            "logical_cores": psutil.cpu_count(logical=True),
        }

    return registry
