from array import array

import pytest
from pydantic import ValidationError

from neon.core.config import ENV_FIELDS, Settings, load_settings
from neon.voice.models import Recording
from neon.voice.stt import create_stt_provider
from neon.voice.stt.base import TranscriptionAudio, TranscriptionError
from neon.voice.stt.groq import GroqSpeechToText


def test_stt_defaults_do_not_require_credentials():
    settings = Settings(LLM_PROVIDER="test")
    provider = create_stt_provider(settings)
    assert isinstance(provider, GroqSpeechToText)
    assert (provider.name, provider.model) == ("Groq", "whisper-large-v3-turbo")
    assert settings.NEON_STT_LANGUAGE == "auto"
    assert settings.NEON_STT_TIMEOUT_SECONDS == 20
    assert not settings.NEON_STT_CLOUD_ENABLED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("NEON_STT_PROVIDER", "other"), ("NEON_STT_MODEL", "unlisted"),
        ("NEON_STT_LANGUAGE", "invalid"), ("NEON_STT_LANGUAGE", "hi-en"),
        ("NEON_STT_TIMEOUT_SECONDS", 0), ("NEON_STT_TIMEOUT_SECONDS", 61),
        ("NEON_STT_TIMEOUT_SECONDS", "nan"), ("NEON_STT_CLOUD_ENABLED", "maybe"),
    ],
)
def test_invalid_stt_configuration(field, value):
    with pytest.raises(ValidationError):
        Settings(LLM_PROVIDER="test", **{field: value})


@pytest.mark.parametrize("language", ["hi", "hinglish"])
def test_stt_settings_from_env_file(tmp_path, monkeypatch, language):
    for name in ENV_FIELDS:
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "LLM_PROVIDER=test\nNEON_STT_CLOUD_ENABLED=true\nNEON_STT_PROVIDER=groq\n"
        f"NEON_STT_MODEL=whisper-large-v3\nNEON_STT_LANGUAGE={language}\nNEON_STT_TIMEOUT_SECONDS=12.5\n",
        encoding="utf-8",
    )
    settings = load_settings(env)
    assert settings.NEON_STT_CLOUD_ENABLED
    assert create_stt_provider(settings).model == "whisper-large-v3"
    assert settings.NEON_STT_LANGUAGE == language
    assert settings.NEON_STT_TIMEOUT_SECONDS == 12.5
    assert settings.GROQ_API_KEY is None


@pytest.mark.parametrize(
    ("recording", "max_seconds", "message"),
    [
        (Recording(16000, b""), 30, "empty"),
        (Recording(16000, b"\x00"), 30, "Unsupported audio"),
        (Recording(4000, bytes(3200)), 30, "Unsupported audio"),
        (Recording(16000, bytearray(3200)), 30, "Unsupported audio"),
        (Recording(16000, bytes(2)), 30, "too short"),
        (Recording(16000, bytes(3200)), 30, "Insufficient audio signal"),
        (Recording(16000, array("h", [146, -146] * 801).tobytes()), 0.1, "configured audio limit"),
    ],
)
def test_bad_audio_fails_locally(recording, max_seconds, message):
    with pytest.raises(TranscriptionError, match=message) as exc:
        TranscriptionAudio(recording=recording, max_seconds=max_seconds)
    assert "No audio was uploaded" in str(exc.value)


def test_speaking_rms_from_hardware_report_is_accepted():
    recording = Recording(16000, array("h", [146, -146] * 800).tobytes())
    assert TranscriptionAudio(recording=recording, max_seconds=0.1).recording is recording
