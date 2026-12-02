from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.input.controls import InputTurn
from neon.intent.router import Decision, IntentRouter
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools import monitoring
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor


@pytest.fixture
def executor():
    return ToolExecutor(create_tool_registry(), PermissionPolicy(), Mock())


def execute(executor, name, **arguments):
    return executor.execute(ToolCall(name=name, arguments=arguments))


def test_disk_reads_only_requested_local_drive_and_rejects_paths(monkeypatch, executor):
    monkeypatch.setattr(monitoring, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(monitoring, "local_drives", lambda: {"C:\\", "D:\\"})
    usage = Mock(return_value=SimpleNamespace(total=100, used=60, free=40))
    monkeypatch.setattr(monitoring.psutil, "disk_usage", usage)
    assert execute(executor, "get_disk_usage", drive="c:").value == {
        "drives": [{"drive": "C:", "status": "available", "total_bytes": 100, "used_bytes": 60, "free_bytes": 40}],
    }
    assert execute(executor, "get_disk_usage", drive="Z").status == "unsupported"
    assert execute(executor, "get_disk_usage", drive="C:\\private").status == "invalid_parameters"
    usage.assert_called_once_with("C:\\")
    usage.side_effect = PermissionError("private path")
    result = execute(executor, "get_disk_usage")
    assert result.status == "unsupported"
    assert [row["drive"] for row in result.value["drives"]] == ["C:", "D:"]
    assert "private path" not in result.model_dump_json()


@pytest.mark.parametrize(("boot", "status"), [(100, "success"), (None, "unsupported"), (300, "unsupported")])
def test_uptime_unavailable_or_fresh(monkeypatch, executor, boot, status):
    monkeypatch.setattr(monitoring, "time", lambda: 200)
    monkeypatch.setattr(monitoring.psutil, "boot_time", lambda: boot)
    result = execute(executor, "get_system_uptime")
    assert result.status == status
    if result.ok:
        assert result.value == {"uptime_seconds": 100}


def fake_process(name, rss):
    process = Mock()
    process.name.return_value = name
    process.memory_info.return_value = SimpleNamespace(rss=rss)
    return process


def test_process_scan_is_bounded_and_handles_denied_or_exited_processes(monkeypatch, executor):
    small = fake_process("small.exe", 20)
    large = fake_process(r"C:\private\large.exe", 50)
    process = Mock(side_effect=[small, monitoring.psutil.AccessDenied(), large, monitoring.psutil.NoSuchProcess(4)])
    monkeypatch.setattr(monitoring.psutil, "pids", lambda: [1, 2, 3, 4, 5])
    monkeypatch.setattr(monitoring.psutil, "Process", process)
    monkeypatch.setattr(monitoring, "MAX_PROCESSES", 4)
    result = execute(executor, "list_process_usage", limit=1)
    assert result.value == {
        "processes": [{"name": "large.exe", "resident_memory_bytes": 50}], "sorted_by": "memory",
        "sampled_processes": 2, "skipped_processes": 2, "scan_limited": True,
    }
    for entry in (small, large):
        entry.cmdline.assert_not_called()
        entry.cpu_percent.assert_not_called()
    assert process.call_count == 4


def test_cpu_process_ranking_uses_one_short_sample_and_checks_identity(monkeypatch, executor):
    retained, exited = fake_process("active.exe", 100), fake_process("exited.exe", 200)
    retained.is_running.return_value = True
    exited.is_running.return_value = False
    retained.cpu_percent.side_effect = [0, 37.5]
    monkeypatch.setattr(monitoring.psutil, "pids", lambda: [1, 2])
    monkeypatch.setattr(monitoring.psutil, "Process", Mock(side_effect=[retained, exited]))
    delay = Mock()
    monkeypatch.setattr(monitoring, "sleep", delay)
    result = execute(executor, "list_process_usage", sort_by="cpu")
    assert result.value["processes"] == [
        {"name": "active.exe", "resident_memory_bytes": 100, "cpu_percent": 37.5},
    ]
    assert result.value["skipped_processes"] == 1
    delay.assert_called_once_with(0.1)
    exited.cpu_percent.assert_called_once_with(interval=None)


def test_network_reports_link_and_counters_without_identifiers(monkeypatch, executor):
    monkeypatch.setattr(monitoring.psutil, "net_if_stats", lambda: {
        "private-adapter": SimpleNamespace(isup=True, speed=1000),
    })
    traffic = Mock(return_value={"private-adapter": SimpleNamespace(bytes_sent=20, bytes_recv=30)})
    monkeypatch.setattr(monitoring.psutil, "net_io_counters", traffic)
    result = execute(executor, "get_network_status")
    assert result.value == {
        "interfaces": [{"interface": 1, "link_up": True, "speed_mbps": 1000, "bytes_sent": 20, "bytes_received": 30}],
        "interfaces_limited": False, "internet_reachability": None,
    }
    assert "private-adapter" not in result.model_dump_json()
    traffic.side_effect = PermissionError("private adapter")
    partial = execute(executor, "get_network_status")
    assert partial.value["interfaces"][0]["bytes_received"] is None


def test_temperature_uses_only_identified_sensors_and_reports_partial_availability(monkeypatch, executor):
    monkeypatch.setattr(monitoring, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(monitoring.psutil, "sensors_temperatures", lambda: {
        "coretemp": [SimpleNamespace(current=value) for value in (49.0, 56.0, float("nan"), 255)],
        "acpitz": [SimpleNamespace(current=99.0)],
    }, raising=False)
    assert execute(executor, "get_hardware_temperatures").value == {
        "cpu": {"status": "available", "max_celsius": 56.0}, "gpu": {"status": "unsupported"},
    }
    assert execute(executor, "get_hardware_temperatures", component="gpu").status == "unsupported"


def test_windows_nvidia_temperature_releases_driver_and_skips_failed_devices(monkeypatch, executor):
    monkeypatch.setattr(monitoring, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(monitoring.psutil, "sensors_temperatures", lambda: {}, raising=False)
    driver = Mock()
    driver.nvmlInit_v2.return_value = 0

    def count(pointer):
        pointer._obj.value = 2
        return 0

    def temperature(handle, sensor, pointer):
        assert sensor == 0
        pointer._obj.value = 61
        return 0

    driver.nvmlDeviceGetCount_v2.side_effect = count
    driver.nvmlDeviceGetHandleByIndex_v2.side_effect = [1, 0]
    driver.nvmlDeviceGetTemperature.side_effect = temperature
    loader = Mock(return_value=driver)
    monkeypatch.setattr(monitoring.ctypes, "CDLL", loader)
    assert execute(executor, "get_hardware_temperatures", component="gpu").value == {
        "gpu": {"status": "available", "max_celsius": 61},
    }
    driver.nvmlShutdown.assert_called_once_with()
    loader.assert_called_once_with("nvml.dll", winmode=0x800)
    loader.side_effect = OSError("unavailable")
    assert execute(executor, "get_hardware_temperatures", component="gpu").status == "unsupported"


@pytest.mark.parametrize(("prompt", "voice", "calls", "reply"), [
    ("How long has my laptop been running? Check CPU usage too.", False,
     (ToolCall(name="get_system_uptime"), ToolCall(name="get_cpu_usage")), "Uptime is 100 seconds. CPU is at 20%."),
    ("मेरे लैपटॉप का तापमान कितना है?", True,
     (ToolCall(name="get_hardware_temperatures"),), "CPU का तापमान 55 डिग्री है।"),
    ("C drive mein kitni storage available hai?", True,
     (ToolCall(name="get_disk_usage", arguments={"drive": "C"}),), "C drive mein 40 bytes free hain."),
])
def test_multilingual_monitoring_uses_existing_read_only_tool_batch(monkeypatch, executor, prompt, voice, calls, reply):
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    monkeypatch.setattr(monitoring, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(monitoring, "time", lambda: 200)
    monkeypatch.setattr(monitoring.psutil, "boot_time", lambda: 100)
    monkeypatch.setattr(monitoring.psutil, "cpu_percent", lambda **_: 20)
    monkeypatch.setattr(monitoring.psutil, "cpu_count", lambda **_: 4)
    monkeypatch.setattr(monitoring.psutil, "net_if_stats", dict)
    monkeypatch.setattr(monitoring.psutil, "net_io_counters", lambda **_: {})
    monkeypatch.setattr(monitoring, "local_drives", lambda: {"C:\\"})
    monkeypatch.setattr(monitoring.psutil, "disk_usage", lambda _: SimpleNamespace(total=100, used=60, free=40))
    monkeypatch.setattr(monitoring.psutil, "sensors_temperatures", lambda: {
        "coretemp": [SimpleNamespace(current=55)],
    }, raising=False)
    monkeypatch.setattr(monitoring, "_nvidia_temperatures", lambda: [])
    provider, observer = Mock(), Mock()
    calls = tuple(call.model_copy(update={"id": call.name}) for call in calls)
    provider.generate.side_effect = [LLMResponse(tool_calls=calls), LLMResponse(text=reply)]
    router = IntentRouter(mode="observe", observer=observer)
    router.route = Mock(return_value=Decision((), frozenset({"system"}), False, "test"))
    agent = NeonAgent(provider, executor=executor, intent_router=router)
    assert agent.respond(prompt, voice_turn=voice).user_text == reply
    initial, continuation = [item.args[0] for item in provider.generate.call_args_list]
    assert "call the read tools directly in one batch" in initial.system_instruction
    assert {call.name for call in calls} <= {tool.name for tool in initial.tools}
    results = continuation.tool_exchanges[0].results
    assert [result.name for result in results] == [call.name for call in calls]
    assert all(result.ok for result in results)
    assert observer.call_args_list[0].args[0]["mode"] == "observe"
    assert observer.call_args_list[-1].args[0]["actual_groups"] == ["system"]
