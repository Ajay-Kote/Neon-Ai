import json
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.llm.router import LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.tools.reading_intent import READING_TOOLS, reading_intent
from neon.tools.registry import ToolRegistry
from neon.utils.provider_audit import ProviderAudit


def setup(tmp_path):
    registry = ToolRegistry()
    battery, ram, cpu, time = READING_TOOLS
    handlers = {
        battery: Mock(side_effect=[{"percent": 63}, {"percent": 41}]),
        ram: Mock(side_effect=[{"used_bytes": 2**30, "percent": 25}, {"used_bytes": 2**31, "percent": 50}]),
        cpu: Mock(side_effect=[{"percent": 13}, {"percent": 26}]),
        time: Mock(side_effect=[{"local_time": "2026-11-27T10:00:00+05:30"},
                               {"local_time": "2026-11-27T10:01:00+05:30"}]),
    }
    for name, handler in handlers.items():
        registry.tool(name, name, NoArguments, category="test",
                      capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY)(handler)
    tool_log, provider_log = tmp_path / "tools.jsonl", tmp_path / "providers.jsonl"
    executor = ToolExecutor(registry, PermissionPolicy(), JsonlToolAudit(tool_log))
    settings = Settings(
        GEMINI_API_KEY="gemini-test-key", GEMINI_MODEL="gemini-example",
        GROQ_API_KEY="groq-test-key", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_FREE_TIER_CONFIRMED=True,
    )
    router = LLMRouter()
    gemini, groq = Mock(model=settings.GEMINI_MODEL), Mock(model=settings.GROQ_MODEL)
    for name, provider in (("gemini", gemini), ("groq", groq)):
        router.register(name, Mock(return_value=provider))
        provider.generate.return_value = LLMResponse(text="Battery 63%, RAM 25%, CPU 13%.")
    routed = router.create(settings, routed=True, audit=ProviderAudit(provider_log))
    return NeonAgent(routed, executor=executor), routed, gemini, groq, handlers, tool_log, provider_log


@pytest.mark.parametrize("switch", [False, True])
def test_repeated_current_readings_reject_cached_provider_text(tmp_path, switch):
    agent, routed, gemini, groq, handlers, tool_log, provider_log = setup(tmp_path)
    names = READING_TOOLS[:3]
    gemini.generate.side_effect = [
        LLMResponse(tool_calls=tuple(ToolCall(name=name, id=name) for name in names)),
        gemini.generate.return_value,
    ]
    first = agent.respond("What's my current battery, RAM and CPU usage?")
    assert "63.00%" in first.user_text and "1.00 GiB" in first.user_text
    gemini.generate.side_effect = None
    if switch:
        routed.switch("groq")
    second = agent.respond("Meri battery, RAM aur CPU usage abhi check karo.")
    assert "41.00%" in second.user_text and "2.00 GiB" in second.user_text and "26.00%" in second.user_text
    assert "63.00%" not in second.user_text
    request = (groq if switch else gemini).generate.call_args.args[0]
    assert "Historical system readings omitted." in request.messages[-2].text
    assert all(handlers[name].call_count == 2 for name in names)
    tool_events = [json.loads(line) for line in tool_log.read_text(encoding="utf-8").splitlines()]
    attempts = [json.loads(line) for line in provider_log.read_text(encoding="utf-8").splitlines()]
    for event in tool_events[-6:]:
        assert event["origin"] == "freshness_check"
        assert event["provider"] == ("groq" if switch else "gemini")
        assert event["request_id"] == attempts[-1]["request_id"]
        assert event["turn_id"] == attempts[-1]["turn_id"]


