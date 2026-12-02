import json
from unittest.mock import Mock

import pytest
from pydantic import BaseModel

from neon.core.agent import MAX_TOOL_ROUNDS, NeonAgent
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.tools.registry import ToolRegistry


class Arguments(BaseModel):
    number: int


def register(registry, name="double", permission=PermissionLevel.READ_ONLY, enabled=True):
    handler = Mock(side_effect=lambda number: number * 2)
    registry.tool(
        name, "Double a number", Arguments, category="math",
        capabilities=frozenset({"system"}), permission=permission, enabled=enabled
    )(handler)
    return handler


def test_registry_discovers_and_disables_tools():
    registry = ToolRegistry()
    register(registry)
    with pytest.raises(ValueError, match="already registered"):
        register(registry)
    assert registry.discover()[0].category == "math"
    assert registry.definitions()[0].parameters["properties"]["number"]["type"] == "integer"
    registry.set_enabled("double", False)
    assert registry.definitions() == ()
    assert not registry.get("double").enabled


def test_executor_rejects_invalid_calls_and_records_safe_events(tmp_path):
    registry = ToolRegistry()
    handler = register(registry)
    disabled = register(registry, "disabled", enabled=False)
    blocked = register(registry, "blocked", PermissionLevel.BLOCKED)
    sensitive = register(registry, "confirm", PermissionLevel.CONFIRM)
    path = tmp_path / "tool-executions.jsonl"
    executor = ToolExecutor(registry, PermissionPolicy(), JsonlToolAudit(path))

    for name, args in [
        ("sensitive-unknown-name", {"number": 1}),
        ("disabled", {"number": 1}),
        ("blocked", {"number": 1}),
        ("confirm", {"number": 1}),
        ("double", {"number": "private-value"}),
        ("double", {"number": 1, "extra": "private-value"}),
    ]:
        assert not executor.execute(ToolCall(name=name, arguments=args)).ok

    for skipped in (handler, disabled, blocked, sensitive):
        skipped.assert_not_called()
    assert executor.execute(ToolCall(name="double", arguments={"number": 42})).value == 84
    handler.side_effect = RuntimeError("private exception")
    assert executor.execute(ToolCall(name="double", arguments={"number": 42})).error == "Tool execution failed."
    log = path.read_text(encoding="utf-8")
    assert all(secret not in log for secret in ("private", "sensitive-unknown-name", '"number"'))
    assert [json.loads(line)["outcome"] for line in log.splitlines()] == [
        "unknown", "disabled", "denied", "denied", "invalid_arguments", "invalid_arguments",
        "started", "succeeded", "started", "failed",
    ]


def test_confirmed_tool_receives_validated_arguments():
    registry = ToolRegistry()
    handler = register(registry, permission=PermissionLevel.CONFIRM)
    confirm = Mock(return_value=True)
    executor = ToolExecutor(registry, PermissionPolicy(confirm), Mock())
    result = executor.execute(ToolCall(name="double", arguments={"number": 3}))
    assert confirm.call_args.args == (registry.get("double"), Arguments(number=3))
    handler.assert_called_once_with(number=3)
    assert result.value == 6


def test_unavailable_audit_blocks_handler(tmp_path):
    registry = ToolRegistry()
    handler = register(registry)
    directory = tmp_path / "unavailable"
    directory.mkdir()
    executor = ToolExecutor(registry, PermissionPolicy(), JsonlToolAudit(directory))
    with pytest.raises(ProviderError, match="Could not write the tool execution log"):
        executor.execute(ToolCall(name="double", arguments={"number": 3}))
    handler.assert_not_called()


def test_agent_returns_multiple_tool_results_then_final_text():
    registry = ToolRegistry()
    register(registry)
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(
            ToolCall(name="double", arguments={"number": 3}, id="a"),
            ToolCall(name="double", arguments={"number": 7}, id="b"),
        )),
        LLMResponse(text="The answers are 6 and 14."),
        LLMResponse(text="Yes."),
    ]
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()))
    assert agent.respond("Double 3 and 7").text == "The answers are 6 and 14."
    continuation = provider.generate.call_args.args[0]
    assert continuation.tools[0].name == "double"
    assert [(result.id, result.value) for result in continuation.tool_exchanges[0].results] == [
        ("a", 6), ("b", 14)
    ]
    agent.respond("Are you sure?")
    assert provider.generate.call_args.args[0].tool_exchanges == ()


def test_agent_bounds_tool_rounds_and_rejects_calls_in_final_round():
    registry = ToolRegistry()
    handler = register(registry)
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="double", arguments={"number": 3}),
    ))
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()))
    with pytest.raises(ProviderError, match="Tool call limit"):
        agent.respond("Double 3")
    assert provider.generate.call_count == MAX_TOOL_ROUNDS + 1
    assert not provider.generate.call_args.args[0].allow_tool_calls
    assert handler.call_count == MAX_TOOL_ROUNDS


def test_agent_rejects_duplicate_call_ids_before_executing_batch():
    registry = ToolRegistry()
    handler = register(registry)
    call = ToolCall(name="double", arguments={"number": 3}, id="duplicate")
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(call, call))
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()))
    with pytest.raises(ProviderError, match="duplicate tool call IDs"):
        agent.respond("Double 3")
    handler.assert_not_called()
