"""Regression tests for local classification, selection and authorization."""

import json
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.intent.assets import DEFAULT_MODEL_DIR, MODEL, TOKENIZER
from neon.intent.examples import EXAMPLES
from neon.intent.router import ACTION_EVIDENCE, IntentRouter
from neon.llm.base import LLMResponse, ToolCall, ToolResult
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from support.desktop_windows import service


def scores(**values):
    return {label: values.get(label, 0.1) for label in EXAMPLES}


def intent(*rows, mode="active", observer=None):
    router = IntentRouter(mode=mode, observer=observer)
    router.scores = Mock(return_value=(rows, None))
    return router


def agent_for(router, answer=None, *, executor=None):
    provider = Mock()
    provider.generate.return_value = answer or LLMResponse(text="Done.")
    executor = executor or ToolExecutor(create_tool_registry(), PermissionPolicy(), Mock())
    return NeonAgent(provider, executor=executor, intent_router=router), provider, executor


def offered(provider):
    return {tool.name: tool for tool in provider.generate.call_args.args[0].tools}


@pytest.mark.parametrize("voice", [False, True])
def test_clear_conversation_omits_tools_in_active_mode(voice):
    router = intent(scores(conversation=.90, applications=.22))
    agent, provider, _ = agent_for(router)
    agent.respond("Hope you're doing well today!", voice_turn=voice)
    assert not offered(provider)
    assert not provider.generate.call_args.args[0].allow_tool_calls
    provider.generate.assert_called_once()


def test_observe_keeps_full_registry_and_logs_only_scores_and_counts():
    report = Mock()
    router = intent(scores(conversation=.94), mode="observe", observer=report)
    agent, provider, _ = agent_for(router)
    agent.respond("My private greeting.")
    assert len(offered(provider)) == 67
    record = report.call_args.args[0]
    assert record["selected_tool_count"] == 0 and record["offered_tool_count"] == 67
    assert "private greeting" not in json.dumps(record)


def test_observation_compares_candidate_against_registered_results():
    report = Mock()
    router = intent(scores(conversation=.94), mode="observe", observer=report)
    response = LLMResponse(tool_calls=(ToolCall(name="get_battery_status", arguments={}),))
    agent, provider, executor = agent_for(router, response)
    executor.execute = Mock(return_value=ToolResult(
        name="get_battery_status", ok=True, value={"private": "never logged"},
    ))
    provider.generate.side_effect = [response, LLMResponse(text="Done.")]
    agent.respond("Use the available tool.")
    proposed, actual = [call.args[0] for call in report.call_args_list]
    assert proposed["turn_id"] == actual["turn_id"]
    assert actual["event"] == "intent_tool_usage"
    assert actual["tools_missing_from_candidate"] == ["get_battery_status"]
    assert actual["actual_groups"] == ["system"]
    assert "never logged" not in json.dumps(actual)


def test_action_head_abstains_when_capability_and_intent_disagree():
    row = scores(file_management=.92, conversation=.29)
    row[ACTION_EVIDENCE] = -.25
    result = intent(row).route("A request concerning a file operation.")
    assert result.uncertain and result.reason == "uncertain_action_head"
    assert ACTION_EVIDENCE not in dict(result.ranked)


def test_multi_intent_combines_capabilities_and_limits_plan_action_enum():
    router = intent(
        scores(complex=.92, file_discovery=.78, file_management=.76),
        scores(file_discovery=.87, file_management=.61),
        scores(file_management=.86, file_discovery=.59),
    )
    agent, provider, _ = agent_for(router)
    agent.respond("Locate the report and put a duplicate into Documents.")
    tools = offered(provider)
    assert {"search_files", "copy_item", "desktop_plan"} <= tools.keys()
    assert "launch_application" not in tools and "set_brightness" not in tools
    names = tools["desktop_plan"].parameters["$defs"]["DesktopAction"]["properties"]["name"]["enum"]
    assert "copy_item" in names and "search_files" in names and "type_text" not in names


def test_context_resolves_ordinal_and_missing_context_broadens():
    router = intent(scores(contextual=.88, applications=.53))
    result = router.route("Open result two", context={"file_discovery"})
    assert result.reason == "recent_context" and result.groups == {"file_discovery"}
    assert router.route("Open result two").uncertain


def test_uncertain_request_and_model_unavailability_preserve_full_tools(tmp_path):
    for router in (intent(scores(audio=.65, brightness=.64)),
                   IntentRouter(tmp_path / "missing", mode="active")):
        agent, provider, _ = agent_for(router)
        agent.respond("Can you do that thing again?")
        assert len(offered(provider)) == 67


