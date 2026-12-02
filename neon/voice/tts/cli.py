"""Explicit terminal consent and controls for speech output."""

from importlib.util import find_spec
from dataclasses import replace
import sys
from time import monotonic, perf_counter

from pydantic import ValidationError

from neon.core.config import Settings, TTSLanguage, TTSProviderName
from neon.utils.timing import note
from neon.voice.tts.base import SpeechError, SpeechOptions, SpeechResult
from neon.voice.tts.language import ReplyLanguage, resolve_reply_language
from neon.voice.tts.service import SpeechJobs, SpeechService

TTS_HELP = """\
/voice tts on | off | status | providers | voices | test | stop | help
/voice tts provider <edge|sapi>
/voice tts language <auto|en|hi|hinglish>
/voice tts voice <auto|voice-id>
/voice tts rate <-50 to 50>
/voice tts volume <0 to 100>
/voice tts pitch <-50 to 50>  (Edge only, in Hz)
/voice speak <text>"""

CLOUD_NOTICE = (
    "Microsoft Edge's online speech service receives the text you ask NEON to speak. "
    "The text leaves this computer and internet access is required. Service availability and usage conditions may change."
)
SAMPLES = {
    "auto": "Hello, I am Neon, your personal AI assistant. How can I help you today?",
    "en": "Hello, I am Neon, your personal AI assistant. How can I help you today?",
    "hi": "नमस्ते, मैं नियोन हूँ। मैं आपकी सहायता कैसे कर सकता हूँ?",
    "hinglish": "Hello, main Neon hoon. Aaj main aapki kya help kar sakta hoon?",
}
OPTION_ERRORS = {
    "language": "Choose auto, en, hi or hinglish.",
    "voice": "Use auto or a voice ID from /voice tts voices.",
    "rate": "TTS rate must be a whole number from -50 to 50.",
    "volume": "TTS volume must be a whole number from 0 to 100.",
    "pitch": "TTS pitch must be a whole number from -50 to 50 Hz.",
}
class TTSCommands:
    def __init__(self, settings: Settings, console, service: SpeechService | None = None) -> None:
        self.settings = settings
        self.console = console
        self.service = service if service is not None else SpeechService(settings)
        self.jobs = SpeechJobs(self._print)
        self.enabled = settings.NEON_TTS_ENABLED
        self.cloud_authorized = False
        self.provider = settings.NEON_TTS_PROVIDER
        self.last_reply_voice: str | None = None
        self.last_reply_selection: str | None = None
        self.voice_source = "configuration"
        self._explicit_voice = "NEON_TTS_VOICE" in settings.model_fields_set
        self.options = SpeechOptions(
            language=settings.NEON_TTS_LANGUAGE, voice=settings.NEON_TTS_VOICE, rate=settings.NEON_TTS_RATE,
            volume=settings.NEON_TTS_VOLUME, pitch=settings.NEON_TTS_PITCH, timeout=settings.NEON_TTS_TIMEOUT_SECONDS,
        )

    def _print(self, message: str) -> None:
        self.console.print(message, markup=False, highlight=False)

    def disable(self) -> None:
        self.cloud_authorized = self.enabled = False
        self.jobs.stop()

    def close(self) -> None:
        self.disable()
        self.jobs.wait(2)

    def handle(self, command: str) -> None:
        action, _, value = command.partition(" ")
        value = value.strip()
        try:
            if action in OPTION_ERRORS:
                self._set_option(action, value)
            elif action == "provider":
                self._select_provider(value)
            elif value or action in ("", "help"):
                self._print(TTS_HELP)
            elif action == "status":
                self._status()
            elif action == "providers":
                self._providers()
            elif action == "voices":
                self._voices()
            elif action == "on":
                self._enable()
            elif action == "off":
                self.disable()
                self._print("TTS disabled and online authorization revoked.")
            elif action == "stop":
                self._print("Stopping TTS." if self.jobs.stop() else "No active TTS job.")
            elif action == "test":
                self.speak(SAMPLES[self.options.language])
            else:
                self._print(TTS_HELP)
        except SpeechError as exc:
            self._print(str(exc))

    def _enable(self) -> None:
        if self.service.providers[self.provider].capabilities.online and not self.cloud_authorized:
            self.service.check_access(self.provider, cloud_authorized=True)  # Check the configuration gate first.
            self._print(CLOUD_NOTICE)
            try:
                allowed = self.console.input("Allow online TTS for this session? [y/N] ").strip().lower() in ("y", "yes")
            except (KeyboardInterrupt, EOFError):
                allowed = False
            if not allowed:
                self._print("Online TTS authorization declined.")
                return
            self.cloud_authorized = True
        self.enabled = True
        self._print("TTS enabled for this session.")

    def _select_provider(self, value: str) -> None:
        if value not in ("edge", "sapi"):
            raise SpeechError("Choose edge or sapi.")
        provider: TTSProviderName = value
        if provider != self.provider:
            if self.options.pitch and not self.service.providers[provider].capabilities.pitch:
                raise SpeechError("Set pitch to 0 before switching to SAPI.")
            self.jobs.stop()
            self.cloud_authorized = False
            self.provider = provider
            self.last_reply_voice = None
            self.last_reply_selection = None
            self.voice_source = "configuration"
            self.options = self.options.model_copy(update={"voice": "auto"})
            self._explicit_voice = False
            self._print(f"TTS provider set to {provider}. Voice selection reset to auto.")
        else:
            self._print(f"TTS provider is {provider}.")

    def _set_option(self, name: str, value: str) -> None:
        try:
            options = SpeechOptions.model_validate({**self.options.model_dump(), name: value})
        except ValidationError:
            raise SpeechError(OPTION_ERRORS[name]) from None
        if name == "pitch" and options.pitch and not self.service.providers[self.provider].capabilities.pitch:
            raise SpeechError("Windows SAPI does not support pitch control. Use 0 or switch to Edge.")
        self.options = options
        if name == "voice":
            self._explicit_voice = True
            self.voice_source = "session command"
        self._print(f"TTS {name} set to {getattr(options, name)}.")

    def restore_voice(self, voice: str) -> None:
        self.options = self.options.model_copy(update={"voice": voice})
        self._explicit_voice = True
        self.voice_source = "trusted settings"

    def _status(self) -> None:
        options = self.options
        pitch = f"{options.pitch:+d} Hz" if self.service.providers[self.provider].capabilities.pitch else "unsupported"
        fallback = "enabled (Edge to SAPI)" if self.settings.NEON_TTS_OFFLINE_FALLBACK_ENABLED else "disabled"
        self._print(
            f"TTS: {'enabled' if self.enabled else 'disabled'} | Provider: {self.provider}\n"
            f"Cloud authorized: {'Yes' if self.cloud_authorized else 'No'} | "
            f"Cloud permitted: {'Yes' if self.settings.NEON_TTS_CLOUD_ENABLED else 'No'}\n"
            f"Language: {options.language} | Voice: {options.voice}\n"
            f"Manual voice override: {'off' if options.voice == 'auto' else f'on ({self.voice_source})'}\n"
            f"Voice preference source: {self.voice_source}\n"
            f"Last reply voice selection: {self.last_reply_selection or 'none'}\n"
            f"Rate: {options.rate:+d} | Volume: {options.volume}% | Pitch: {pitch}\n"
            f"Edge playback: {'streaming' if self.settings.NEON_TTS_STREAMING_ENABLED else 'buffered'} | "
            f"Prebuffer: {self.settings.NEON_TTS_PREBUFFER_MS} ms\n"
            f"Playback: {self.jobs.status} | Offline fallback: {fallback} | Network timeout: {options.timeout} s"
        )

    def _providers(self) -> None:
        for name, provider in self.service.providers.items():
            caps = provider.capabilities
            installed = (
                find_spec("edge_tts") is not None if caps.online
                else sys.platform == "win32" and find_spec("win32com") is not None
            )
            self._print(
                f"{name} | {'online' if caps.online else 'offline'} | Rate and volume | "
                f"Pitch: {'Yes' if caps.pitch else 'No'} | Client installed: {'Yes' if installed else 'No'}"
            )

    def _voices(self) -> None:
        provider, timeout, authorized = self.provider, self.options.timeout, self.cloud_authorized
        self.service.check_access(provider, authorized)

        def list_voices(cancel, phase):
            voices = self.service.voices(provider, timeout, authorized, cancel)
            cancel.check()
            if not voices:
                self._print("No voices found for this provider.")
            for voice in voices:
                cancel.check()
                self._print(f"{voice.id} | {voice.name} | {', '.join(voice.locales)} | {voice.gender or 'Unknown'}")

        self.jobs.start(list_voices, "listing voices")

    def speak(self, text: str) -> None:
        try:
            self.start_speech(text)
        except SpeechError as exc:
            self._print(str(exc))

    @property
    def reply_voice(self) -> str:
        if self.provider == "edge" and self.options.voice == "auto" and not self._explicit_voice:
            return self._reply_options("en").voice
        return self.options.voice

    def _reply_options(self, language: TTSLanguage, *, automatic: bool = False) -> SpeechOptions:
        if not automatic and self.options.language != "auto":
            language = self.options.language
        voice = "auto" if automatic else self.options.voice
        if self.provider == "edge" and voice == "auto":
            voice = {"en": self.settings.NEON_TTS_VOICE_EN, "hi": self.settings.NEON_TTS_VOICE_HI,
                     "hinglish": self.settings.NEON_TTS_VOICE_HINGLISH}.get(language, self.settings.NEON_TTS_VOICE_EN)
        return self.options.model_copy(update={"voice": voice, "language": language})

    def start_speech(self, text: str, *, reply=False, reply_language: ReplyLanguage | None = None,
                     phase_changed=None, finished=None, automatic: bool = False,
                     queue_if_busy: bool = False, timeout: int | None = None) -> None:
        if not self.enabled and not (automatic and self.provider == "sapi"):
            raise SpeechError("TTS is disabled. Use /voice tts on.")
        provider, options, authorized = self.provider, self.options, self.cloud_authorized
        self.service.check_access(provider, authorized)
        if reply:
            language = reply_language or resolve_reply_language("", text)
            options = self._reply_options(language.selected, automatic=automatic)
            self._record_reply_options(options, language)
        if timeout is not None:
            options = options.model_copy(update={"timeout": min(timeout, options.timeout)})

        def run(cancel, phase):
            def update(status):
                cancel.check()
                phase(status)
                if phase_changed is not None:
                    phase_changed(status)
                if status == "starting offline fallback":
                    self._print("Edge TTS failed. Trying the configured offline SAPI fallback.")

            result = self.service.speak(provider, text, options, authorized, cancel, update)
            if finished is None:
                self._show_result(result)
            return result

        self.jobs.start(run, "preparing", finished=finished, queue_if_busy=queue_if_busy)

    def start_streamed_reply(self, first: str, next_text, *, reply_language: ReplyLanguage | None = None,
                             phase_changed, finished) -> None:
        if not self.enabled or self.provider != "edge" or not self.settings.NEON_TTS_STREAMING_ENABLED:
            raise SpeechError("Incremental speech requires enabled streaming Edge TTS.")
        provider, authorized = self.provider, self.cloud_authorized
        self.service.check_access(provider, authorized)
        language = reply_language or resolve_reply_language("", first)
        options = self._reply_options(language.selected)
        self._record_reply_options(options, language)

        def run(cancel, phase):
            started = monotonic()

            def update(status):
                phase(status)
                phase_changed(status)

            first_result = self.service.speak(provider, first, options, authorized, cancel, update, allow_fallback=False)
            first_ended = perf_counter()
            tail = next_text(cancel)
            if tail:
                pinned = options.model_copy(update={"voice": first_result.playback.voice.id})
                second = self.service.speak(provider, tail, pinned, authorized, cancel, update, allow_fallback=False)
                playback = replace(
                    first_result.playback,
                    playback_seconds=first_result.playback.playback_seconds + second.playback.playback_seconds,
                )
            else:
                playback = first_result.playback
            return replace(
                first_result, playback=replace(playback, first_segment_ended_at=first_ended),
                total_seconds=monotonic() - started,
            )

        self.jobs.start(run, "preparing", finished=finished)

    def _record_reply_options(self, options: SpeechOptions, language: ReplyLanguage) -> None:
        manual = self.options.voice != "auto"
        reason = (f"manual voice from {self.voice_source}" if manual else
                  "manual TTS language" if self.options.language != "auto" else language.reason)
        self.last_reply_voice = options.voice
        self.last_reply_selection = (
            f"{options.voice} ({options.language}) | Response · Detected language: {language.detected} | "
            f"Reason: {reason} | Manual voice override: {'on' if manual else 'off'} | "
            f"Detected query language: {language.query_detected}"
        )
        note("TTS selected voice", self.last_reply_selection)

    def _show_result(self, result: SpeechResult) -> None:
        playback = result.playback
        fallback = " (offline fallback)" if result.used_fallback else ""
        synthesis = (
            f"Synthesis: {playback.synthesis_seconds:.3f} s | First audio received: {playback.first_audio_seconds:.3f} s"
            if playback.synthesis_seconds is not None and playback.first_audio_seconds is not None
            else "Synthesis and first audio timing unavailable separately with SAPI."
        )
        self._print(
            f"TTS completed using {result.provider}{fallback} | Voice: {playback.voice.id}\n"
            f"Preparation: {result.preparation_seconds:.3f} s | Playback: {playback.playback_seconds:.3f} s | "
            f"Total: {result.total_seconds:.3f} s\n{synthesis}"
        )
        if (
            playback.playback_start_seconds is not None and playback.first_decoded_seconds is not None
            and playback.synthesis_seconds is not None
        ):
            self._print(
                f"First decoded PCM: {playback.first_decoded_seconds:.3f} s | "
                f"Playback start: {playback.playback_start_seconds:.3f} s | "
                f"First PCM delivered: {f'{playback.first_pcm_seconds:.3f} s' if playback.first_pcm_seconds is not None else 'unavailable'}\n"
                f"Playback started before synthesis completed: "
                f"{'Yes' if playback.playback_start_seconds < playback.synthesis_seconds else 'No'} | "
                f"Underruns: {playback.underruns}"
            )