def test_history_is_labeled_and_does_not_sample_or_call_a_provider(tmp_path):
    agent, routed, gemini, groq, handlers, *_ = setup(tmp_path)
    agent.respond("What time is it?")
    agent.respond("Check again")
    routed.switch("groq")
    reply = agent.respond("What was the previous local time reading?")
    assert reply.user_text.startswith("Historical system readings")
    assert "10:01:00" in reply.user_text and "10:00:00" not in reply.user_text
    assert handlers["get_local_time"].call_count == 2
    assert gemini.generate.call_count == 2
    groq.generate.assert_not_called()
    agent.clear()
    assert "unavailable" in agent.respond("Show the previous local time reading.").user_text


def test_failed_current_reading_never_uses_successful_history(tmp_path):
    agent, _, _, _, handlers, *_ = setup(tmp_path)
    handlers["get_battery_status"].side_effect = [{"percent": 63}, RuntimeError("hardware failure")]
    assert "63.00%" in agent.respond("What's my battery percentage?").user_text
    failed = agent.respond("What's my battery percentage?").user_text
    assert "unavailable (tool did not succeed)" in failed and "63" not in failed
    historical = agent.respond("Show my previous battery reading.").user_text
    assert "Historical" in historical and "unavailable" in historical


def test_duplicate_sensor_call_with_new_id_reuses_only_the_current_turn_result(tmp_path):
    agent, _, gemini, _, handlers, *_ = setup(tmp_path)
    gemini.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="get_cpu_usage", id="one"),)),
        LLMResponse(tool_calls=(ToolCall(name="get_cpu_usage", id="two"),)),
        LLMResponse(text="Read CPU."),
    ]
    assert "13.00%" in agent.respond("Check CPU usage.").user_text
    exchanges = gemini.generate.call_args.args[0].tool_exchanges
    assert exchanges[0].results[0].value == exchanges[1].results[0].value
    assert [exchange.results[0].id for exchange in exchanges] == ["one", "two"]
    handlers["get_cpu_usage"].assert_called_once()


def test_normal_context_crosses_provider_switch_without_sampling(tmp_path):
    agent, routed, gemini, groq, handlers, *_ = setup(tmp_path)
    gemini.generate.return_value = LLMResponse(text="I will remember the name Mira.")
    agent.respond("My name is Mira.")
    routed.switch("groq")
    groq.generate.return_value = LLMResponse(text="Your name is Mira.")
    assert agent.respond("What is my name?").user_text == "Your name is Mira."
    assert groq.generate.call_args.args[0].messages[0].text == "My name is Mira."
    assert all(not handler.called for handler in handlers.values())


def test_provider_timeout_before_tools_allows_local_measurement_but_refusal_does_not(tmp_path, monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("neon.llm.router.monotonic", clock)
    agent, _, gemini, _, handlers, tool_log, provider_log = setup(tmp_path)
    gemini.generate.side_effect = [ProviderError("Timed out.", "timeout"), ProviderError("Refused.", "safety")]
    answer = agent.respond("What is my current battery level?")
    assert "63.00%" in answer.user_text and answer.provider_name is None
    attempts = [json.loads(line) for line in provider_log.read_text(encoding="utf-8").splitlines()]
    events = [json.loads(line) for line in tool_log.read_text(encoding="utf-8").splitlines()]
    assert events[-1]["turn_id"] == attempts[-1]["turn_id"]
    assert events[-1]["request_id"] is None
    clock.return_value += 31
    with pytest.raises(ProviderError, match="Refused"):
        agent.respond("What is my current battery level?")
    handlers["get_battery_status"].assert_called_once()


@pytest.mark.parametrize(("prompt", "expected"), [
    ("How much memory am I using?", "get_memory_usage"),
    ("अभी बैटरी कितनी है?", "get_battery_status"),
    ("What is the time?", "get_local_time"),
    ("What’s the time?", "get_local_time"),
    ("Don't check my current battery level.", None),
    ("What is CPU time complexity?", None),
    ("What is RAM?", None),
])
def test_measurement_intents_distinguish_readings_from_explanations(prompt, expected):
    assert reading_intent(prompt, ()) == (((expected,) if expected else ()), False)