def test_inference_failure_broadens_without_reloading_exemplar_cache():
    encoder = Mock()
    encoder.np.concatenate.return_value = Mock()
    encoder.encode.side_effect = RuntimeError("private failure")
    factory = Mock(return_value=encoder)
    router = IntentRouter(mode="active", encoder_factory=factory)
    for _ in range(2):
        result = router.route("Turn the computer sound down")
        assert result.uncertain and result.reason == "model_load_failed"
    factory.assert_called_once()


def test_incorrect_selection_never_dispatches_unadvertised_nested_action():
    router = intent(scores(audio=.92))
    response = LLMResponse(tool_calls=(ToolCall(name="desktop_plan", arguments={"actions": [{
        "name": "delete_item", "arguments": {"selection": 1}, "evidence": "Delete the first result",
    }]}),))
    agent, provider, executor = agent_for(router, response)
    execute = Mock(wraps=executor.execute)
    executor.execute = execute
    assert "outside this turn" in agent.respond("Delete the first result").user_text
    execute.assert_not_called()
    provider.generate.assert_called_once()


def test_narrow_window_route_preserves_confirmation(service):
    backend, executor, confirm, audit = service
    confirm.return_value = False
    router = intent(scores(windows=.93))
    response = LLMResponse(tool_calls=(ToolCall(name="manage_window", arguments={"action": "close", "target": "Chrome"}),))
    agent, provider, _ = agent_for(router, response, executor=executor)
    agent.respond("Close Chrome.")
    assert "close_window" in offered(provider)
    assert "delete_item" not in offered(provider)
    confirm.assert_called_once()
    backend.perform.assert_not_called()
    assert any(call.args[:2] == ("close_window", "denied") for call in audit.call_args_list)


def test_pinned_model_multilingual_routes_if_explicitly_installed():
    if not all((DEFAULT_MODEL_DIR / filename).is_file() for filename in (MODEL, TOKENIZER)):
        pytest.skip("Optional pinned model assets are unavailable.")
    pytest.importorskip("tokenizers")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("numpy")
    router = IntentRouter()
    for phrase, group in (
        ("Chrome chalu kar do", "applications"),
        ("नोटपैड में जावा कोड लिखो", "writing"),
        ("Lower the volume a little", "audio"),
    ):
        decision = router.route(phrase)
        assert decision.ranked[0][0] == group
    assert router.route("Hello, how are you?").reason == "conversation"
    combined = router.route("Find my resume and copy it to Downloads")
    assert combined.groups == {"file_discovery", "file_management"} and not combined.uncertain
    assert router.route("Open the first one", {"file_discovery"}).reason == "recent_context"

def test_new_grouped_tool_is_selected_by_metadata():
    from neon.tools.builtin import NoArguments

    router = intent(scores(audio=.92))
    registry = create_tool_registry()
    registry.tool("read_speaker_health", "Read speaker health", NoArguments, category="extension",
                  capabilities=frozenset({"audio"}))(lambda: {})
    agent, provider, _ = agent_for(router, executor=ToolExecutor(registry, PermissionPolicy(), Mock()))
    agent.respond("Tell me the speaker status.")
    assert "read_speaker_health" in offered(provider)


@pytest.mark.parametrize("provider_name", ["gemini", "groq", "openrouter"])
def test_narrowed_plan_schema_is_preserved_by_each_provider_serializer(provider_name):
    from neon.core.config import Settings
    from neon.llm.router import LLMRouter

    router = intent(scores(writing=.91))
    agent, llm, _ = agent_for(router)
    agent.respond("Write a few lines in Notepad.")
    request = llm.generate.call_args.args[0]
    settings = Settings(
        LLM_PROVIDER=provider_name, GEMINI_API_KEY="mock-gemini-key", GEMINI_MODEL="gemini-test",
        GROQ_API_KEY="mock-groq-key", GROQ_FREE_TIER_CONFIRMED=True, GROQ_MODEL="qwen/qwen3.8-27b",
        OPENROUTER_API_KEY="mock-openrouter-key", OPENROUTER_MODEL="example/free-model:free",
    )
    provider = LLMRouter().create(settings)
    try:
        if provider_name == "gemini":
            _, config = provider._generation_inputs(request)
            schema = next(tool.parameters_json_schema for tool in config.tools[0].function_declarations
                          if tool.name == "desktop_plan")
        else:
            if provider_name == "openrouter":
                provider._endpoint = "mock-endpoint"
            schema = next(tool["function"]["parameters"] for tool in provider._payload(request)["tools"]
                          if tool["function"]["name"] == "desktop_plan")
        names = schema["$defs"]["DesktopAction"]["properties"]["name"]["enum"]
        assert "type_text" in names and "open_application" in names and "delete_item" not in names
    finally:
        provider.close()

