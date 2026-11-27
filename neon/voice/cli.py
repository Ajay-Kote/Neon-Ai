"""Terminal controls for local microphone diagnostics."""

from neon.voice.audio import AudioRecorder
from neon.voice.devices import list_input_devices
from neon.voice.errors import AudioError


class VoiceCommands:
    def __init__(self, settings, console):
        self.settings = settings
        self.console = console
        self.recorder = AudioRecorder(settings)

    def handle(self, command: str) -> None:
        try:
            if command in ("on", "off"):
                self.recorder.set_enabled(command == "on")
                state = "enabled" if self.recorder.enabled else "disabled"
                self.console.print(f"Voice {state} for this session.")
            elif command == "status":
                state = "enabled" if self.recorder.enabled else "disabled"
                self.console.print(
                    f"Voice {state} | Microphone {self.settings.NEON_MIC_DEVICE} | "
                    f"{self.settings.NEON_AUDIO_SAMPLE_RATE} Hz | Mono PCM 16-bit\n"
                    f"Recording {self.settings.NEON_AUDIO_RECORD_SECONDS:g} seconds | "
                    f"Maximum {self.settings.NEON_AUDIO_MAX_RECORD_SECONDS:g} seconds"
                )
            elif command == "devices":
                devices = list_input_devices()
                if not devices:
                    self.console.print("No input devices found. Check Windows Sound and microphone privacy settings.")
                for device in devices:
                    default = " (default)" if device.is_default else ""
                    self.console.print(
                        f"{device.index}: {device.name}{default} | {device.input_channels} input channels | "
                        f"{device.default_sample_rate:g} Hz reported default", markup=False, highlight=False,
                    )
                if devices and not any(device.is_default for device in devices):
                    self.console.print("No default microphone is configured.")
            elif command == "test":
                self._test()
            else:
                self.console.print("Use /voice status, devices, test, on or off.")
        except AudioError as exc:
            self.console.print(str(exc), markup=False, highlight=False, style="yellow")

    def _test(self) -> None:
        recording = self.recorder.record(
            before_start=lambda seconds: self.console.print(
                f"NEON: Recording for {seconds:g} seconds. Press Ctrl+C to cancel."
            )
        )
        self.console.print("NEON: Recording completed.")
        diagnostics = recording.diagnostics()
        self.console.print(
            f"Duration: {recording.duration:.2f} seconds\n"
            f"Sample rate: {recording.sample_rate} Hz\n"
            f"Channels: {recording.channels}\n"
            f"Audio format: PCM {recording.sample_width * 8}-bit\n"
            f"Samples: {recording.sample_count}\n"
            f"Audio size: {recording.size_bytes} bytes\n"
            f"Peak amplitude: {diagnostics.peak}\n"
            f"RMS amplitude: {diagnostics.rms:.2f}\n"
            f"Silence or low signal: {'Yes' if diagnostics.low_signal else 'No'}\n"
            f"Clipping (PCM limit reached): {'Yes' if diagnostics.clipping else 'No'}"
        )
