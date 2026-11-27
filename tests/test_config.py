import traceback

import pytest

from neon.core.config import ENV_FIELDS, ConfigurationError, load_settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for field in ENV_FIELDS:
        monkeypatch.delenv(field, raising=False)


def test_loads_env_with_process_override(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=private-key\nGEMINI_MODEL=models/gemini-example\n", encoding="utf-8")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    settings = load_settings(env)
    assert settings.LLM_PROVIDER == "gemini"
    assert settings.GEMINI_MODEL == "models/gemini-example"
    assert settings.LOG_LEVEL == "DEBUG"
    assert settings.GEMINI_API_KEY.get_secret_value() == "private-key"
    assert "private-key" not in repr(settings)
    assert "private-key" not in settings.model_dump_json()


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({}, "GEMINI_API_KEY"),
        ({"GEMINI_API_KEY": "private-key"}, "GEMINI_MODEL"),
        ({"GEMINI_API_KEY": "private-key", "GEMINI_MODEL": "private-key"}, "GEMINI_MODEL"),
        ({"LOG_LEVEL": "private-key"}, "LOG_LEVEL"),
        ({"LLM_PROVIDER": "private key"}, "LLM_PROVIDER"),
    ],
)
def test_validation_does_not_expose_inputs(tmp_path, monkeypatch, values, field):
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError, match=field) as exc:
        load_settings(tmp_path / ".env")
    formatted = "".join(traceback.format_exception(exc.value))
    assert "private-key" not in formatted
    assert "private key" not in formatted
