from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.core.prompts import NEON_SYSTEM_PROMPT
from neon.llm.base import LLMProvider, LLMResponse, ProviderError
from neon.llm.router import LLMRouter


def test_registered_provider_is_selectable_without_gemini():
    router = LLMRouter()
    provider = Mock(spec=LLMProvider)
    factory = Mock(return_value=provider)
    router.register("test", factory)
    settings = Settings(LLM_PROVIDER="test")
    assert router.create(settings) is provider
    factory.assert_called_once_with(settings)


def test_unsupported_provider():
    with pytest.raises(ProviderError, match="Unsupported LLM_PROVIDER.*gemini"):
        LLMRouter().create(Settings(LLM_PROVIDER="unknown"))


def test_history_roles_language_reset_and_limit():
    provider = Mock(spec=LLMProvider)
    provider.generate.return_value = LLMResponse(text="ठीक है")
    agent = NeonAgent(provider, max_history_turns=1)
    assert agent.respond("नमस्ते").text == "ठीक है"
    agent.respond("How are you?")
    request = provider.generate.call_args.args[0]
    assert request.system_instruction == NEON_SYSTEM_PROMPT
    assert [(m.role, m.text) for m in request.messages] == [
        ("user", "नमस्ते"), ("assistant", "ठीक है"), ("user", "How are you?")
    ]
    agent.respond("Kal ka plan kya hai?")
    assert [m.text for m in provider.generate.call_args.args[0].messages] == [
        "How are you?", "ठीक है", "Kal ka plan kya hai?"
    ]
    agent.clear()
    agent.respond("Hello")
    assert [m.text for m in provider.generate.call_args.args[0].messages] == ["Hello"]


def test_failed_turn_does_not_enter_history():
    provider = Mock(spec=LLMProvider)
    provider.generate.side_effect = [ProviderError("Network unavailable."), LLMResponse(text="Hi")]
    agent = NeonAgent(provider)
    with pytest.raises(ProviderError, match="Network unavailable"):
        agent.respond("Failed message")
    agent.respond("Retry")
    assert [m.text for m in provider.generate.call_args.args[0].messages] == ["Retry"]
