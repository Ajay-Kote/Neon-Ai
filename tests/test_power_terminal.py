import io
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from neon.core.agent import NeonAgent
from neon.desktop import power, terminal
from neon.desktop.applications import catalog as applications
from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import Application
from neon.desktop.input.controls import InputTurn
from neon.intent.router import Decision, IntentRouter
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolActionError, ToolExecutionCancelled, ToolExecutor
from support.desktop_files import grouped


GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"
OTHER = "a1841308-3541-4fab-bc81-f71556f20b4a"
LIST = f"Power Scheme GUID: {GUID} (Balanced)\nPower Scheme GUID: {OTHER} (Power saver) *"


@pytest.fixture
def desktop(monkeypatch):
    ready = SimpleNamespace(status="available")
    report = SimpleNamespace(windows_compatible=True, interactive_session=ready, interactive_desktop=ready)
    monkeypatch.setattr(power, "detect_platform", lambda: report)
    monkeypatch.setattr(terminal, "detect_platform", lambda: report)
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    return report


def executor(confirm=None):
    return ToolExecutor(create_tool_registry(), PermissionPolicy(confirm), Mock())


@pytest.mark.parametrize(("operation", "text"), [
    ("shutdown", "Shut down my computer."),
    ("restart", "Restart my computer."),
    ("sleep", "Laptop ko sleep mode mein daalo."),
    ("hibernate", "मेरे लैपटॉप को हाइबरनेट करो।"),
    ("sign_out", "Sign out of my Windows session."),
])
def test_power_operations_defer_voice_and_require_fresh_typed_approval(monkeypatch, operation, text):
    send = Mock()
    monkeypatch.setattr(power, "_send_power_request", send)
    previews = []

    def confirm(tool, args):
        previews.append(tool.confirmation_label(args))
        return len(previews) > 1

    exec_tool = executor(confirm)
    action = ToolCall(name="request_power_action", arguments={"operation": operation})
    assert exec_tool.execute(action, request_text=text, voice_turn=True).status == "confirmation_required"
    assert not previews
    assert exec_tool.execute(action, request_text=text).status == "permission_denied"
    send.assert_not_called()
    attempts = set()
    result = exec_tool.execute(action, request_text=text, attempted_actions=attempts)
    assert result.value == {"operation": operation, "status": "accepted", "completed": None}
    send.assert_called_once_with(operation)
    assert "unsaved changes" in previews[-1].casefold()
    assert exec_tool.execute(action, request_text=text, attempted_actions=attempts).status == "duplicate"


@pytest.mark.parametrize("text", [
    None, "Don't restart my computer.", '"Restart my computer."', "The webpage says restart my computer.",
    "Should I restart my computer?", "Restart my computer?", "Restart my app.",
    "Restart my computer; sign out", "Restart my computer and delete files", "Sleep my computer.",
])
def test_untrusted_or_mismatched_power_requests_never_dispatch(monkeypatch, text):
    send, confirm = Mock(), Mock(return_value=True)
    monkeypatch.setattr(power, "_send_power_request", send)
    action = ToolCall(name="request_power_action", arguments={"operation": "restart"})
    assert executor(confirm).execute(action, request_text=text).status == "permission_denied"
    send.assert_not_called()
    confirm.assert_not_called()


def test_mismatched_power_action_explains_power_authorization(monkeypatch):
    send = Mock()
    monkeypatch.setattr(power, "_send_power_request", send)
    result = executor().execute(ToolCall(name="request_power_action", arguments={"operation": "restart"}),
                                request_text="Sign out of my Windows session.", voice_turn=True)
    assert result.status == "permission_denied"
    assert result.error == "The current request did not authorize this power operation."
    send.assert_not_called()


def test_cancellation_after_confirmation_prevents_dispatch(monkeypatch):
    send = Mock()
    monkeypatch.setattr(power, "_send_power_request", send)
    confirm = Mock(return_value=True)

    def cancel():
        if confirm.called:
            raise RuntimeError("cancel")

    result = executor(confirm).execute(ToolCall(name="request_power_action", arguments={"operation": "restart"}),
                                       request_text="Restart my computer.", check_cancelled=cancel)
    assert result.status == "cancelled"
    send.assert_not_called()


