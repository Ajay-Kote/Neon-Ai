from contextvars import ContextVar
from dataclasses import replace
from unittest.mock import Mock, call

import pytest
from pydantic import BaseModel

from neon.desktop.input.controls import active_input
from neon.llm.base import ToolCall
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolAuditError, ToolExecutionCancelled, ToolExecutor
from neon.tools.registry import ToolRegistry
from scripts.update_tool_inventory import build_inventory, load_inventory


class Arguments(BaseModel):
    values: list[int]


ACTION = ToolCall(name="example", arguments={"values": [1]})


def test_static_confirmation_never_reads_terminal_on_voice_turn():
    confirm = Mock(return_value=True)
    executor, handler, _ = setup(level=PermissionLevel.CONFIRM, required=False, confirm=confirm)
    assert executor.execute(ACTION, voice_turn=True).status == "confirmation_required"
    confirm.assert_not_called()
    handler.assert_not_called()
    assert executor.execute(ACTION).ok
    confirm.assert_called_once()
    handler.assert_called_once_with(values=[1])


def setup(*, level=PermissionLevel.READ_ONLY, required=True, authorize=None, confirm=None, enabled=True):
    registry = ToolRegistry()
    handler, audit = Mock(return_value=None), Mock()
    registry.tool(
        "example", "Execute a synthetic action.", Arguments, category="synthetic", capabilities=frozenset({"system"}),
        permission=level, requires_request_evidence=required, request_permission=authorize, enabled=enabled,
    )(handler)
    return ToolExecutor(registry, PermissionPolicy(confirm), audit), handler, audit


def test_static_block_cannot_be_overridden_by_a_callback_or_policy():
    authorize = Mock(return_value=(PermissionLevel.READ_ONLY, None))
    confirm = Mock(return_value=True)
    executor, handler, audit = setup(level=PermissionLevel.BLOCKED, authorize=authorize, confirm=confirm)
    assert executor.execute(ACTION, request_text="Run the example.").status == "permission_denied"
    assert not PermissionPolicy(confirm).allows(
        executor.registry.get(ACTION.name), Arguments(values=[1]), level=PermissionLevel.READ_ONLY,
    )
    authorize.assert_not_called()
    confirm.assert_not_called()
    handler.assert_not_called()
    audit.assert_called_once_with("example", "denied")


@pytest.mark.parametrize("evidence", [None, "", " \t", 42])
def test_read_only_tool_with_callback_requires_request_evidence(evidence):
    authorize = Mock(return_value=(PermissionLevel.READ_ONLY, None))
    executor, handler, audit = setup(required=False, authorize=authorize)
    assert executor.execute(ACTION, request_text=evidence).status == "permission_denied"
    authorize.assert_not_called()
    handler.assert_not_called()
    audit.assert_called_once_with("example", "denied")
    assert executor.execute(ACTION, request_text="Run the example.").ok
    authorize.assert_called_once_with(Arguments(values=[1]), "Run the example.", False)
    handler.assert_called_once_with(values=[1])


@pytest.mark.parametrize("authorize", [
    None, False, Mock(side_effect=RuntimeError("private failure")), Mock(return_value=None),
    Mock(return_value=("read_only", None)), Mock(return_value=(PermissionLevel.READ_ONLY, 42)),
    Mock(return_value=(PermissionLevel.BLOCKED, None)),
])
def test_missing_failing_and_invalid_required_callbacks_deny(authorize):
    confirm = Mock(return_value=True)
    executor, handler, audit = setup(authorize=authorize, confirm=confirm)
    result = executor.execute(ACTION, request_text="Run the example.")
    assert result.status == "permission_denied"
    assert "private" not in result.error
    handler.assert_not_called()
    confirm.assert_not_called()
    audit.assert_called_once_with("example", "denied")


@pytest.mark.parametrize("context", [{"semantic_intent": None}, {"semantic_intent": "yes"}, {"voice_turn": None}])
def test_malformed_authorization_context_is_denied(context):
    authorize = Mock(return_value=(PermissionLevel.READ_ONLY, None))
    executor, handler, audit = setup(authorize=authorize)
    assert executor.execute(ACTION, request_text="Run the example.", **context).status == "permission_denied"
    authorize.assert_not_called()
    handler.assert_not_called()
    audit.assert_called_once_with("example", "denied")


