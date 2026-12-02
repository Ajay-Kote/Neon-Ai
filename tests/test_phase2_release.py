from types import SimpleNamespace
from unittest.mock import Mock

from google.genai import types
import httpx
from pydantic import BaseModel
import pytest

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ToolCall
from neon.llm.gemini import GeminiProvider
from neon.llm.request_budget import ProviderPolicy
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.voice.cli import VoiceCommands
from neon.voice.stt.base import TranscriptionError
from neon.voice.stt.groq import GroqSpeechToText
from neon.voice.tts.base import Cancellation, SpeechOptions
from neon.voice.tts import edge
from support.speech_to_text import audio, consent


def test_groq_session_reuses_transport_then_discards_pool_on_timeout_and_revocation(audio, monkeypatch):
    settings = Settings(LLM_PROVIDER="test", GROQ_API_KEY="private-test-key", NEON_STT_CLOUD_ENABLED=True,
                        NEON_VOICE_ENABLED=True)
    voice = VoiceCommands(settings, Mock())
    voice.cloud_consent.grant(free_plan_confirmed=True, upload_approved=True)
    provider = voice._require_stt()
    handler = Mock(side_effect=[httpx.Response(200, json={"text": "First"}),
                               httpx.Response(200, json={"text": "Second"}),
                               httpx.ReadTimeout("private details"), httpx.Response(200, json={"text": "Third"})])
    transports = [httpx.MockTransport(handler), httpx.MockTransport(handler)]
    closures = [Mock(), Mock()]
    for transport, closed in zip(transports, closures, strict=True):
        monkeypatch.setattr(transport, "close", closed)
    clients = Mock(side_effect=[httpx.Client(transport=transport) for transport in transports])
    monkeypatch.setattr(provider, "_new_client", clients)
    try:
        for text in ("First", "Second"):
            assert voice._require_stt() is provider
            assert voice._transcribe_audio(provider, audio).text == text
        clients.assert_called_once()
        with pytest.raises(TranscriptionError, match="timed out"):
            voice._transcribe_audio(provider, audio)
        closures[0].assert_called_once()
        assert handler.call_count == 3
        assert voice._transcribe_audio(provider, audio).text == "Third"
        voice.handle("stt off")
        closures[1].assert_called_once()
        with pytest.raises(TranscriptionError, match="disabled"):
            voice._require_stt()
    finally:
        voice.close()


def test_one_shot_groq_diagnostic_keeps_cold_transport_mode(consent, audio):
    settings = Settings(LLM_PROVIDER="test", GROQ_API_KEY="private-test-key", NEON_STT_CLOUD_ENABLED=True)
    provider = GroqSpeechToText(settings, transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"text": "Question"}),
    ))
    assert provider.transcribe(audio, language="auto", consent=consent).text == "Question"
    assert provider._session_client is None


@pytest.mark.parametrize("voice_id", ["en-GB-SoniaNeural", "hi-IN-SwaraNeural"])
def test_edge_default_voice_synthesizes_even_when_catalog_cannot_load(monkeypatch, voice_id):
    async def audio_stream():
        yield {"type": "audio", "data": b"encoded"}

    async def catalog():
        raise AssertionError("Default voice should not fetch discovery")

    communicate = Mock(return_value=SimpleNamespace(stream=audio_stream))
    monkeypatch.setattr(edge, "import_module", lambda _: SimpleNamespace(Communicate=communicate, list_voices=catalog))
    result = edge.EdgeProvider().synthesize("Test", SpeechOptions(voice=voice_id), Cancellation())
    assert result.voice.id == communicate.call_args.args[1] == voice_id


def test_gemini_stream_closes_after_terminal_chunk_without_waiting_for_eof():
    shut = Mock()

    def responses():
        try:
            yield types.GenerateContentResponse(candidates=[types.Candidate(
                finish_reason="STOP", content=types.Content(parts=[types.Part(text="Complete answer.")]),
            )])
            raise httpx.ReadTimeout("Remote server left the stream open")
        finally:
            shut()

    provider = object.__new__(GeminiProvider)
    provider._policy = ProviderPolicy.from_settings(Settings(LLM_PROVIDER="test"))
    provider.model = "gemini-test"
    provider._client = SimpleNamespace(models=SimpleNamespace(generate_content_stream=Mock(return_value=responses())))
    published = Mock()
    request = LLMRequest(messages=(Message(role="user", text="Question"),), system_instruction="Test")
    assert provider.generate_stream(request, published).text == "Complete answer."
    published.assert_called_once_with("Complete answer.")
    shut.assert_called_once()


def test_same_sensitive_action_with_new_id_and_explicit_default_runs_once():
    class Arguments(BaseModel):
        count: int = 1

    action, confirm, audit, provider = Mock(return_value={"changed": True}), Mock(return_value=True), Mock(), Mock()
    registry = ToolRegistry()
    registry.tool("change", "Change one value.", Arguments, category="test",
                  capabilities=frozenset({"system"}), permission=PermissionLevel.CONFIRM)(action)
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="change", id="first"),)),
        LLMResponse(tool_calls=(ToolCall(name="change", id="second", arguments={"count": 1}),)),
        LLMResponse(text="Done."),
    ]
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(confirm), audit))
    assert agent.respond("Change it once.").text == "Done."
    action.assert_called_once_with(count=1)
    confirm.assert_called_once()
    assert [call.args[1] for call in audit.call_args_list] == ["started", "succeeded", "duplicate"]