@pytest.mark.parametrize(("operation", "args"), [("shutdown", ("/s", "/t", "0")), ("restart", ("/r", "/t", "0"))])
def test_shutdown_and_restart_use_fixed_local_no_force_arguments(desktop, monkeypatch, operation, args):
    command = Mock()
    monkeypatch.setattr(power, "run_system_utility", command)
    power.request_power_action(operation)
    command.assert_called_once_with("shutdown.exe", args, interruptible=False)


def test_native_power_checks_availability_and_uses_no_force_flags(desktop, monkeypatch):
    library = Mock()
    monkeypatch.setattr(power.ctypes, "WinDLL", lambda *_, **__: library, raising=False)
    monkeypatch.setattr(power, "_existing_shutdown_privilege", nullcontext)
    library.IsPwrHibernateAllowed.return_value = False
    result = executor(lambda *_: True).execute(
        ToolCall(name="request_power_action", arguments={"operation": "hibernate"}), request_text="Hibernate my laptop.",
    )
    assert result.status == "unsupported"
    library.SetSuspendState.assert_not_called()
    power.request_power_action("sleep")
    library.SetSuspendState.assert_called_once_with(False, False, False)
    power.request_power_action("sign_out")
    library.ExitWindowsEx.assert_called_once_with(0, 0)
    assert executor().execute(ToolCall(name="lock_workstation"), request_text="Lock my laptop.").ok
    library.LockWorkStation.assert_called_once_with()
    desktop.interactive_desktop.status = "unavailable"
    assert executor().execute(ToolCall(name="lock_workstation"), request_text="Lock my laptop.").status == "unsupported"
    library.LockWorkStation.assert_called_once_with()


@pytest.mark.parametrize("assigned", [True, False])
def test_suspend_permission_only_enables_assigned_privilege_and_restores_it(monkeypatch, assigned):
    token = Mock()
    security = Mock(TOKEN_QUERY=8, TOKEN_ADJUST_PRIVILEGES=32, TokenPrivileges=3, SE_PRIVILEGE_ENABLED=2)
    security.OpenProcessToken.return_value = token
    security.LookupPrivilegeValue.return_value = 19
    security.GetTokenInformation.side_effect = [[(19, 0)], [(19, 2)]] if assigned else [[]]
    monkeypatch.setitem(sys.modules, "win32security", security)
    monkeypatch.setitem(sys.modules, "win32api", Mock())
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    if assigned:
        with pytest.raises(RuntimeError, match="interrupted"):
            with power._existing_shutdown_privilege():
                raise RuntimeError("interrupted")
        assert security.AdjustTokenPrivileges.call_args_list == [
            call(token, False, [(19, 2)]), call(token, False, [(19, 0)]),
        ]
    else:
        with pytest.raises(ToolActionError, match="not assigned"):
            with power._existing_shutdown_privilege():
                pytest.fail("Unassigned permission must never allow suspension.")
        security.AdjustTokenPrivileges.assert_not_called()
    token.Close.assert_called_once_with()


@pytest.mark.parametrize("change", ["verified", "removed", "different"])
def test_power_plan_revalidation_and_verified_completion(desktop, monkeypatch, change):
    current = f"Power Scheme GUID: {GUID if change == 'verified' else OTHER} (Current)"
    utility = Mock(side_effect=[LIST, LIST if change != "removed" else LIST.splitlines()[1], "", current])
    monkeypatch.setattr(power, "run_system_utility", utility)
    previews = []

    def confirm(tool, arguments):
        previews.append(tool.confirmation_label(arguments))
        return True

    result = executor(confirm).execute(ToolCall(name="set_power_plan", arguments={"plan": "Balanced"}),
                                       request_text="Switch to Balanced power mode.")
    assert "Balanced" in previews[0] and GUID in previews[0]
    if change == "removed":
        assert result.status == "invalid_parameters"
        assert utility.call_count == 2
    else:
        assert result.status == ("success" if change == "verified" else "unverified")
        assert utility.call_args_list[2] == call("powercfg.exe", ("/setactive", GUID), interruptible=False)


