"""Terminal controls for microphone diagnostics and opt-in transcription."""

import re

from neon.core.config import STT_LANGUAGES, STTLanguage
from neon.voice.audio import AudioRecorder
from neon.voice.devices import list_input_devices
from neon.voice.errors import AudioError
from neon.voice.models import Recording
from neon.voice.stt import create_stt_provider
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionError

CLOUD_NOTICE = (
    "NEON: Cloud transcription sends microphone audio to Groq over the internet. "
    "Audio leaves this computer, and network access is required. Usage is subject to the Groq organization's "
    "quotas and billing settings. NEON does not store raw audio locally."
)


class VoiceCommands:
    def __init__(self, settings, console):
        self.settings = settings
        self.console = console
        self.recorder = AudioRecorder(settings)
        self.cloud_consent = CloudConsent()
        self.language: STTLanguage = settings.NEON_STT_LANGUAGE

    def close(self) -> None:
        self.cloud_consent.revoke()
        self.recorder.set_enabled(False)

    def handle(self, command: str) -> None:
        try:
            if command in ("on", "off"):
                if command == "off":
                    self.close()
                else:
                    self.recorder.set_enabled(True)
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
            elif command == "transcribe" or command.startswith("transcribe "):
                self._transcribe(command.split()[1:])
            elif command == "stt" or command.startswith("stt "):
                self._stt(command.removeprefix("stt").strip())
            else:
                self.console.print("Use /voice status, devices, test, on, off, stt or transcribe.")
        except (AudioError, TranscriptionError) as exc:
            self.console.print(str(exc), markup=False, highlight=False, style="yellow")

    def _record(self, seconds: float | None = None) -> Recording:
        options = {} if seconds is None else {"seconds": seconds}
        recording = self.recorder.record(
            before_start=lambda seconds: self.console.print(
                f"NEON: Recording for {seconds:g} seconds. Press Ctrl+C to cancel."
            ),
            **options,
        )
        self.console.print("NEON: Recording completed.")
        return recording

    def _test(self) -> None:
        recording = self._record()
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

    def _stt(self, command: str) -> None:
        if command == "status":
            key = self.settings.GROQ_API_KEY
            configured = key is not None and bool(key.get_secret_value().strip())
            self.console.print(
                f"STT provider: {self.settings.NEON_STT_PROVIDER}\n"
                f"Model: {self.settings.NEON_STT_MODEL}\n"
                f"Language preference: {self.language}\n"
                f"Cloud permitted by configuration: {'Yes' if self.settings.NEON_STT_CLOUD_ENABLED else 'No'}\n"
                f"Cloud authorized for this session: {'Yes' if self.cloud_consent.granted else 'No'}\n"
                f"API key configured: {'Yes' if configured else 'No'}\n"
                "Free-only policy: On (Free-plan confirmation required each session)\n"
                f"Network timeout: {self.settings.NEON_STT_TIMEOUT_SECONDS:g} seconds"
            )
        elif command == "on":
            self._authorize_cloud()
        elif command == "off":
            self.cloud_consent.revoke()
            self.console.print("Cloud transcription authorization revoked.")
        else:
            action, _, language = command.partition(" ")
            language = language.strip()
            if action == "language" and language in STT_LANGUAGES:
                self.language = language
                self.console.print(f"Transcription language preference: {self.language}.")
            else:
                self.console.print(f"Use /voice stt status, on, off or language <{'|'.join(STT_LANGUAGES)}>.")

    def _authorize_cloud(self) -> None:
        self.cloud_consent.revoke()
        create_stt_provider(self.settings).validate_configuration()
        self.console.print(CLOUD_NOTICE)
        try:
            free_plan = self.console.input(
                "Have you verified in Groq Console that this API key's organization is on the Free plan? [y/N] "
            ).strip().lower() in ("y", "yes")
            if not free_plan:
                self.console.print("Cloud transcription remains disabled. Confirm the organization's Free plan first.")
                return
            upload = self.console.input(
                "Allow microphone audio uploads to Groq for this session? [y/N] "
            ).strip().lower() in ("y", "yes")
        except (KeyboardInterrupt, EOFError):
            self.console.print("\nCloud transcription authorization cancelled.")
            return
        self.cloud_consent.grant(free_plan_confirmed=free_plan, upload_approved=upload)
        self.console.print(
            "Cloud transcription enabled for this session." if upload else "Cloud transcription remains disabled."
        )

    def _transcribe(self, arguments: list[str]) -> None:
        seconds = self._transcription_seconds(arguments)
        if not self.recorder.enabled:
            raise AudioError("Voice is disabled. Use /voice on to enable recording for this session.")
        self.cloud_consent.require()
        provider = create_stt_provider(self.settings)
        provider.validate_configuration()
        try:
            audio = TranscriptionAudio(
                recording=self._record(seconds), max_seconds=self.settings.NEON_AUDIO_MAX_RECORD_SECONDS,
            )
            self.console.print(f"NEON: Transcribing using {provider.name} {provider.model}...")
            try:
                result = provider.transcribe(audio, language=self.language, consent=self.cloud_consent)
            finally:
                del audio
        except KeyboardInterrupt:
            raise TranscriptionError("Transcription cancelled locally. Groq may already have received the audio.") from None
        # Render remote text literally and remove terminal control characters.
        transcript = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", result.display_text)
        self.console.print(f"Transcript: {transcript}", markup=False, highlight=False)
        self.console.print(
            f"Provider: {result.provider}\nModel: {result.model}\nLanguage preference: {result.requested_language}\n"
            f"Audio duration: {result.audio_duration:.2f} seconds\n"
            f"Transcription latency: {result.latency_seconds:.2f} seconds"
        )
        if result.normalization_latency_seconds is not None:
            status = (
                "failed (showing original transcript)" if result.normalization_status == "failed"
                else result.normalization_status
            )
            self.console.print(
                f"Normalization: {status}\n"
                f"Normalization latency: {result.normalization_latency_seconds * 1000:.2f} ms"
            )

    def _transcription_seconds(self, arguments: list[str]) -> float | None:
        if not arguments:
            return None
        if len(arguments) != 2 or arguments[0] != "--seconds":
            raise AudioError("Use /voice transcribe [--seconds SECONDS].")
        maximum = self.settings.NEON_AUDIO_MAX_RECORD_SECONDS
        message = f"Recording duration must be between 0.1 and {maximum:g} seconds."
        try:
            seconds = float(arguments[1])
        except ValueError:
            raise AudioError(message) from None
        if not 0.1 <= seconds <= maximum:
            raise AudioError(message)
        return seconds
