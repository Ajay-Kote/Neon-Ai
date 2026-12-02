from unittest.mock import Mock, patch

import pytest
from pydantic import BaseModel

from neon.core.agent import DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION, RESTORE_PREVIOUS, NeonAgent
from neon.core.config import Settings
from neon.desktop.input.controls import InputTurn
from neon.intent.router import DEPENDENCIES, TOOL_CAPABILITIES, Decision, IntentRouter
from neon.intent.selection import select_tools
from neon.llm.base import LLMRequest, LLMResponse, Message, ToolCall, ToolDefinition
from neon.llm.router import LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments, create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from scripts.update_tool_inventory import load_inventory


class Arguments(BaseModel):
    numbers: list[int]


def register(registry, name, *, capabilities=frozenset({"system"}), schema=Arguments, **options):
    handler = Mock(return_value=None)
    registry.tool(
        name, "Synthetic test tool.", schema, category="synthetic",
        capabilities=capabilities, **options,
    )(handler)
    return handler


def names(definitions):
    return tuple(tool.name for tool in definitions)


def test_schema_cache_hits_and_visibility_invalidation_preserve_order():
    registry = ToolRegistry()
    with patch.object(Arguments, "model_json_schema", wraps=Arguments.model_json_schema) as generate:
        register(registry, "first")
        register(registry, "dormant", enabled=False)
        register(registry, "blocked", permission=PermissionLevel.BLOCKED)
        register(registry, "last")
        generate.assert_not_called()
        assert names(registry.definitions()) == ("first", "last")
        assert generate.call_count == 2
        assert names(registry.definitions()) == ("first", "last")
        assert generate.call_count == 2

        registry.set_enabled("first", False)
        assert names(registry.definitions()) == ("last",)
        registry.set_enabled("first", True)
        assert names(registry.definitions()) == ("first", "last")
        assert generate.call_count == 2

        registry.set_enabled("dormant", True)
        register(registry, "new")
        assert names(registry.definitions()) == ("first", "dormant", "last", "new")
        assert generate.call_count == 4
        handle = registry.get("dormant")
        registry.set_enabled("dormant", True)
        assert registry.get("dormant") is handle
        assert len(registry.definitions()) == 4
        assert generate.call_count == 4


def test_nested_schema_mutation_cannot_reach_cached_definition():
    registry = ToolRegistry()
    register(registry, "example")
    original, = registry.definitions()
    changed, = registry.definitions()
    changed.parameters["required"].append("forged")
    changed.parameters["properties"]["numbers"]["items"]["type"] = "string"
    assert registry.definitions() == (original,)
    assert original.parameters["required"] == ["numbers"]
    assert original.parameters["properties"]["numbers"]["items"]["type"] == "integer"


@pytest.mark.parametrize("mapping", [
    frozenset({"unknown"}), frozenset({"conversation"}), frozenset({"contextual"}),
    frozenset({"system", "misspelled"}), frozenset({1}), {"system"}, "system", None,
])
def test_invalid_capability_mapping_is_rejected_even_for_disabled_tools(mapping):
    registry = ToolRegistry()
    with pytest.raises(ValueError, match="invalid capability"):
        register(registry, "invalid", capabilities=mapping, enabled=False)
    assert registry.discover() == ()


def test_missing_capability_mapping_cannot_be_registered_or_enabled_as_visible():
    registry = ToolRegistry()
    with pytest.raises(ValueError, match="requires a capability"):
        register(registry, "missing", capabilities=frozenset())
    register(registry, "local_disabled", capabilities=frozenset(), enabled=False)
    register(registry, "local_blocked", capabilities=frozenset(), permission=PermissionLevel.BLOCKED)
    with pytest.raises(ValueError, match="requires a capability"):
        registry.set_enabled("local_disabled", True)
    assert not registry.get("local_disabled").enabled
    assert registry.definitions() == ()


@pytest.mark.parametrize("workflow", ["open_application", "manage_window", "desktop_plan", "restore_previous"])
def test_workflow_names_cannot_collide_with_registered_tools(workflow):
    with pytest.raises(ValueError, match="reserved for a workflow"):
        register(ToolRegistry(), workflow)