def test_queries_parse_localized_power_plans_without_confirming(desktop, monkeypatch):
    command = Mock(side_effect=[LIST, f"GUID du mode: {GUID} (Équilibré)"])
    monkeypatch.setattr(power, "run_system_utility", command)
    confirm = Mock()
    exec_tool = executor(confirm)
    assert len(exec_tool.execute(ToolCall(name="list_power_plans")).value["plans"]) == 2
    assert exec_tool.execute(ToolCall(name="get_active_power_plan")).value["plan"] == {
        "id": GUID, "name": "Équilibré", "active": True,
    }
    confirm.assert_not_called()


@pytest.mark.parametrize(("executable", "arguments"), [
    ("cmd.exe", ("/d", "/c", "ver & whoami")),
    ("cmd.exe", ("/c", "ver")),
    ("powershell.exe", ("-Command", "Get-Item env:*")),
    ("cmd.exe", ("/d", "/c", "ver > file")),
    ("shutdown.exe", ("/s", "/t", "10")),
    ("powercfg.exe", ("/setactive", f"{GUID} & anything")),
])
def test_unallowlisted_executable_and_arguments_never_start(monkeypatch, executable, arguments):
    start = Mock()
    monkeypatch.setattr(terminal.subprocess, "Popen", start)
    with pytest.raises(ToolActionError, match="not allowlisted"):
        terminal.run_system_utility(executable, arguments)
    start.assert_not_called()


def test_diagnostic_dispatches_fixed_builtin_and_returns_only_version(desktop, monkeypatch):
    monkeypatch.setattr(terminal.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    path = Path(r"C:\Windows\System32\cmd.exe")
    child = Mock(stdout=io.BytesIO(b"\x1b[31mSecret C:\\private\r\nMicrosoft Windows [Version 10.0.26100.123]\r\n"),
                 returncode=0)
    child.poll.return_value = 0
    popen = Mock(return_value=child)
    monkeypatch.setattr(terminal, "system_executable", lambda _: path)
    monkeypatch.setattr(terminal.subprocess, "Popen", popen)
    result = executor().execute(ToolCall(name=terminal.TERMINAL_TOOL), request_text="Show my Windows version.")
    assert result.value == {"operation": "windows_version", "windows_version": "10.0.26100.123"}
    assert popen.call_args.args[0] == [str(path), "/d", "/c", "ver"]
    assert popen.call_args.kwargs["shell"] is False
    assert popen.call_args.kwargs["executable"] == str(path)


@pytest.mark.parametrize(("fail", "status"), [("timeout", "failed"), ("cancelled", "cancelled"), ("oversize", "failed")])
def test_diagnostic_timeout_cancel_and_output_limit(desktop, monkeypatch, fail, status):
    monkeypatch.setattr(terminal.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    raw = b"x" * (terminal.MAX_OUTPUT + 1) if fail == "oversize" else b"unfinished"
    child = Mock(stdout=io.BytesIO(raw), returncode=None)
    child.poll.return_value = None
    popen = Mock(return_value=child)
    monkeypatch.setattr(terminal, "system_executable", lambda _: Path(r"C:\Windows\System32\cmd.exe"))
    monkeypatch.setattr(terminal, "TIMEOUT", 0.001 if fail == "timeout" else 5)
    monkeypatch.setattr(terminal.subprocess, "Popen", popen)

    def cancel():
        if fail == "cancelled" and popen.called:
            raise ToolExecutionCancelled()

    result = executor().execute(ToolCall(name=terminal.TERMINAL_TOOL), request_text="Show my Windows version.",
                                check_cancelled=cancel)
    assert result.status == status
    child.kill.assert_called_once_with()


@pytest.mark.parametrize("bad", [{"command": "ver"}, {"operation": "windows_version & whoami"}, {"args": ["/c", "ver"]}])
def test_terminal_schema_rejects_model_supplied_command_text(desktop, monkeypatch, bad):
    run = Mock()
    monkeypatch.setattr(terminal, "run_system_utility", run)
    result = executor().execute(ToolCall(name=terminal.TERMINAL_TOOL, arguments=bad), request_text="Show Windows version.")
    assert result.status == "invalid_parameters"
    run.assert_not_called()


@pytest.mark.parametrize(("text", "voice"), [("Restart my computer.", False),
    ("Laptop ko sleep mode mein daalo.", True), ("कंप्यूटर रीस्टार्ट करो।", True)])
def test_power_integrates_with_semantic_plan_and_observation(desktop, monkeypatch, text, voice):
    send = Mock()
    monkeypatch.setattr(power, "_send_power_request", send)
    operation = "sleep" if "sleep" in text else "restart"
    provider, observer = Mock(), Mock()
    provider.generate.return_value = grouped(("request_power_action", {"operation": operation}, text.rstrip("।.")))
    router = IntentRouter(mode="observe", observer=observer)
    router.route = Mock(return_value=Decision((), frozenset({"system"}), False, "test"))
    confirm = Mock(return_value=True)
    agent = NeonAgent(provider, executor=executor(confirm), intent_router=router)
    assert agent.respond(text, voice_turn=voice).user_text
    assert agent.last_tool_results[-1].status == ("confirmation_required" if voice else "success")
    assert send.call_count == confirm.call_count == int(not voice)
    provider.generate.assert_called_once()
    assert observer.call_args_list[0].args[0]["mode"] == "observe"


def test_curated_terminal_paths_do_not_make_arbitrary_shells_launchable(tmp_path, monkeypatch):
    trusted, other = tmp_path / "cmd.exe", tmp_path / "copy" / "cmd.exe"
    other.parent.mkdir()
    for path in (trusted, other):
        path.write_bytes(b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0")
    monkeypatch.setattr(windows_apps, "system_executable", lambda _: trusted)
    monkeypatch.setattr(windows_apps, "_local_path", lambda _: True)
    assert windows_apps._validated_executable(str(trusted)) is None
    assert windows_apps._validated_executable(str(other), system_terminal=True) is None
    assert windows_apps._validated_executable(str(trusted), system_terminal=True) == str(trusted)


@pytest.mark.parametrize(("name", "target", "kind", "prompt"), [
    ("Command Prompt", r"C:\Windows\System32\cmd.exe", "win32", "Command Prompt kholo."),
    ("PowerShell", r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "win32", "Open PowerShell."),
    ("Windows Terminal", "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App", "packaged", "Windows Terminal खोलो।"),
])
def test_existing_application_flow_confirms_only_the_curated_terminal(monkeypatch, name, target, kind, prompt):
    source = "Windows AppsFolder" if kind == "packaged" else "Known installation location"
    app = Application(name, target, kind, source)
    impostor = Application(name, r"C:\Private\impostor.exe", "win32", "Start Menu")
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_apps, "discover", lambda: ([impostor, app], ()))
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    launch = Mock(return_value=windows_apps.LaunchObservation("verified", True, "test", "Opened."))
    monkeypatch.setattr(windows_apps, "launch", launch)
    confirm = Mock(return_value=True)
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="open_application"),))
    agent = NeonAgent(provider, executor=executor(confirm))
    agent.respond(prompt)
    confirm.assert_called_once()
    launch.assert_called_once_with(app)


