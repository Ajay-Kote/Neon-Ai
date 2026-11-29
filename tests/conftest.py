from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import main
from neon.core import config
from neon.voice import cli, wake


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if config.option.basetemp is None:
        temporary = TemporaryDirectory(prefix="neon-pytest-")
        config.add_cleanup(temporary.cleanup)
        config.option.basetemp = str(Path(temporary.name) / "cases")


@pytest.fixture(autouse=True)
def isolate_local_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "TRUST_FILE", tmp_path / "voice-trust.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    monkeypatch.setattr(wake, "MODEL_DIR", tmp_path / "wake")
    for name in config.ENV_FIELDS:
        monkeypatch.delenv(name, raising=False)
