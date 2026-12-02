from unittest.mock import Mock

import pytest

import main
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.security.permissions import PermissionLevel
from neon.tools.builtin import NoArguments
from neon.tools.registry import ToolRegistry
from support.voice_session import make_transcript, session


@pytest.mark.parametrize(("spoken", "language", "expected"), [
    ("What is my favorite programming language?", "en", "What is my favorite programming language?"),
    ("मेरी पसंदीदा भाषा क्या है?", "hi", "मेरी पसंदीदा भाषा क्या है?"),
    ("मेरी favorite language क्या है?", "hinglish", "meri favorite language kya hai?"),
])
def test_main_shares_agent_and_context_without_duplicate_messages(session, spoken, language, expected):
    console, chat, stt, recorder, _ = session
    stt.transcribe.return_value = make_transcript(spoken, language)
    console.input.side_effect = [
        "My favorite programming language is Java.", "/voice stt on", "yes", "yes",
        f"/voice stt language {language}", "/voice ask", "What did I just ask?", "/exit",
    ]
    chat.generate.side_effect = [
        LLMResponse(text="I will remember it in this session."),
        LLMResponse(text="Your favorite is Java."),
        LLMResponse(text="You asked about your favorite language."),
    ]
    assert main.main() == 0
    first, voice, next_typed = [call.args[0] for call in chat.generate.call_args_list]
    assert [item.text for item in voice.messages] == [
        first.messages[0].text, "I will remember it in this session.", expected,
    ]
    assert [item.text for item in next_typed.messages] == [
        *(item.text for item in voice.messages), "Your favorite is Java.", "What did I just ask?",
    ]
    assert "female assistant" in voice.system_instruction
    assert next_typed.system_instruction == first.system_instruction
    assert stt.transcribe.call_args.kwargs["language"] == language
    recorder.record.assert_called_once()
    assert chat.close.call_count == 1


@pytest.mark.parametrize(("typed", "fails"), [("n", False), ("y", False), ("y", True)])
def test_voice_tool_defers_confirmation_until_a_fresh_typed_request(session, monkeypatch, typed, fails):
    console, chat, stt, _, tmp_path = session
    stt.transcribe.return_value = make_transcript("PRIVATE: run the example tool. Yes.", "en")
    console.input.side_effect = ["/voice stt on", "yes", "yes", "/voice ask", "Run the example tool.", typed, "/exit"]
    tool = Mock(return_value={"value": 73})
    if fails:
        tool.side_effect = RuntimeError("private exception")
    registry = ToolRegistry()
    registry.tool("example", "Example", NoArguments, category="test",
                  capabilities=frozenset({"system"}), permission=PermissionLevel.CONFIRM)(tool)
    monkeypatch.setattr(main, "create_tool_registry", lambda **kwargs: registry)
    requested = LLMResponse(tool_calls=(ToolCall(name="example", id="one"),))
    chat.generate.side_effect = [requested, requested, LLMResponse(text="Final typed-visible answer.")]
    assert main.main() == 0
    assert tool.call_count == (typed == "y")
    prompts = [call.args[0] for call in console.input.call_args_list]
    assert prompts.count("Run this tool? [y/N] ") == 1
    assert prompts[-2] == "Run this tool? [y/N] "
    assert any("Type the action request" in call.args[0] for call in console.print.call_args_list)
    assert chat.generate.call_count == 3
    result = chat.generate.call_args.args[0].tool_exchanges[0].results[0]
    assert result.ok is (typed == "y" and not fails)
    audit = (tmp_path / "logs" / "tool-executions.jsonl").read_text(encoding="utf-8")
    assert "PRIVATE" not in audit and '"denied"' in audit and "private exception" not in audit


def test_provider_error_keeps_cli_alive_without_voice_retry(session):
    console, chat, stt, recorder, _ = session
    stt.transcribe.return_value = make_transcript("Hello.", "en")
    console.input.side_effect = [
        "/voice stt on", "yes", "yes", "/voice ask", "/voice pipeline status", "Typed follow-up", "/exit",
    ]
    chat.generate.side_effect = [
        ProviderError("Conversation provider offline.", "unavailable"), LLMResponse(text="Recovered."),
    ]
    assert main.main() == 0
    printed = [call.args[0] for call in console.print.call_args_list]
    assert any("Conversation provider offline." in line for line in printed) and "Recovered." in printed
    assert any("Provider unavailable (text only)" in line for line in printed)
    recorder.record.assert_called_once()
    assert chat.generate.call_count == 2
