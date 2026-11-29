from array import array
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.security.permissions import PermissionLevel
from neon.tools.builtin import NoArguments
from neon.tools.registry import ToolRegistry
from neon.voice import cli
from neon.voice.models import Recording
from neon.voice.stt.base import TranscriptionResult
from neon.voice.stt.normalization import normalize_transcription


@pytest.fixture
def session(monkeypatch, tmp_path):
    console = Mock()
    chat = Mock(model="chat-test")
    router = Mock(create=Mock(return_value=chat))
    stt = Mock()
    recorder = Mock(enabled=True)
    recorder.record.return_value = Recording(16000, array("h", [160] * 1600).tobytes())
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test", NEON_VOICE_REPLY_ENABLED=False))
    monkeypatch.setattr(cli, "create_stt_provider", lambda settings: stt)
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    return console, chat, stt, recorder, tmp_path


def make_transcript(text, language):
    return normalize_transcription(TranscriptionResult(
        text=text, requested_language=language, provider="Groq", model="whisper-large-v3-turbo",
        audio_duration=0.1, latency_seconds=0.1,
    ))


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
def test_voice_tool_uses_existing_typed_confirmation_and_audit(session, monkeypatch, typed, fails):
    console, chat, stt, _, tmp_path = session
    stt.transcribe.return_value = make_transcript("PRIVATE: run the example tool. Yes.", "en")
    console.input.side_effect = ["/voice stt on", "yes", "yes", "/voice ask", typed, "/exit"]
    tool = Mock(return_value={"value": 73})
    if fails:
        tool.side_effect = RuntimeError("private exception")
    registry = ToolRegistry()
    registry.tool("example", "Example", NoArguments, category="test", permission=PermissionLevel.CONFIRM)(tool)
    monkeypatch.setattr(main, "create_tool_registry", lambda: registry)
    chat.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="example", id="one"),)), LLMResponse(text="Final typed-visible answer."),
    ]
    assert main.main() == 0
    assert tool.call_count == (typed == "y")
    assert console.input.call_args_list[-2].args[0] == "Run this tool? [y/N] "
    assert chat.generate.call_count == 2
    result = chat.generate.call_args.args[0].tool_exchanges[0].results[0]
    assert result.ok is (typed == "y" and not fails)
    audit = (tmp_path / "logs" / "tool-executions.jsonl").read_text(encoding="utf-8")
    assert "PRIVATE" not in audit and "Final typed-visible answer" not in audit
    assert "private exception" not in audit


def test_provider_error_keeps_cli_alive_without_voice_retry(session):
    console, chat, stt, recorder, _ = session
    stt.transcribe.return_value = make_transcript("Hello.", "en")
    console.input.side_effect = ["/voice stt on", "yes", "yes", "/voice ask", "Typed follow-up", "/exit"]
    chat.generate.side_effect = [ProviderError("Conversation provider offline."), LLMResponse(text="Recovered.")]
    assert main.main() == 0
    printed = [call.args[0] for call in console.print.call_args_list]
    assert "Conversation provider offline." in printed and "Recovered." in printed
    recorder.record.assert_called_once()
    assert chat.generate.call_count == 2