@pytest.mark.parametrize("turn", [None, object()])
def test_input_tools_require_valid_plan_context(turn):
    tool = create_tool_registry().get("read_clipboard")
    handler = Mock()
    registry = ToolRegistry()
    registry.register(replace(tool, handler=handler))
    token = active_input.set(turn)
    try:
        result = ToolExecutor(registry, PermissionPolicy(), Mock()).execute(
            ToolCall(name=tool.name), request_text="Read my clipboard", semantic_intent=True,
        )
    finally:
        active_input.reset(token)
    assert result.status == "permission_denied"
    handler.assert_not_called()


def test_unknown_and_disabled_tools_never_request_authorization():
    authorize = Mock(return_value=(PermissionLevel.READ_ONLY, None))
    confirm = Mock(return_value=True)
    executor, handler, audit = setup(authorize=authorize, confirm=confirm, enabled=False)
    assert not executor.execute(ACTION.model_copy(update={"name": "unknown"})).ok
    assert not executor.execute(ACTION, request_text="Run the example.").ok
    assert audit.call_args_list == [call(None, "unknown"), call("example", "disabled")]
    authorize.assert_not_called()
    confirm.assert_not_called()
    handler.assert_not_called()


@pytest.mark.parametrize("decision", [False, "yes", RuntimeError("private failure")])
def test_deferred_voice_and_rejected_typed_confirmation_never_dispatch(decision):
    authorize = Mock(return_value=(PermissionLevel.LOW_RISK, "example target"))
    confirm = Mock(side_effect=[decision, True])
    executor, handler, audit = setup(level=PermissionLevel.CONFIRM, authorize=authorize, confirm=confirm)
    evidence = {"request_text": "Run the example.", "attempted_actions": set()}
    assert executor.execute(ACTION, voice_turn=True, **evidence).status == "confirmation_required"
    confirm.assert_not_called()
    handler.assert_not_called()
    assert executor.execute(ACTION, **evidence).status == "permission_denied"
    handler.assert_not_called()
    assert audit.call_args_list == [call("example", "denied")] * 2
    assert executor.execute(ACTION, **evidence).ok
    assert authorize.call_count == 3
    assert confirm.call_count == 2
    handler.assert_called_once_with(values=[1])


@pytest.mark.parametrize("stage", ["authorize", "confirm"])
def test_callbacks_cannot_change_bound_arguments(stage):
    def authorize(arguments, *_):
        if stage == "authorize":
            arguments.values.append(2)
        return PermissionLevel.CONFIRM, None

    def confirm(_, arguments):
        arguments.values.append(2)
        return True

    executor, handler, audit = setup(authorize=authorize, confirm=confirm)
    assert executor.execute(ACTION, request_text="Run the example.").status == "permission_denied"
    handler.assert_not_called()
    audit.assert_called_once_with("example", "denied")


def test_nested_deferred_authorization_does_not_replace_outer_prepared_state():
    prepared = ContextVar("prepared_test_action", default=None)

    def authorize(arguments, *_):
        prepared.set(tuple(arguments.values))
        return PermissionLevel.CONFIRM, None

    def confirm(*_):
        nested = ACTION.model_copy(update={"arguments": {"values": [2]}})
        assert executor.execute(nested, request_text="Run the other example.",
                                voice_turn=True).status == "confirmation_required"
        return True

    executor, handler, audit = setup(authorize=authorize, confirm=confirm)
    handler.side_effect = lambda values: list(prepared.get())
    assert executor.execute(ACTION, request_text="Run the example.").value == [1]
    assert prepared.get() is None
    handler.assert_called_once_with(values=[1])
    assert audit.call_args_list == [call("example", "denied"), call("example", "started"), call("example", "succeeded")]


def test_cancellation_from_authorizer_never_dispatches_or_claims_action():
    authorize = Mock(side_effect=ToolExecutionCancelled)
    executor, handler, audit = setup(level=PermissionLevel.LOW_RISK, authorize=authorize)
    attempts = set()
    assert executor.execute(ACTION, request_text="Run the example.",
                            attempted_actions=attempts).status == "cancelled"
    assert not attempts
    handler.assert_not_called()
    audit.assert_called_once_with("example", "cancelled")


@pytest.mark.parametrize("cancelled", [False, True])
def test_audit_failure_after_handler_preserves_outcome_and_prevents_replay(cancelled):
    authorize = Mock(return_value=(PermissionLevel.LOW_RISK, None))
    executor, handler, audit = setup(level=PermissionLevel.LOW_RISK, authorize=authorize)
    if cancelled:
        handler.side_effect = ToolExecutionCancelled({"completed": 1})
    evidence = {"request_text": "Run the example.", "attempted_actions": set()}
    audit.side_effect = [None, OSError("audit failed"), None]
    with pytest.raises(ToolAuditError) as error:
        executor.execute(ACTION, **evidence)
    assert error.value.result.status == ("cancelled" if cancelled else "success")
    assert executor.execute(ACTION, **evidence).status == "duplicate"
    handler.assert_called_once_with(values=[1])


