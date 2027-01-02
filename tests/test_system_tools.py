import ctypes
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools import builtin
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.tools.monitoring import MONITORING_TOOLS
from neon.desktop.power import UTILITY_TOOLS


@pytest.fixture
def registry():
    return builtin.create_tool_registry()


@pytest.mark.parametrize(("flags", "expected"), [(8, True), (1, False), (255, None), (128, None)])
def test_windows_charging_uses_battery_flag(monkeypatch, flags, expected):
    def read_status(pointer):
        status = ctypes.cast(pointer, ctypes.POINTER(builtin._SystemPowerStatus)).contents
        status.battery_flag = flags
        status.ac_line_status = 1
        return 1

    monkeypatch.setattr(builtin, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(GetSystemPowerStatus=read_status)),
        raising=False,
    )
    assert builtin._power_flags() == (expected, True)


@pytest.mark.parametrize(
    ("battery", "charging", "expected"),
    [
        (None, (None, True), {"battery_available": False, "percent": None, "charging": None, "ac_connected": True}),
        (SimpleNamespace(percent=72.5, power_plugged=True), (False, True),
         {"battery_available": True, "percent": 72.5, "charging": False, "ac_connected": True}),
        (SimpleNamespace(percent=255), (None, None),
         {"battery_available": True, "percent": None, "charging": None, "ac_connected": None}),
    ],
)
def test_battery_reports_only_available_readings(monkeypatch, registry, battery, charging, expected):
    monkeypatch.setattr(builtin.psutil, "sensors_battery", Mock(return_value=battery))
    charging_reader = Mock(return_value=charging)
    monkeypatch.setattr(builtin, "_power_flags", charging_reader)
    assert registry.get("get_battery_status").handler() == expected
    charging_reader.assert_called_once_with()


def test_memory_reports_psutil_values_in_bytes(monkeypatch, registry):
    memory = SimpleNamespace(total=8192, used=4096, available=4096, percent=50.0)
    monkeypatch.setattr(builtin.psutil, "virtual_memory", Mock(return_value=memory))
    assert registry.get("get_memory_usage").handler() == {
        "total_bytes": 8192, "used_bytes": 4096, "available_bytes": 4096, "percent": 50.0,
    }


@pytest.mark.parametrize("cores", [8, None])
def test_cpu_takes_one_short_sample(monkeypatch, registry, cores):
    cpu_percent = Mock(return_value=12.5)
    cpu_count = Mock(return_value=cores)
    monkeypatch.setattr(builtin.psutil, "cpu_percent", cpu_percent)
    cpu_count.side_effect = (cores, 4)
    monkeypatch.setattr(builtin.psutil, "cpu_count", cpu_count)
    monkeypatch.setattr(builtin.platform, "machine", lambda: "AMD64")
    assert registry.get("get_cpu_usage").handler() == {
        "percent": 12.5, "logical_cores": cores, "physical_cores": 4, "architecture": "AMD64",
    }
    cpu_percent.assert_called_once_with(interval=0.1)
    assert [call.kwargs for call in cpu_count.call_args_list] == [{"logical": True}, {"logical": False}]


def test_agent_executes_three_system_tools_from_one_response(monkeypatch, registry, tmp_path):
    monkeypatch.setattr(builtin.psutil, "sensors_battery", Mock(return_value=None))
    memory = SimpleNamespace(total=8192, used=4096, available=4096, percent=50.0)
    monkeypatch.setattr(builtin.psutil, "virtual_memory", Mock(return_value=memory))
    monkeypatch.setattr(builtin.psutil, "cpu_percent", Mock(return_value=12.5))
    monkeypatch.setattr(builtin.psutil, "cpu_count", Mock(return_value=8))

    names = ("get_battery_status", "get_memory_usage", "get_cpu_usage")
    assert all(registry.get(name).permission is PermissionLevel.READ_ONLY for name in names)
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=tuple(ToolCall(name=name, id=name) for name in names)),
        LLMResponse(text="Battery unavailable. RAM 50%, CPU 12.5%."),
    ]
    confirm = Mock()
    path = tmp_path / "tools.jsonl"
    executor = ToolExecutor(registry, PermissionPolicy(confirm), JsonlToolAudit(path))
    agent = NeonAgent(provider, executor=executor)

    assert agent.respond("Meri battery, RAM aur CPU usage check karo.").text == (
        "Battery unavailable. RAM 50%, CPU 12.5%."
    )
    confirm.assert_not_called()
    initial, continuation = (call.args[0] for call in provider.generate.call_args_list)
    assert {tool.name for tool in initial.tools} == {
        *names, *MONITORING_TOOLS, *UTILITY_TOOLS, "get_local_time", "get_desktop_capabilities",
        "list_installed_apps", "find_application", "launch_application", "open_application",
        "list_running_apps", "list_open_windows", "get_active_window", "focus_window", "minimize_window",
        "maximize_window", "restore_window", "close_window", "show_desktop", "manage_window", "desktop_plan",
        "get_volume", "set_volume", "adjust_volume", "get_mute_status", "mute_audio", "unmute_audio",
        "get_brightness", "set_brightness", "adjust_brightness",
        "search_files", "search_folders", "list_directory", "get_file_info", "get_recent_files", "open_file", "open_folder",
        "create_file", "create_folder", "copy_item", "move_item", "rename_item", "delete_item",
        "get_cursor_position", "get_screen_dimensions", "move_cursor", "click_mouse", "scroll_mouse", "drag_mouse",
        "type_text", "press_key", "keyboard_shortcut", "enter_calculation",
        "read_clipboard", "set_clipboard", "clear_clipboard", "capture_screenshot", "observe_screen",
    }
    results = continuation.tool_exchanges[0].results
    assert [(result.id, result.ok, result.value["percent"]) for result in results] == [
        (names[0], True, None), (names[1], True, 50.0), (names[2], True, 12.5),
    ]
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(record["tool"], record["outcome"]) for record in records] == [
        (name, outcome) for name in names for outcome in ("started", "succeeded")
    ]
