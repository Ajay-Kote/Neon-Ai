from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.voice import devices
from neon.voice.errors import AudioError


@pytest.fixture
def backend():
    backend = Mock(default=SimpleNamespace(device=(2, 1)))
    backend.query_devices.return_value = [
        dict(name="USB microphone", max_input_channels=1, default_samplerate=16000),
        dict(name="Speakers", max_input_channels=0, default_samplerate=48000),
        dict(name="Built-in microphone", max_input_channels=2, default_samplerate=48000),
    ]
    return backend


def test_discovery_and_selection(backend):
    inputs = devices.list_input_devices(backend)
    assert inputs == [
        devices.InputDevice(0, "USB microphone", 1, 16000, False),
        devices.InputDevice(2, "Built-in microphone", 2, 48000, True),
    ]
    assert devices.select_input_device(backend, "default") == inputs[1]
    assert devices.select_input_device(backend, 0) == inputs[0]
    backend.RawInputStream.assert_not_called()


@pytest.mark.parametrize("selection", [1, 9, -1, True, "missing"])
def test_invalid_or_unavailable_device(backend, selection):
    with pytest.raises(AudioError):
        devices.select_input_device(backend, selection)


def test_no_default_does_not_fallback(backend):
    backend.default.device = (-1, 1)
    assert not any(device.is_default for device in devices.list_input_devices(backend))
    with pytest.raises(AudioError, match="No default microphone"):
        devices.select_input_device(backend, "default")
    assert devices.select_input_device(backend, 0).index == 0


def test_unsupported_format(backend):
    device = devices.select_input_device(backend, "default")
    backend.check_input_settings.side_effect = RuntimeError("Invalid sample rate")
    with pytest.raises(AudioError, match=r"16000 Hz.*48000 Hz"):
        devices.validate_input_format(backend, device, 16000)


@pytest.mark.parametrize(
    ("error", "message"),
    [(ImportError("private"), "library unavailable"), (OSError("private"), "initialize")],
)
def test_lazy_load_error(monkeypatch, error, message):
    monkeypatch.setattr(devices, "import_module", Mock(side_effect=error))
    with pytest.raises(AudioError, match=message) as exc:
        devices.list_input_devices()
    assert "private" not in str(exc.value)


def test_enumeration_failure(backend):
    backend.query_devices.side_effect = RuntimeError("private")
    with pytest.raises(AudioError, match="Could not list microphones"):
        devices.list_input_devices(backend)