def test_availability_change_while_confirming_prevents_dispatch():
    def confirm(*_):
        executor.registry.set_enabled(ACTION.name, False)
        return True

    authorize = Mock(return_value=(PermissionLevel.CONFIRM, None))
    executor, handler, _ = setup(authorize=authorize, confirm=confirm)
    assert executor.execute(ACTION, request_text="Run the example.").status == "permission_denied"
    handler.assert_not_called()


INVENTORY = [
    pytest.param(
        tool["definition"]["name"], PermissionLevel(tool["permission"]),
        tool["authorization"]["requires_request_evidence"], id=tool["definition"]["name"],
    )
    for tool in load_inventory()["registered"]
    if tool["enabled"] and tool["permission"] != PermissionLevel.BLOCKED.value
]
EXAMPLE_ARGUMENTS = {
    "request_power_action": {"operation": "sleep"},
    "set_power_plan": {"plan": "Balanced"},
    "find_application": {"query": "Calculator"},
    "launch_application": {"app_id": "app_" + "0" * 32},
    **{name: {"window_id": "win_" + "0" * 32}
       for name in ("focus_window", "minimize_window", "maximize_window", "restore_window", "close_window")},
    "set_volume": {"percent": 40},
    "set_brightness": {"percent": 50},
    "adjust_volume": {"direction": "increase"},
    "adjust_brightness": {"direction": "decrease"},
    "create_file": {"location": "desktop", "name": "sample.txt"},
    "create_folder": {"location": "desktop", "name": "sample"},
    "copy_item": {"location": "desktop"},
    "move_item": {"location": "desktop"},
    "rename_item": {"new_name": "renamed.txt"},
    "move_cursor": {"x": 10, "y": 10},
    "drag_mouse": {"x": 10, "y": 10, "end_x": 20, "end_y": 20},
    "scroll_mouse": {"direction": "up"},
    "enter_calculation": {"expression": "1+2"},
    "press_key": {"key": "enter"},
    "keyboard_shortcut": {"shortcut": "copy"},
    "set_clipboard": {"text": "sample"},
}


def test_permission_inventory_covers_all_registered_tools():
    assert build_inventory() == load_inventory(), (
        "Tool inventory drifted. See README.md before updating the inventory baseline."
    )


@pytest.mark.parametrize(("name", "level", "guarded"), INVENTORY)
def test_registered_tool_dispatch_contract(name, level, guarded):
    tool = create_tool_registry().get(name)
    assert tool.permission is level
    assert tool.requires_request_evidence is guarded
    assert callable(tool.request_permission) is guarded
    assert tool.enabled
    registry = ToolRegistry()
    handler = Mock(return_value=None)
    authorize = Mock(return_value=(level, None)) if guarded else None
    registry.register(replace(tool, handler=handler, request_permission=authorize))
    confirm = Mock(return_value=True)
    executor = ToolExecutor(registry, PermissionPolicy(confirm), Mock())
    action = ToolCall(name=name, arguments=EXAMPLE_ARGUMENTS.get(name, {}))
    invalid = action.model_copy(update={"arguments": {**action.arguments, "unexpected_argument": True}})
    for voice in (False, True):
        context = {"voice_turn": voice, "request_text": "Explicit example request." if guarded else None}
        assert executor.execute(invalid, **context).status == "invalid_parameters"
        cancelled = Mock(side_effect=ToolExecutionCancelled)
        assert executor.execute(action, check_cancelled=cancelled, **context).status == "cancelled"
        if guarded:
            assert executor.execute(action, voice_turn=voice).status == "permission_denied"
            authorize.assert_not_called()
        handler.assert_not_called()
        confirm.assert_not_called()

        attempts = set()
        result = executor.execute(action, attempted_actions=attempts, **context)
        if voice and level is PermissionLevel.CONFIRM:
            assert result.status == "confirmation_required"
            assert not attempts
            handler.assert_not_called()
            confirm.assert_not_called()
        else:
            assert result.ok
            handler.assert_called_once()
            assert confirm.call_count == (1 if level is PermissionLevel.CONFIRM else 0)
            if level is not PermissionLevel.READ_ONLY:
                assert executor.execute(action, attempted_actions=attempts, **context).status == "duplicate"
                handler.assert_called_once()
        if guarded:
            authorize.assert_called_once()
            authorize.reset_mock()
        handler.reset_mock()
        confirm.reset_mock()
