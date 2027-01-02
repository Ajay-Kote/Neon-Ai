"""Built-in, trusted tools available to NEON in the terminal."""

import ctypes
import platform
import sys
from datetime import datetime
from functools import partial
from pathlib import Path

import psutil
from pydantic import BaseModel, ConfigDict

from neon.desktop.applications.catalog import register_application_tools
from neon.desktop.capabilities import get_desktop_capabilities
from neon.desktop.filesystem.management import register_management_tools
from neon.desktop.filesystem.discovery import DEFAULT_SEARCH_ENTRIES, DEFAULT_SEARCH_SECONDS, register_file_tools
from neon.desktop.input.controls import register_input_tools
from neon.desktop.output.controls import register_output_tools
from neon.desktop.power import register_utility_tools
from neon.desktop.screenshots import SCREENSHOT_TOOL, ScreenshotArguments, ScreenshotService, screenshot_permission
from neon.desktop.windows.service import register_window_tools
from neon.security.permissions import PermissionLevel
from neon.tools.monitoring import register_monitoring_tools
from neon.vision.observation import register_observation_tool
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


def create_tool_registry(
    *, minimum_brightness: int = 10, file_search_entries: int = DEFAULT_SEARCH_ENTRIES,
    file_search_seconds: float = DEFAULT_SEARCH_SECONDS, screenshot_directory: Path | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.tool(
        "get_local_time", "Get the current date and time from the host Windows clock.",
        NoArguments, category="system", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY,
    )
    def get_local_time() -> dict[str, str]:
        return {"local_time": datetime.now().astimezone().isoformat(timespec="seconds")}

    @registry.tool(
        "get_battery_status",
        "Read the host battery percentage, active charging, and AC connection status. "
        "Null readings indicate unavailable information.",
        NoArguments, category="system", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY,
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
        NoArguments, category="system", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY,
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
        "get_cpu_usage", "Read system-wide CPU utilization, logical and physical core counts, and processor architecture.",
        NoArguments, category="system", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY,
    )
    def get_cpu_usage() -> dict[str, int | float | str | None]:
        return {
            "percent": psutil.cpu_percent(interval=0.1),
            "logical_cores": psutil.cpu_count(logical=True),
            "physical_cores": psutil.cpu_count(logical=False),
            "architecture": platform.machine() or None,
        }

    register_monitoring_tools(registry, NoArguments)
    register_utility_tools(registry, NoArguments)
    catalog = register_application_tools(registry)
    windows = register_window_tools(registry, catalog)
    output = register_output_tools(registry, minimum_brightness)
    files = register_file_tools(registry, file_search_entries, file_search_seconds)
    register_management_tools(registry, files)
    register_input_tools(registry)
    screenshots = ScreenshotService(windows, screenshot_directory)
    registry.tool(
        SCREENSHOT_TOOL,
        "Save a local screenshot of the primary screen, all monitors, a numbered monitor, the foreground window, or a physical-pixel region.",
        ScreenshotArguments, category="desktop", capabilities=frozenset({"windows"}),
        permission=PermissionLevel.LOW_RISK, requires_request_evidence=True, request_permission=screenshot_permission,
    )(screenshots.capture)
    register_observation_tool(registry, screenshots)
    registry.tool(
        "get_desktop_capabilities",
        "Detect which desktop capabilities NEON can use on this host. Report current Windows compatibility, "
        "input desktop access, prerequisites, and implemented or planned features.",
        NoArguments, category="desktop", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY,
    )(partial(get_desktop_capabilities, catalog=catalog, windows=windows, output=output, files=files))
    return registry
