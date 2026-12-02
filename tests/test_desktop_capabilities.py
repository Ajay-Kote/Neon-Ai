import ctypes
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop import platform
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments, create_tool_registry
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.voice.errors import RecordingCancelled

NAME = "get_desktop_capabilities"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(platform, "sys", SimpleNamespace(
        platform="win32", getwindowsversion=lambda: SimpleNamespace(build=26100),
    ))
    monkeypatch.setattr(platform, "find_spec", Mock(return_value=None))
    open_desktop = Mock(return_value=123)
    close_desktop = Mock(return_value=True)
    monkeypatch.setattr(platform, "_desktop_apis", lambda: (open_desktop, close_desktop))

    state = ctypes.c_int()

    def query(server, session, information, buffer, size):
        assert (server, session, information) == (None, 0xFFFFFFFF, 8)
        buffer._obj.value = ctypes.addressof(state)
        size._obj.value = ctypes.sizeof(state)
        return True

    free = Mock()
    monkeypatch.setattr(platform, "_session_apis", lambda: (query, free))
    return open_desktop, close_desktop, state, free


def test_windows_probe_and_missing_optional_dependency(windows):
    open_desktop, close_desktop, _, free = windows
    result = ToolExecutor(create_tool_registry(), PermissionPolicy(), Mock()).execute(ToolCall(name=NAME, id="probe"))
    assert result.ok and result.status == "success" and result.id == "probe"
    assert result.duration_ms >= 0
    report = result.value
    assert report["verification"] == "verified"
    host = report["platform"]
    assert host["windows_compatible"] and host["windows_build"] == 26100
    assert host["interactive_desktop"]["status"] == host["interactive_session"]["status"] == "available"
    assert host["optional_dependencies"]["win32api"]["status"] == "unavailable"
    assert report["capabilities"]["capability_detection"]["status"] == "implemented_available"
    assert report["capabilities"]["application_management"]["status"] == "unverified"
    open_desktop.assert_called_once_with(0, False, 1)
    close_desktop.assert_called_once_with(123)
    free.assert_called_once()


def test_inactive_session_distinguished_from_input_desktop_handle(windows):
    windows[2].value = 4
    report = platform.detect_platform()
    assert report.interactive_session.status == "unavailable"
    assert report.interactive_desktop.status == "available"


def test_present_optional_dependency_cannot_make_missing_api_operational(windows, monkeypatch):
    monkeypatch.setattr(platform, "_desktop_apis", Mock(side_effect=OSError))
    monkeypatch.setattr(platform, "find_spec", Mock(return_value=object()))
    report = create_tool_registry().get(NAME).handler()
    assert report["platform"]["optional_dependencies"]["win32api"]["status"] == "available"
    assert report["platform"]["native_apis"]["user32"]["status"] == "unavailable"
    assert report["capabilities"]["capability_detection"]["status"] == "unverified"
    assert report["capabilities"]["audio_control"]["status"] == "unverified"
    assert report["capabilities"]["display_control"]["status"] == "unverified"
    assert report["verification"] == "partial"


def test_inaccessible_desktop_does_not_invalidate_report(windows):
    open_desktop, close_desktop, _, _ = windows
    open_desktop.return_value = None
    report = create_tool_registry().get(NAME).handler()
    assert report["platform"]["interactive_desktop"]["status"] == "unavailable"
    assert report["capabilities"]["capability_detection"]["status"] == "implemented_available"
    close_desktop.assert_not_called()


def test_unsupported_platform_has_structured_diagnostics(monkeypatch):
    monkeypatch.setattr(platform, "sys", SimpleNamespace(platform="linux"))
    native = Mock()
    monkeypatch.setattr(platform, "_desktop_apis", native)
    audit = Mock()
    result = ToolExecutor(create_tool_registry(), PermissionPolicy(), audit).execute(ToolCall(name=NAME))
    assert not result.ok and result.status == "unsupported"
    assert result.provider_payload()["details"]["platform"]["operating_system"] == "linux"
    assert result.value["capabilities"]["capability_detection"]["status"] == "implemented_unavailable"
    assert [call.args[1] for call in audit.call_args_list] == ["started", "unsupported"]
    native.assert_not_called()


def test_registry_schema_and_invalid_parameters(windows):
    registry = create_tool_registry()
    tool = registry.get(NAME)
    assert tool.permission is PermissionLevel.READ_ONLY
    schema = tool.definition().parameters
    assert schema["type"] == "object" and schema["properties"] == {} and not schema["additionalProperties"]
    audit = Mock()
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    result = executor.execute(ToolCall(name=NAME, arguments={"target": "example"}))
    assert not result.ok and result.status == "invalid_parameters"
    audit.assert_called_once_with(NAME, "invalid_arguments")
    windows[0].assert_not_called()


