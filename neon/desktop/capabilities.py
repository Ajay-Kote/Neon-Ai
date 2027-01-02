"""Describe desktop implementation independently of host prerequisites."""

from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import JsonValue

from neon.desktop.applications.catalog import ApplicationCatalog
from neon.desktop.filesystem.discovery import FileDiscovery
from neon.desktop.output.controls import OutputControl
from neon.desktop.platform import detect_platform
from neon.desktop.windows.service import WindowService
from neon.tools.execution import ToolUnsupported
from neon.tools.monitoring import MONITORING_TOOLS

CapabilityStatus = Literal[
    "implemented_available", "implemented_unavailable", "not_implemented", "unverified"
]


@dataclass(frozen=True)
class Capability:
    status: CapabilityStatus
    reason: str


def get_desktop_capabilities(
    catalog: ApplicationCatalog | None = None, windows: WindowService | None = None,
    output: OutputControl | None = None, files: FileDiscovery | None = None,
) -> dict[str, JsonValue]:
    platform = detect_platform()
    if not platform.windows_compatible:
        detection = Capability("implemented_unavailable", "Windows desktop control requires Windows.")
    elif "unverified" in (platform.interactive_desktop.status, platform.interactive_session.status):
        detection = Capability("unverified", "The platform was detected, with some desktop prerequisites unverified.")
    else:
        detection = Capability("implemented_available", "This report measured Windows desktop prerequisites.")
    discovered, launched = catalog.capability_evidence() if catalog is not None else (False, False)
    if not platform.windows_compatible:
        discovery = launch = Capability("implemented_unavailable", "Requires Windows.")
    else:
        discovery = (
            Capability("implemented_available", "Windows application discovery returned validated entries.")
            if discovered else Capability("unverified", "Discovery is implemented. Run an application lookup to verify it.")
        )
        if platform.interactive_session.status == "unavailable" or platform.interactive_desktop.status == "unavailable":
            launch = Capability("implemented_unavailable", "The current Windows session or input desktop is unavailable.")
        elif launched and detection.status == "implemented_available":
            launch = Capability("implemented_available", "An application launch was verified in this NEON session.")
        else:
            launch = Capability("unverified", "Launch is implemented. Readiness is verified per application attempt.")
    platform_report = asdict(platform)
    if not platform.windows_compatible or "unavailable" in (
        platform.interactive_session.status, platform.interactive_desktop.status,
    ):
        window_control = Capability("implemented_unavailable", "Requires an interactive Windows desktop.")
    elif windows is not None and windows.observed:
        window_control = Capability("implemented_available", "Window discovery was observed. Actions are verified individually.")
    else:
        window_control = Capability("unverified", "Window discovery and management are implemented. Run a window lookup to verify.")
    if not platform.windows_compatible:
        file_discovery = file_opening = Capability("implemented_unavailable", "Requires Windows.")
    else:
        file_discovery = (Capability("implemented_available", "A bounded local directory scan was observed.")
                          if files is not None and files.observed
                          else Capability("unverified", "Bounded local file and folder discovery is implemented."))
        file_opening = Capability("unverified", "Windows shell handoff is supported for eligible documents, media and folders.")
        if "unavailable" in (platform.interactive_session.status, platform.interactive_desktop.status):
            file_opening = Capability("implemented_unavailable", "Requires an interactive Windows desktop.")
    report = {
        "target": "local_host",
        "message": detection.reason,
        "verification": "partial" if detection.status == "unverified" else "verified",
        "platform": platform_report,
        "capabilities": {
            "capability_detection": asdict(detection),
            "application_discovery": asdict(discovery),
            "application_launch": asdict(launch),
            "application_management": asdict(window_control),
            "window_management": asdict(window_control),
            "file_discovery": asdict(file_discovery),
            "file_opening": asdict(file_opening),
            "file_operations": asdict(Capability(
                "implemented_unavailable" if not platform.windows_compatible else
                "implemented_available" if files is not None and files.management_observed else "unverified",
                "Bounded local create, copy, move, rename and Recycle Bin operations require eligible Windows paths.",
            )),
            "mouse_and_keyboard": asdict(Capability(
                window_control.status if window_control.status == "implemented_unavailable" else "unverified",
                "Windows input is implemented for verified local editing and calculator contexts.",
            )),
            "clipboard": asdict(Capability(
                window_control.status if window_control.status == "implemented_unavailable" else "unverified",
                "Windows clipboard operations are implemented with local-only text results.",
            )),
            "audio_control": asdict(_output_capability(
                platform.windows_compatible, output.audio_available if output is not None else None,
                "Default playback volume and mute",
            )),
            "display_control": asdict(_output_capability(
                platform.windows_compatible, output.brightness_available if output is not None else None,
                "Windows display brightness",
            )),
            "system_monitoring": asdict(Capability(
                "unverified", "Read-only system monitoring is implemented. Each tool reports its available metrics.",
            )),
            "screenshots": asdict(Capability(
                "unverified" if window_control.status != "implemented_unavailable" else "implemented_unavailable",
                "Local screenshot capture requires an interactive desktop. Capture targets are verified per request.",
            )),
            "screen_observation": asdict(Capability(
                "unverified" if window_control.status != "implemented_unavailable" else "implemented_unavailable",
                "Local-only screen observations report physical-pixel bounds; optional English OCR requires Tesseract. General visual understanding is not implemented.",
            )),
            "power_management": asdict(Capability(
                "unverified" if platform.windows_compatible else "implemented_unavailable",
                "Windows support, session access and permissions are checked per power operation.",
            )),
            "approved_terminal_commands": asdict(Capability(
                "unverified" if platform.windows_compatible else "implemented_unavailable",
                "Fixed read-only diagnostics use validated Windows system utilities.",
            )),
        },
        "existing_system_tools": [
            "get_local_time", "get_battery_status", "get_cpu_usage", "get_memory_usage", *MONITORING_TOOLS,
        ],
    }
    if not platform.windows_compatible:
        raise ToolUnsupported(detection.reason, report)
    return report


def _output_capability(windows: bool, observed: bool | None, label: str) -> Capability:
    if not windows:
        return Capability("implemented_unavailable", "Requires Windows.")
    if observed:
        return Capability("implemented_available", f"{label} was observed. Hardware availability can change.")
    if observed is False:
        return Capability("implemented_unavailable", f"{label} was unavailable on the last device check.")
    return Capability("unverified", f"{label} is implemented. Read the current value to verify device support.")
