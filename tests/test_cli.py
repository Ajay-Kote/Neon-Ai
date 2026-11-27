from unittest.mock import Mock

import main
from neon.core.config import Settings
from neon.llm.base import LLMResponse, ProviderError


def test_cli_commands_and_failure_recovery(monkeypatch):
    console = Mock()
    console.input.side_effect = ["/help", "/status", "Hello", "Retry", "/clear", "Hi", "/exit"]
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    provider = Mock(model="test-model")
    provider.generate.side_effect = [
        ProviderError("Temporary failure."), LLMResponse(text="[literal]"), LLMResponse(text="Hi")
    ]
    router = Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "LLMRouter", lambda: router)

    assert main.main() == 0
    provider.validate_model.assert_called_once()
    provider.close.assert_called_once()
    printed = [call.args[0] for call in console.print.call_args_list]
    assert "Temporary failure." in printed
    assert "Provider test · Model test-model" in printed
    assert "Conversation cleared." in printed
    assert "[literal]" in printed
    assert [len(call.args[0].messages) for call in provider.generate.call_args_list] == [1, 1, 1]


def test_cli_releases_provider_on_ctrl_c(monkeypatch):
    console = Mock()
    console.input.side_effect = KeyboardInterrupt
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    router = Mock()
    monkeypatch.setattr(main, "LLMRouter", lambda: router)

    assert main.main() == 0
    router.create.return_value.close.assert_called_once()
