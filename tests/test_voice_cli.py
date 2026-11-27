from array import array
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.llm.base import LLMResponse
from neon.voice import audio, cli
from neon.voice.devices import InputDevice
from neon.voice.errors import RecordingCancelled
from neon.voice.models import Recording


def run_cli(monkeypatch, commands, *, enabled=False):
    console = Mock()
    console.input.side_effect = commands
    provider = Mock(model="test", generate=Mock(return_value=LLMResponse(text="Text response")))
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "LLMRouter", lambda: Mock(create=Mock(return_value=provider)))
    monkeypatch.setattr(
        main, "load_settings", lambda: Settings(LLM_PROVIDER="test", NEON_VOICE_ENABLED=enabled),
    )
    assert main.main() == 0
    provider.close.assert_called_once()
    return "\n".join(call.args[0] for call in console.print.call_args_list), provider


@pytest.mark.parametrize("enabled", [False, True])
def test_text_and_status_never_initialize_microphone(monkeypatch, enabled):
    backend = Mock()
    devices = Mock()
    monkeypatch.setattr(audio, "load_backend", backend)
    monkeypatch.setattr(cli, "list_input_devices", devices)
    output, provider = run_cli(
        monkeypatch, ["/voice status", "/voice on", "/voice off", "/voice test", "Hello", "/exit"],
        enabled=enabled,
    )
    assert f"Voice {'enabled' if enabled else 'disabled'} | Microphone default" in output
    assert "Use /voice on" in output
    assert "Text response" in output
    provider.generate.assert_called_once()
    backend.assert_not_called()
    devices.assert_not_called()


def test_discovery_and_test_are_local_commands(monkeypatch):
    monkeypatch.setattr(cli, "list_input_devices", lambda: [InputDevice(2, "USB Mic", 1, 48000, True)])
    recorder = Mock()

    def record(*, before_start):
        before_start(5)
        return Recording(16000, array("h", [0, 32767]).tobytes())

    recorder.record.side_effect = record
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    output, provider = run_cli(monkeypatch, ["/voice devices", "/voice on", "/voice test", "/voice off", "/exit"])
    assert "2: USB Mic (default) | 1 input channels | 48000 Hz" in output
    assert output.index("Recording for 5 seconds") < output.index("Recording completed")
    assert "Audio size: 4 bytes" in output
    assert "Peak amplitude: 32767" in output
    assert "Clipping (PCM limit reached): Yes" in output
    assert [call.args for call in recorder.set_enabled.call_args_list] == [(True,), (False,), (False,)]
    provider.generate.assert_not_called()


def test_cancelled_test_returns_to_prompt(monkeypatch):
    recorder = Mock()
    recorder.record.side_effect = RecordingCancelled("Recording cancelled.")
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    output, provider = run_cli(monkeypatch, ["/voice test", "Hello", "/exit"], enabled=True)
    assert "Recording cancelled." in output
    assert "Recording completed" not in output
    provider.generate.assert_called_once()