def test_unexpected_failure_is_redacted(windows):
    windows[0].side_effect = RuntimeError("private native context")
    audit = Mock()
    result = ToolExecutor(create_tool_registry(), PermissionPolicy(), audit).execute(ToolCall(name=NAME))
    assert not result.ok and result.status == "failed"
    assert result.error == "Tool execution failed."
    assert [call.args[1] for call in audit.call_args_list] == ["started", "failed"]


@pytest.mark.parametrize(("voice_turn", "prompt"), [
    (False, "What desktop capabilities do you have?"),
    (True, "NEON, tum mere laptop mein kya control kar sakti ho?"),
])
def test_agent_uses_same_tool_and_audit_for_typed_and_voice(windows, tmp_path, voice_turn, prompt):
    path = tmp_path / "tools.jsonl"
    confirm = Mock()
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(confirm), JsonlToolAudit(path))
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name=NAME, id="probe"),)),
        LLMResponse(text="Desktop capability detection is available."),
    ]
    agent = NeonAgent(provider, executor=executor)
    assert agent.respond(prompt, voice_turn=voice_turn, recover_tool_results=voice_turn).text
    first, continuation = [call.args[0] for call in provider.generate.call_args_list]
    assert NAME in {tool.name for tool in first.tools}
    assert continuation.tool_exchanges[0].results[0].value["platform"]["windows_compatible"]
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [event["outcome"] for event in events] == ["started", "succeeded"]
    assert events[0]["execution_id"] == events[1]["execution_id"]
    assert all(not {"arguments", "value", "platform"}.intersection(event) for event in events)
    confirm.assert_not_called()


def test_permission_confirmation_and_deduplication_for_future_desktop_actions():
    registry = create_tool_registry()
    handler = Mock(return_value={"verification": "verified"})
    registry.tool("mock_action", "Mock action.", NoArguments, category="desktop",
                  capabilities=frozenset({"system"}))(handler)
    registry.tool("blocked_action", "Blocked.", NoArguments, category="desktop", capabilities=frozenset({"system"}),
                  permission=PermissionLevel.BLOCKED)(handler)
    executor = ToolExecutor(registry, PermissionPolicy(), Mock())
    call = ToolCall(name="mock_action")
    assert executor.execute(call).status == "confirmation_required"
    assert executor.execute(ToolCall(name="blocked_action")).status == "permission_denied"
    assert "blocked_action" not in {tool.name for tool in registry.definitions()}
    confirm = Mock(side_effect=(False, True))
    executor = ToolExecutor(registry, PermissionPolicy(confirm), Mock())
    attempts = set()
    assert executor.execute(call, attempted_actions=attempts).status == "permission_denied"
    assert executor.execute(call, attempted_actions=attempts).status == "success"
    assert executor.execute(call, attempted_actions=attempts).status == "duplicate"
    assert confirm.call_count == 2
    handler.assert_called_once_with()


def test_cancellation_after_confirmation_prevents_execution_and_is_audited():
    registry = create_tool_registry()
    handler = Mock()
    registry.tool("mock_action", "Mock action.", NoArguments, category="desktop",
                  capabilities=frozenset({"system"}))(handler)
    confirm = Mock(return_value=True)
    check = Mock(side_effect=(None, RecordingCancelled()))
    audit = Mock()
    executor = ToolExecutor(registry, PermissionPolicy(confirm), audit)
    attempts = set()
    result = executor.execute(ToolCall(name="mock_action"), check_cancelled=check, attempted_actions=attempts)
    assert result.status == "cancelled" and not result.ok
    assert not attempts
    confirm.assert_called_once()
    handler.assert_not_called()
    audit.assert_called_once_with("mock_action", "cancelled")


def test_cancellation_during_typed_confirmation_ends_turn_before_continuation():
    registry = create_tool_registry()
    handler = Mock()
    registry.tool("mock_action", "Mock action.", NoArguments, category="desktop",
                  capabilities=frozenset({"system"}))(handler)
    cancelled = False

    def confirm(tool, arguments):
        nonlocal cancelled
        cancelled = True
        return True

    def check_cancelled():
        if cancelled:
            raise RecordingCancelled()

    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="mock_action"),))
    audit = Mock()
    executor = ToolExecutor(registry, PermissionPolicy(confirm), audit)
    agent = NeonAgent(provider, executor=executor)
    with pytest.raises(RecordingCancelled):
        agent.respond("Perform the mock action.", check_cancelled=check_cancelled)
    provider.generate.assert_called_once()
    handler.assert_not_called()
    assert audit.call_args.args == ("mock_action", "cancelled")