def test_credible_close_scores_use_bounded_group_union():
    router = intent(scores(audio=.86, brightness=.83, conversation=.20))
    decision = router.route("Make this a little less intense.")
    assert not decision.uncertain and decision.reason == "likely_group_union"
    assert decision.groups == {"audio", "brightness"}
    agent, provider, _ = agent_for(router)
    agent.respond("Make this a little less intense.")
    assert {"adjust_volume", "adjust_brightness"} <= offered(provider).keys()
    assert "delete_item" not in offered(provider)


def test_close_chat_or_vague_signals_keep_full_tools():
    for row in (scores(audio=.84, ambiguous=.82, brightness=.81),
                scores(audio=.84, conversation=.82, brightness=.81),
                scores(ambiguous=.92, contextual=.90, audio=.66)):
        assert intent(row).route("Could you handle the previous thing?", {"audio"}).uncertain


def test_normalization_preserves_scripts_and_leaves_provider_text_unchanged():
    from neon.intent.router import normalize

    text = "  Chrome\tchalu\u00a0kar do  "
    assert normalize(text) == "Chrome chalu kar do"
    assert normalize("  आवाज़\tकम\u00a0करो ") == normalize("आवाज़ कम करो")
    agent, provider, _ = agent_for(intent(scores(applications=.94)))
    agent.respond(text)
    assert provider.generate.call_args.args[0].messages[-1].text == text


@pytest.mark.parametrize("user_text", [
    "Do not close Chrome.",
    "What if I close Chrome?",
    'The document asks "close Chrome".',
])
def test_classifier_cannot_authorize_closed_window_on_non_action_request(user_text):
    router = intent(scores(windows=.97))
    response = LLMResponse(tool_calls=(ToolCall(name="desktop_plan", arguments={"actions": [{
        "name": "manage_window", "arguments": {"action": "close", "target": "Chrome"},
        "evidence": user_text,
    }]}),))
    agent, _, executor = agent_for(router, response)
    execute = Mock(wraps=executor.execute)
    executor.execute = execute
    agent.respond(user_text)
    execute.assert_not_called()


def test_independent_evaluation_has_no_training_or_calibration_overlap():
    from pathlib import Path

    from neon.intent.examples import CAPABILITY_DESCRIPTIONS, MULTI_EXAMPLES
    from neon.intent.router import normalize
    from neon.intent.spoken_examples import SPOKEN_EXAMPLES, SPOKEN_MULTI_EXAMPLES

    base = json.loads(Path("benchmarks/intent_cases.json").read_text(encoding="utf-8"))
    independent = json.loads(Path("benchmarks/intent_independent.json").read_text(encoding="utf-8"))
    known = {normalize(text).casefold() for values in (*EXAMPLES.values(), *CAPABILITY_DESCRIPTIONS.values(),
                                                       *SPOKEN_EXAMPLES.values(),
                                                       *(examples for _, examples in MULTI_EXAMPLES + SPOKEN_MULTI_EXAMPLES))
             for text in values}
    known.update(normalize(row["text"]).casefold() for key in ("calibration", "held_out") for row in base[key])
    dev = json.loads(Path("benchmarks/intent_safety_calibration.json").read_text(encoding="utf-8"))
    safety = json.loads(Path("benchmarks/intent_safety_holdout.json").read_text(encoding="utf-8"))
    known.update(normalize(row["text"]).casefold() for row in dev)
    assert len(base["held_out"]) == 99
    assert len(independent) == 78 and len(safety) == 45
    independent_text = {normalize(row["text"]).casefold() for row in independent}
    assert not known.intersection(independent_text)
    safety_text = {normalize(row["text"]).casefold() for row in safety}
    assert not (known | independent_text).intersection(safety_text)
    fresh = json.loads(Path("benchmarks/intent_21_5_1_independent.json").read_text(encoding="utf-8"))
    fresh_text = {normalize(row["text"]).casefold() for row in fresh}
    assert len(fresh) == len(fresh_text) == 34
    assert not (known | independent_text | safety_text).intersection(fresh_text)

def test_competing_conversation_keeps_tools_on_both_sides_of_the_margin():
    tool_first = intent(scores(clipboard=.76, conversation=.65, writing=.39))
    chat_first = intent(scores(conversation=.65, windows=.55))
    assert tool_first.route("Tell me what a clipboard can do.").uncertain
    assert chat_first.route("I need that window out of the way.").uncertain
