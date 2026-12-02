from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import Settings
from neon.core.prompts import DIRECT_READING_HINT
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.llm.router import LLMRouter
from neon.llm.voice_budget import voice_request_budget
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.voice.pipeline import VoiceAnswer
from support.voice_session import output, setup


def battery_agent(*, detailed=False):
    registry = ToolRegistry()
    battery = Mock(return_value={"percent": 95, "charging": True, "ac_connected": True})
    registry.tool("get_battery_status", "Read battery.", NoArguments,
                  category="system", capabilities=frozenset({"system"}), permission=PermissionLevel.READ_ONLY)(battery)
    provider = Mock()
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()),
                      response_style="detailed" if detailed else "concise")
    return agent, provider, battery


def tool_reply(hint=None):
    arguments = {} if hint is None else {DIRECT_READING_HINT: hint}
    return LLMResponse(tool_calls=(ToolCall(name="get_battery_status", id="battery", arguments=arguments),))


def test_native_completion_hint_skips_model_followup_and_is_removed_before_tool_validation():
    agent, provider, battery = battery_agent()
    provider.generate.return_value = tool_reply(True)
    with voice_request_budget(10, 25, 1):
        result = agent.respond("What is my battery percentage?", voice_turn=True, recover_tool_results=True)
    provider.generate.assert_called_once()
    battery.assert_called_once_with()
    assert provider.generate.call_args.args[0].tools[0].parameters["properties"][DIRECT_READING_HINT]["type"] == "boolean"
    assert result.voice_outcome is None and "95 percent and currently charging" in result.spoken_presentation


@pytest.mark.parametrize(("hint", "outcome"), [(True, "Recovered"), (None, "Partially completed")])
def test_timeout_recovery_preserves_known_scope_and_history(hint, outcome):
    agent, provider, battery = battery_agent(detailed=True)
    prompt = "What is my battery percentage?" if hint else "What is my battery percentage, and explain how batteries age?"
    provider.generate.side_effect = [tool_reply(hint), ProviderError("Read timeout", "timeout"), LLMResponse(text="Next.")]
    with voice_request_budget(10, 25, 1):
        result = agent.respond(prompt, voice_turn=True, recover_tool_results=True)
    assert result.voice_outcome == outcome
    assert ("Partial answer" in result.user_text) is (hint is None)
    assert "95 percent and currently charging" in result.spoken_presentation
    agent.respond("Thanks")
    assert [message.text for message in provider.generate.call_args.args[0].messages] == [prompt, result.user_text, "Thanks"]
    battery.assert_called_once_with()


def test_safety_failure_does_not_recover():
    agent, provider, battery = battery_agent()
    provider.generate.side_effect = [tool_reply(), ProviderError("Restricted.", "safety")]
    with voice_request_budget(10, 25, 1), pytest.raises(ToolSequenceError):
        agent.respond("What is my battery percentage?", voice_turn=True, recover_tool_results=True)
    battery.assert_called_once()


def test_pipeline_speaks_recovered_reading_and_reports_partial_outcome(setup):
    voice, console, _, _, _, tts = setup
    agent, provider, battery = battery_agent()
    provider.generate.side_effect = [tool_reply(), ProviderError("Read timeout.", "timeout")]

    def respond(_text):
        with voice_request_budget(10, 25, 1):
            answer = agent.respond("What is my battery percentage?", voice_turn=True, recover_tool_results=True)
        return VoiceAnswer(answer.spoken_presentation, answer.voice_outcome)

    voice.bind_agent(respond, lambda: ("gemini", "model"))
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    assert "Partial answer" in tts.speak.call_args.args[0]
    assert "95 percent" in tts.speak.call_args.args[0]
    assert "Partially completed" in output(console)
    assert "Partially completed: 1" in voice.pipeline.performance.summary()
    battery.assert_called_once()


def test_short_voice_timeout_does_not_start_cooldown_but_provider_hint_does(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("neon.llm.router.monotonic", lambda: now[0])
    router = LLMRouter()
    provider = Mock(model="gemini-example")
    provider.generate.side_effect = [ProviderError("Timed out.", "timeout"),
                                     ProviderError("Retry later.", "timeout", retry_after=15)]
    router.register("gemini", Mock(return_value=provider))
    routed = router.create(Settings(GEMINI_API_KEY="test-key", GEMINI_MODEL="gemini-example"), routed=True)
    from neon.llm.base import LLMRequest, Message
    request = LLMRequest(messages=(Message(role="user", text="Hello"),))
    with voice_request_budget(10, 25, 1):
        with pytest.raises(ProviderError):
            routed.generate(request)
        assert routed.providers()[0].cooldown_remaining == 0
        with pytest.raises(ProviderError):
            routed.generate(request)
    now[0] += 4
    assert routed.providers()[0].cooldown_remaining == 11
    with pytest.raises(ProviderError) as exc:
        routed.generate(request)
    assert exc.value.retry_after == 11
    assert provider.generate.call_count == 2