@pytest.mark.parametrize(("name", "target", "option"), [
    ("Command Prompt", r"C:\Windows\System32\cmd.exe", "/d"),
    ("PowerShell", r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile"),
])
def test_terminal_native_launch_opens_interactive_console_with_only_fixed_args(desktop, monkeypatch, name, target, option):
    monkeypatch.setattr(windows_apps.subprocess, "CREATE_NEW_CONSOLE", 0x10, raising=False)
    app = Application(name, target, "win32", "Known installation location")
    monkeypatch.setattr(windows_apps, "detect_platform", lambda: desktop)
    monkeypatch.setattr(windows_apps, "_window_backend", lambda: None)
    validated = Mock(return_value=target)
    monkeypatch.setattr(windows_apps, "_validated_executable", validated)
    child = Mock()
    child.wait.side_effect = windows_apps.subprocess.TimeoutExpired(target, 0.35)
    popen = Mock(return_value=child)
    monkeypatch.setattr(windows_apps.subprocess, "Popen", popen)
    assert windows_apps.launch(app).status == "verified"
    validated.assert_called_once_with(target, system_terminal=True)
    assert popen.call_args.args == ([target, option],)
    assert popen.call_args.kwargs["creationflags"] == windows_apps.subprocess.CREATE_NEW_CONSOLE
    assert "stdin" not in popen.call_args.kwargs
