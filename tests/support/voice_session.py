"""Voice session fixtures and helpers."""

import asyncio
from array import array
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.voice import cli
from neon.voice.models import Recording
from neon.voice.stt.base import TranscriptionResult
from neon.voice.stt.normalization import normalize_transcription
from neon.voice.tts.base import Capabilities, PlaybackResult, Voice
from neon.voice.tts.cli import TTSCommands
from neon.voice.tts.service import SpeechService


def transcript(text="PRIVATE USER INPUT", **options):
    return TranscriptionResult(
        text=text, provider="Groq", model="whisper-large-v3-turbo", requested_language="hinglish",
        audio_duration=0.1, latency_seconds=1.25, **options,
    )


@pytest.fixture
def setup(monkeypatch):
    console = Mock()
    edge = Mock(capabilities=Capabilities(online=True, pitch=True))
    edge.name = "edge"
    edge.speak.return_value = PlaybackResult(Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",)), 1.0, 0.3, 0.1)
    stt = Mock()
    stt.transcribe.return_value = transcript(normalized_text="PRIVATE ROMAN INPUT", normalization_status="normalized")
    recorder = Mock(enabled=True)
    recorder.record.return_value = Recording(16000, array("h", [160] * 1600).tobytes())
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    monkeypatch.setattr(cli, "create_stt_provider", lambda settings: stt)
    monkeypatch.setattr(
        cli, "TTSCommands",
        lambda settings, console: TTSCommands(settings, console, SpeechService(settings, {"edge": edge})),
    )
    settings = Settings(
        LLM_PROVIDER="test", NEON_TTS_CLOUD_ENABLED=True, NEON_TTS_ENABLED=True, NEON_TTS_RATE=-5,
    )
    voice = cli.VoiceCommands(settings, console)
    voice.cloud_consent.grant(free_plan_confirmed=True, upload_approved=True)
    voice.tts.cloud_authorized = True
    response = Mock(return_value="**Battery:** 85%")
    voice.bind_agent(response, lambda: ("gemini", "chat-model"))
    yield voice, console, recorder, stt, response, edge
    voice.close()


def output(console):
    return "\n".join(call.args[0] for call in console.print.call_args_list)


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


@pytest.fixture
def trusted(tmp_path):
    path = tmp_path / "voice-trust.json"
    settings = Settings(LLM_PROVIDER="test", GROQ_API_KEY="private-original-key",
                        NEON_STT_CLOUD_ENABLED=True, NEON_TTS_CLOUD_ENABLED=True)

    def create(**changes):
        configured = Settings.model_validate({**settings.model_dump(), **changes}) if changes else settings
        voice = cli.VoiceCommands(configured, Mock(), trust_path=path)
        voice.bind_agent(Mock(), lambda: ("test", "test-model"))
        return voice

    first = create()
    first.console.input.side_effect = ["yes"] * 5
    first.handle("trust on")
    return first, create, path


class AudioOnlyPrompt:
    async def prompt_async(self, _):
        await asyncio.Event().wait()


def arm(voice, prompt=AudioOnlyPrompt):
    score, reset = Mock(), Mock()
    voice._wake_detector = (score, reset, prompt)
    voice.handle("continuous on")
    return reset