def test_multiple_mappings_select_once_and_uncertainty_retains_only_eligible_tools():
    registry = ToolRegistry()
    register(registry, "multi", capabilities=frozenset({"audio", "brightness"}))
    register(registry, "system_only")
    register(registry, "disabled", capabilities=frozenset(), enabled=False)
    register(registry, "blocked", capabilities=frozenset({"audio"}), permission=PermissionLevel.BLOCKED)
    tools = registry.definitions()
    for groups in ({"audio"}, {"brightness"}, {"audio", "brightness"}):
        decision = Decision((), frozenset(groups), False, "test")
        assert names(select_tools(tools, registry, decision)) == ("multi",)
    assert names(select_tools(tools, registry, Decision((), frozenset({"mouse"}), False, "test"))) == ()
    assert names(select_tools(tools, registry, Decision((), frozenset(), True, "test"))) == ("multi", "system_only")
    assert all({group, *dependencies} <= TOOL_CAPABILITIES for group, dependencies in DEPENDENCIES.items())


@pytest.mark.parametrize("mode", ["off", "observe", "active"])
def test_workflow_visibility_follows_registered_dependencies(mode, monkeypatch):
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    registry = create_tool_registry()
    registry.set_enabled("find_application", False)
    registry.set_enabled("list_open_windows", False)
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Done.")
    observer = Mock()
    router = IntentRouter(mode=mode, observer=observer)
    router.route = Mock(return_value=Decision((), frozenset({"applications"}), False, "test"))
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()), intent_router=router)
    agent.respond("Please consider the desktop request.")
    offered = names(provider.generate.call_args.args[0].tools)
    assert "launch_application" in offered
    assert "desktop_plan" in offered
    unavailable = {"find_application", "list_open_windows", "open_application", "manage_window", "restore_previous"}
    assert unavailable.isdisjoint(offered)
    if mode == "observe":
        record = observer.call_args.args[0]
        assert record["full_tool_count"] == record["offered_tool_count"] == 63
        assert 0 < record["selected_tool_count"] < record["offered_tool_count"]


def test_provider_mutation_cannot_affect_continuation_or_next_turn(monkeypatch):
    monkeypatch.setattr(InputTurn, "capture", lambda: InputTurn(None))
    registry = create_tool_registry()
    handler = register(registry, "synthetic_read", schema=NoArguments, permission=PermissionLevel.READ_ONLY)
    provider = Mock()
    seen = []

    def generate(request):
        seen.append([tool.model_dump(mode="json") for tool in request.tools])
        by_name = {tool.name: tool for tool in request.tools}
        by_name["launch_application"].parameters["required"].append("forged")
        by_name["desktop_plan"].parameters["$defs"]["DesktopAction"]["properties"].clear()
        if len(seen) == 1:
            return LLMResponse(tool_calls=(ToolCall(name="synthetic_read", id="read"),))
        return LLMResponse(text="Done.")

    provider.generate.side_effect = generate
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()))
    agent.respond("Please use the synthetic read.")
    agent.respond("Please consider another request.")
    assert len(seen) == 3
    assert seen[0] == seen[1] == seen[2]
    handler.assert_called_once_with()


@pytest.mark.parametrize("provider_name", ["gemini", "groq", "openrouter"])
def test_provider_serializes_cached_and_fresh_declarations_identically(provider_name):
    registry = create_tool_registry()
    workflows = OPEN_APPLICATION, MANAGE_WINDOW, DESKTOP_PLAN, RESTORE_PREVIOUS
    cached = registry.definitions()
    fresh = tuple(registry.get(tool.name).definition() for tool in cached)
    assert cached == fresh
    inventory = load_inventory()
    registered = {entry["definition"]["name"]: entry["definition"] for entry in inventory["registered"]}
    expected = tuple(ToolDefinition.model_validate(definition) for definition in (
        *(registered[name] for name in inventory["provider_order"]),
        *(entry["definition"] for entry in inventory["workflows"]),
    ))
    settings = Settings(
        LLM_PROVIDER=provider_name, GEMINI_API_KEY="mock-gemini-key", GEMINI_MODEL="gemini-test",
        GROQ_API_KEY="mock-groq-key", GROQ_FREE_TIER_CONFIRMED=True, GROQ_MODEL="qwen/qwen3.8-27b",
        OPENROUTER_API_KEY="mock-openrouter-key", OPENROUTER_MODEL="example/free-model:free",
    )
    provider = LLMRouter().create(settings)
    try:
        if provider_name == "openrouter":
            provider._endpoint = "mock-endpoint"

        def serialize(tools):
            request = LLMRequest(messages=(Message(role="user", text="Offline serialization."),),
                                 tools=tools)
            if provider_name == "gemini":
                _, config = provider._generation_inputs(request)
                return config.model_dump(mode="json")
            return provider._payload(request)

        assert (*cached, *workflows) == expected
        assert serialize((*cached, *workflows)) == serialize(expected)
    finally:
        provider.close()
