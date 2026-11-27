"""Discover and validate local PortAudio input devices."""

from dataclasses import dataclass
from importlib import import_module

from neon.voice.errors import AudioError, backend_error


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    input_channels: int
    default_sample_rate: float
    is_default: bool


def load_backend():
    try:
        return import_module("sounddevice")
    except ImportError:
        raise AudioError("Audio library unavailable. Install the dependencies from requirements.txt.") from None
    except Exception:
        raise AudioError("Could not initialize the audio backend. Check the sounddevice installation and audio drivers.") from None


def list_input_devices(backend=None) -> list[InputDevice]:
    if backend is None:
        backend = load_backend()
    try:
        default_index = backend.default.device[0]
        return [
            InputDevice(index, device["name"], device["max_input_channels"], device["default_samplerate"],
                        index == default_index)
            for index, device in enumerate(backend.query_devices())
            if device["max_input_channels"] > 0
        ]
    except Exception as exc:
        raise backend_error(exc, "Could not list microphones. Check your Windows audio settings and drivers.") from None


def select_input_device(backend, selection: str | int) -> InputDevice:
    if selection != "default" and (type(selection) is not int or selection < 0):
        raise AudioError("Use default or a non-negative microphone index from /voice devices.")
    devices = list_input_devices(backend)
    for device in devices:
        if device.index == selection or (selection == "default" and device.is_default):
            return device
    if selection == "default":
        raise AudioError("No default microphone. Set one in Windows Sound settings or choose an input index.")
    raise AudioError(f"Microphone index {selection} is unavailable. Check /voice devices and update NEON_MIC_DEVICE.")


def validate_input_format(backend, device: InputDevice, sample_rate: int) -> None:
    try:
        backend.check_input_settings(device=device.index, channels=1, dtype="int16", samplerate=sample_rate)
    except Exception as exc:
        raise backend_error(
            exc, f"Microphone format check failed for mono PCM 16-bit at {sample_rate} Hz. "
            f"Try its reported default rate ({device.default_sample_rate:g} Hz) or another input device."
        ) from None
