import pytest
from pydantic import ValidationError

from neon.core.config import ENV_FIELDS, Settings, load_settings


def test_voice_defaults():
    settings = Settings(LLM_PROVIDER="test")
    assert (
        settings.NEON_VOICE_ENABLED, settings.NEON_MIC_DEVICE, settings.NEON_AUDIO_SAMPLE_RATE,
        settings.NEON_AUDIO_RECORD_SECONDS, settings.NEON_AUDIO_MAX_RECORD_SECONDS,
    ) == (False, "default", 16000, 5, 30)


@pytest.mark.parametrize(
    ("field", "value"),
    [("NEON_VOICE_ENABLED", "maybe"), ("NEON_MIC_DEVICE", "-1"), ("NEON_MIC_DEVICE", "USB"),
     ("NEON_MIC_DEVICE", 1.5), ("NEON_MIC_DEVICE", True), ("NEON_AUDIO_SAMPLE_RATE", 500000),
     ("NEON_AUDIO_SAMPLE_RATE", 0), ("NEON_AUDIO_RECORD_SECONDS", 31),
     ("NEON_AUDIO_RECORD_SECONDS", "nan"), ("NEON_AUDIO_RECORD_SECONDS", 0),
     ("NEON_AUDIO_MAX_RECORD_SECONDS", 61), ("NEON_AUDIO_MAX_RECORD_SECONDS", 4)],
)
def test_invalid_voice_config(field, value):
    with pytest.raises(ValidationError):
        Settings(LLM_PROVIDER="test", **{field: value})


def test_voice_config_loads_from_env_file(tmp_path, monkeypatch):
    for field in ENV_FIELDS:
        monkeypatch.delenv(field, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "LLM_PROVIDER=test\nNEON_VOICE_ENABLED=true\nNEON_MIC_DEVICE=2\nNEON_AUDIO_SAMPLE_RATE=44100\n"
        "NEON_AUDIO_RECORD_SECONDS=0.5\nNEON_AUDIO_MAX_RECORD_SECONDS=1\n",
        encoding="utf-8",
    )
    settings = load_settings(env)
    assert settings.NEON_VOICE_ENABLED
    assert settings.NEON_MIC_DEVICE == 2
    assert settings.NEON_AUDIO_SAMPLE_RATE == 44100
    assert settings.NEON_AUDIO_RECORD_SECONDS == 0.5
    assert settings.NEON_AUDIO_MAX_RECORD_SECONDS == 1
