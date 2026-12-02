"""Terminal controls for microphone diagnostics and opt-in transcription."""

import asyncio
from collections.abc import Callable
import json
from math import isfinite
from secrets import token_hex
from threading import Event

from neon.core.config import STT_LANGUAGES, STTLanguage, WAKE_THRESHOLD_MAX, WAKE_THRESHOLD_MIN
from neon.utils.timing import note
from neon.voice.audio import AudioRecorder
from neon.voice.barge import BargeMetrics
from neon.voice.devices import list_input_devices
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording
from neon.voice.pipeline import State, VoiceAnswer, VoicePipeline, display_transcript
from neon.voice.response_formatter import format_spoken_response
from neon.voice.stt import create_stt_provider
from neon.voice.stt.authorization import CLOUD_NOTICE as STT_NOTICE, request_cloud_consent
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionError
from neon.voice.stt.groq import GroqSpeechToText, timeout_summary
from neon.voice.trust import TRUST_FILE, TrustError, VoiceTrust, permission_scopes, read_trust, write_trust
from neon.voice.tts.base import SpeechError
from neon.voice.tts.cli import CLOUD_NOTICE as EDGE_NOTICE, TTSCommands
from neon.voice.tts.language import resolve_reply_language
from neon.voice.vad import SUPPORTED_RATES, NoSpeechDetected
from neon.voice.wake import RATE, WakeCalibration, WakeCapture, WakeDiagnostics, load_detector, load_prompt, prompt_or_record

STOP_LISTENING = frozenset({
    "stop listening", "please stop listening", "neon stop listening", "neon, stop listening",
    "सुनना बंद करो", "सुनना बंद कर दो", "सुनना बंद कीजिए", "अब सुनना बंद करो",
    "sunna band karo", "suna band karo", "sunna band kar do", "sunna band kijiye", "ab sunna band karo",
})


def is_stop_listening(text: str) -> bool:
    return " ".join(text.casefold().strip(" \t\r\n.,!?।॥…\"'“”").split()) in STOP_LISTENING


class VoiceCommands:
    def __init__(self, settings, console, *, trust_path=None):
        self.settings = settings
        self.console = console
        self.recorder = AudioRecorder(settings)
        self.cloud_consent = CloudConsent()
        self._stt_session: GroqSpeechToText | None = None
        self.language: STTLanguage = settings.NEON_STT_LANGUAGE
        self.tts = TTSCommands(settings, console)
        self.vad_enabled = settings.NEON_VAD_ENABLED
        self.reply_enabled = settings.NEON_VOICE_REPLY_ENABLED
        self.continuous_enabled = False
        self.barge_enabled = False
        self._barge_metrics = BargeMetrics()
        self._followup_pending = False
        self.pipeline = VoicePipeline(
            self.tts, self._pipeline_print, max_chars=settings.NEON_VOICE_SPOKEN_MAX_CHARS,
            diagnostics=settings.NEON_VOICE_PIPELINE_DIAGNOSTICS,
        )
        self._respond: Callable[[str], str | VoiceAnswer | None] | None = None
        self._stream_respond = None
        self._model_info: Callable[[], tuple[str, str]] | None = None
        self._wake_detector = None
        self._wake_diagnostics = WakeDiagnostics(settings.NEON_WAKE_THRESHOLD)
        self._wake_debug = False
        self._voice_mode = False
        self._mode_listen = False
        self._mode_muted = False
        self._mode_reply = False
        self._mode_continuous = True
        self._mode_terminal: Callable[[Callable[[], bool]], bool] | None = None
        self._mode_cancel: Event | None = None
        self._mode_prompt = None
        self._mode_try_wake = False
        self._trust_path = TRUST_FILE if trust_path is None else trust_path
        self._saved_trust: VoiceTrust | None = None
        self._cancel_application_clarification: Callable[[], None] = lambda: None

    def bind_agent(
        self, respond: Callable[[str], str | VoiceAnswer | None], model_info: Callable[[], tuple[str, str]],
        *, stream_respond=None, cancel_application_clarification: Callable[[], None] | None = None,
    ) -> None:
        self._respond = respond
        self._model_info = model_info
        self._stream_respond = stream_respond
        if cancel_application_clarification is not None:
            self._cancel_application_clarification = cancel_application_clarification

    def _pipeline_print(self, message: str) -> None:
        self.console.print(message, markup=False, highlight=False)

    def close(self) -> None:
        self._voice_mode = False
        self.recorder.set_muted(False)
        self._wake_detector = None
        self._followup_pending = False
        self._revoke_stt()
        self.recorder.set_enabled(False)
        self.tts.close()

    def _revoke_stt(self) -> None:
        self._cancel_application_clarification()
        self.pipeline.last_transcript = None
        self.cloud_consent.revoke()
        if self._stt_session is not None:
            self._stt_session.close()
            self._stt_session = None

    def restore_trust(self, *, arm_wake: bool = True) -> None:
        try:
            saved = read_trust(self._trust_path)
        except TrustError as exc:
            self.close()
            self._pipeline_print(str(exc))
            return
        if saved is None:
            return
        scopes = permission_scopes(self.settings, saved.salt)
        invalid = {field: None for field, scope in scopes.items() if getattr(saved, field) not in (None, scope)}
        if saved.tts_voice is not None and saved.tts_voice_provider != self.tts.provider:
            invalid.update(tts_voice=None, tts_voice_provider=None)
        if saved.groq_free_plan and "groq_free_plan" not in invalid:
            try:
                create_stt_provider(self.settings).validate_configuration()
            except TranscriptionError:
                invalid.update(groq_free_plan=None, groq_upload=None)
        if saved.groq_upload and (not saved.groq_free_plan or "groq_free_plan" in invalid):
            invalid["groq_upload"] = None
        if saved.edge and "edge" not in invalid:
            try:
                self.tts.service.check_access("edge", cloud_authorized=True)
            except SpeechError:
                invalid["edge"] = None
        if saved.wake_autostart and (
            not (saved.microphone and saved.groq_allowed)
            or invalid.keys() & {"microphone", "groq_free_plan", "groq_upload"}
        ):
            invalid["wake_autostart"] = None
        self._saved_trust = saved.model_copy(update=invalid)
        if invalid:
            self._pipeline_print("Changed voice configuration invalidated affected saved permissions.")
            try:
                write_trust(self._trust_path, self._saved_trust)
            except TrustError as exc:
                self._pipeline_print(str(exc))
        self._apply_trust(self._saved_trust)
        if self._saved_trust.wake_autostart and arm_wake:
            try:
                self._arm_wake()
            except (AudioError, TranscriptionError) as exc:
                self._pipeline_print(f"Wake auto-start unavailable. {exc}")
        self._pipeline_print(self._trust_summary("Restored voice permissions", wake=bool(self._wake_detector)))

    def _apply_trust(self, saved: VoiceTrust) -> None:
        self.recorder.set_enabled(bool(saved.microphone))
        if not saved.groq_allowed:
            self._revoke_stt()
        else:
            self.cloud_consent.grant(free_plan_confirmed=True, upload_approved=True)
        if not (saved.microphone and saved.groq_allowed):
            if self._voice_mode:
                self._stop_voice_mode()
            self._wake_detector = None
        if saved.edge:
            self.tts.enabled = self.tts.cloud_authorized = True
        elif self.tts.provider == "edge":
            self.tts.disable()
        self.reply_enabled = saved.spoken_replies
        self.continuous_enabled = saved.continuous
        self.barge_enabled = saved.barge
        if saved.tts_voice is not None and saved.tts_voice_provider == self.tts.provider:
            self.tts.restore_voice(saved.tts_voice)
        if not self.reply_enabled:
            self.pipeline.stop_speech()

    def _save_trust(self, saved: VoiceTrust | None) -> None:
        write_trust(self._trust_path, saved)
        self._saved_trust = saved

    def _forget_trust(self, **updates) -> None:
        if self._saved_trust is not None:
            saved = self._saved_trust.model_copy(update=updates)
            if saved != self._saved_trust:
                self._save_trust(saved)

    def _trust_summary(self, label: str, *, wake: bool) -> str:
        saved = self._saved_trust
        flags = (("microphone", saved.microphone), ("Groq STT", saved.groq_allowed),
                 ("Free plan self-confirmed", saved.groq_free_plan),
                 ("Edge TTS", saved.edge), ("spoken replies", saved.spoken_replies),
                 ("continuous", saved.continuous), ("barge", saved.barge), ("wake auto-start", wake))
        return f"{label} | " + " | ".join(f"{name} {'on' if value else 'off'}" for name, value in flags)

    def _trust(self, action: str) -> None:
        if action == "on":
            self._configure_trust()
        elif action == "off":
            self.close()
            self.reply_enabled = False
            self.continuous_enabled = False
            self.barge_enabled = False
            self._save_trust(None)
            self._pipeline_print("Saved and active voice permissions revoked.")
        elif action == "reset":
            self._save_trust(None)
            self._pipeline_print("Saved voice permissions cleared.")
        elif action == "status":
            self._pipeline_print(self._trust_summary("Saved voice permissions", wake=bool(self._saved_trust.wake_autostart))
                                 if self._saved_trust else "No saved voice permissions.")
        else:
            self._pipeline_print("Use /voice trust on, off, status or reset.")

    def _configure_trust(self) -> None:
        def approve(prompt: str) -> bool:
            return self.console.input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes")

        saved = self._saved_trust
        salt = saved.salt if saved is not None else token_hex(32)
        scopes = permission_scopes(self.settings, salt)
        try:
            microphone = approve("Remember permission to use the configured microphone for voice commands?")
            free_plan = upload = edge = False
            if self.settings.NEON_STT_CLOUD_ENABLED:
                try:
                    create_stt_provider(self.settings).validate_configuration()
                except TranscriptionError as exc:
                    self._pipeline_print(str(exc))
                else:
                    self._pipeline_print(STT_NOTICE)
                    free_plan = approve("Have you verified yourself that this Groq key belongs to a Free-plan organization?")
                    upload = free_plan and approve(
                        "Remember permission to upload microphone recordings to Groq across restarts?"
                    )
            if self.tts.provider == self.settings.NEON_TTS_PROVIDER == "edge" and self.settings.NEON_TTS_CLOUD_ENABLED:
                self.tts.service.check_access("edge", cloud_authorized=True)
                self._pipeline_print(EDGE_NOTICE)
                edge = approve("Remember permission to send speech text to Microsoft Edge across restarts?")
            reply = approve("Remember spoken replies as enabled?")
        except (KeyboardInterrupt, EOFError):
            self._pipeline_print("Voice trust setup cancelled.")
            return
        updated = VoiceTrust(
            salt=salt, microphone=scopes["microphone"] if microphone else None,
            groq_free_plan=scopes["groq_free_plan"] if free_plan else None,
            groq_upload=scopes["groq_upload"] if upload else None,
            edge=scopes["edge"] if edge else None, spoken_replies=reply,
            continuous=self.continuous_enabled,
            barge=self.barge_enabled,
            tts_voice=self.tts.options.voice if self.tts.voice_source != "configuration" else None,
            tts_voice_provider=self.tts.provider if self.tts.voice_source != "configuration" else None,
            wake_autostart=scopes["wake_autostart"] if saved and microphone and upload
            and saved.wake_autostart == scopes["wake_autostart"] else None,
        )
        self._save_trust(updated)
        self._apply_trust(updated)
        self._pipeline_print(self._trust_summary("Saved voice permissions", wake=bool(updated.wake_autostart)))

    def handle(self, command: str) -> None:
        try:
            if command == "start":
                self._start_voice_mode()
            elif command == "stop":
                self._stop_voice_mode()
            elif command in ("on", "off"):
                if command == "off":
                    self.close()
                    self._forget_trust(microphone=None, groq_free_plan=None, groq_upload=None, edge=None, wake_autostart=None)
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
            elif command in ("ask", "ask --no-tools"):
                if self._respond is None:
                    raise AudioError("Voice conversation is unavailable in this session.")
                streaming = command == "ask --no-tools"
                if streaming and self._stream_respond is None:
                    raise AudioError("Tool-free voice streaming is unavailable in this session.")
                self._ask(lambda: self._record(vad=self.vad_enabled), streaming=streaming)
            elif command == "wake" or command.startswith("wake "):
                self._wake(command.removeprefix("wake").strip())
            elif command == "trust" or command.startswith("trust "):
                self._trust(command.removeprefix("trust").strip())
            elif command == "continuous" or command.startswith("continuous "):
                self._continuous(command.removeprefix("continuous").strip())
            elif command == "barge" or command.startswith("barge "):
                self._barge(command.removeprefix("barge").strip())
            elif command in ("reply on", "reply off"):
                self.reply_enabled = command == "reply on"
                if self._voice_mode:
                    self._mode_reply = self.reply_enabled and self._mode_speech_available()
                if not self.reply_enabled:
                    self._followup_pending = False
                    self.pipeline.stop_speech()
                self._forget_trust(spoken_replies=self.reply_enabled)
                self.console.print(f"Spoken replies {'enabled' if self.reply_enabled else 'disabled'}.")
            elif command == "pipeline status":
                self._pipeline_status()
            elif command in ("vad on", "vad off"):
                self.vad_enabled = command == "vad on"
                self._pipeline_print(f"Voice activity detection {'enabled' if self.vad_enabled else 'disabled'} for /voice ask.")
            elif command == "vad status":
                self._pipeline_print(
                    f"Voice activity detection: {'on' if self.vad_enabled else 'off'} | "
                    f"Start timeout: {self.settings.NEON_VAD_START_TIMEOUT_SECONDS:g} s | "
                    f"Trailing silence: {self.settings.NEON_VAD_TRAILING_MS} ms | "
                    f"Pre-roll: {self.settings.NEON_VAD_PREROLL_MS} ms | "
                    f"Minimum voiced audio: {self.settings.NEON_VAD_MIN_SPEECH_MS} ms | "
                    f"Hard limit: {min(self.settings.NEON_VAD_MAX_SECONDS, self.settings.NEON_AUDIO_MAX_RECORD_SECONDS):g} s"
                )
            elif command == "pipeline stop":
                self.console.print("Stopping spoken reply." if self.pipeline.stop_speech() else "No active spoken reply.")
            elif command.startswith("perf "):
                self._performance(command.removeprefix("perf ").strip())
            elif command == "transcribe" or command.startswith("transcribe "):
                self._transcribe(command.split()[1:])
            elif command == "tts" or command.startswith("tts "):
                action = command.removeprefix("tts").strip()
                provider = self.tts.provider
                self.tts.handle(action)
                if self._voice_mode and (action == "on" or action == "off" or provider != self.tts.provider):
                    self._mode_reply = action != "off" and self._mode_speech_available()
                if provider != self.tts.provider:
                    self._followup_pending = False
                    self._forget_trust(edge=None, tts_voice=None, tts_voice_provider=None)
                elif action == "off":
                    self._followup_pending = False
                    self._forget_trust(edge=None)
                elif action.startswith("voice ") and self.tts.voice_source == "session command":
                    if self.tts.options.voice == action.removeprefix("voice ").strip():
                        self._forget_trust(tts_voice=self.tts.options.voice, tts_voice_provider=self.tts.provider)
            elif command == "speak" or command.startswith("speak "):
                self.tts.speak(command.removeprefix("speak").strip())
            elif command == "stt" or command.startswith("stt "):
                self._stt(command.removeprefix("stt").strip())
            else:
                self.console.print("Use /help for voice conversation, microphone, STT and TTS commands.")
        except (AudioError, TranscriptionError, SpeechError, TrustError) as exc:
            self.console.print(str(exc), markup=False, highlight=False, style="yellow")

    def read_input(self) -> str:
        if self._voice_mode:
            try:
                return asyncio.run(self._read_voice_mode())
            except (AudioError, TranscriptionError) as exc:
                self._pipeline_print(str(exc))
                self._stop_voice_mode()
                return ""
        if self._wake_detector is None:
            return self.console.input("[bold cyan]You[/]> ").strip()
        score, reset, prompt_factory = self._wake_detector
        followup = self._followup_pending and self.continuous_enabled
        self._followup_pending = False

        def listen(stop):
            reset()
            return self._record_wake(score, stop)

        def listen_followup(stop):
            _, outcome = self.pipeline.snapshot()
            if outcome is None or not outcome.spoken_completed:
                return None
            self._require_stt()
            return self.recorder.record(speech_start_timeout=self.settings.NEON_VOICE_FOLLOWUP_SECONDS, stop=stop)

        try:
            if followup:
                result = asyncio.run(prompt_or_record(prompt_factory(), listen_followup, self._wake_ready, followup=True))
            else:
                result = asyncio.run(prompt_or_record(prompt_factory(), listen, self._wake_ready))
        except (AudioError, TranscriptionError) as exc:
            if not followup:
                self._wake_detector = None
            self._pipeline_print(str(exc))
            return ""
        except KeyboardInterrupt:
            if followup:
                self._pipeline_print("Follow-up listening stopped. Waiting for Hey NEON.")
            else:
                self._wake_detector = None
                self._pipeline_print("Wake listening disabled.")
            return ""
        if isinstance(result, Recording):
            self._ask(lambda: result, followup=followup)
            self._schedule_followup()
            return ""
        if followup and (not result or is_stop_listening(result)):
            self._pipeline_print("Waiting for Hey NEON.")
            return ""
        return result

    def _record_wake(self, score, stop: Event, *, mode: bool = False) -> Recording:
        message = "Listening · Hey NEON detected." if mode else "NEON: Hey NEON detected. Listening for your question."
        return self.recorder.record(wake_capture=WakeCapture(
            score, stop, self._wake_diagnostics,
            debug=self._pipeline_print if self._wake_debug else None,
            on_detection=lambda: self._pipeline_print(message),
        ))

    def _mode_speech_available(self) -> bool:
        if not self.tts.enabled and self.tts.provider != "sapi":
            return False
        try:
            self.tts.service.check_access(self.tts.provider, self.tts.cloud_authorized)
        except SpeechError:
            return False
        return True

    def _start_voice_mode(self) -> None:
        if self._voice_mode:
            return
        if self._respond is None:
            raise AudioError("Voice conversation is unavailable in this session.")
        self._require_stt()
        if self.settings.NEON_AUDIO_SAMPLE_RATE not in SUPPORTED_RATES:
            raise AudioError("Voice mode requires an 8000, 16000, 32000 or 48000 Hz microphone sample rate.")
        self._mode_prompt = load_prompt()
        self._mode_try_wake = self._wake_detector is None and self.settings.NEON_AUDIO_SAMPLE_RATE == RATE
        self._voice_mode = self._mode_listen = self._mode_continuous = True
        self._mode_muted = False
        self._mode_reply = self.reply_enabled and self._mode_speech_available()
        self._followup_pending = False
        speech = f"{self.tts.provider} speech" if self._mode_reply else "Text replies · TTS unavailable or unauthorized"
        self._pipeline_print(f"Voice mode · {speech} · STT language {self.language} · F8 listen · F9 mute · Esc cancel")
        if self.settings.NEON_AUDIO_SAMPLE_RATE != RATE:
            self._pipeline_print("Hey NEON standby requires 16000 Hz. F8 still works.")

    def _stop_voice_mode(self) -> None:
        self._cancel_application_clarification()
        self._voice_mode = self._mode_listen = self._mode_muted = self._followup_pending = False
        self._wake_detector = None
        self.recorder.cancel()
        self.recorder.set_muted(False)
        self.tts.jobs.stop()
        self._pipeline_print("Typed chat.")

    def confirm_in_terminal(self, confirm: Callable[[], bool]) -> bool:
        return self._mode_terminal(confirm) if self._mode_terminal is not None else confirm()

    def check_turn_cancelled(self) -> None:
        if self._mode_cancel is not None and self._mode_cancel.is_set():
            raise RecordingCancelled()

    def speak_action_preview(self, prompt: str, feedback: str) -> None:
        automatic = self._mode_cancel is not None
        if not (self._mode_reply if automatic else self.reply_enabled):
            return
        self.check_turn_cancelled()
        language = resolve_reply_language(prompt, feedback, prefer_query=True)
        speech = format_spoken_response(language.speech_text(feedback), 160)
        if not speech:
            return
        try:
            self.tts.start_speech(speech, reply=True, reply_language=language, automatic=automatic,
                                  finished=lambda result, error: None)
        except SpeechError:
            return
        while self.tts.jobs.status != "idle":
            if self._mode_cancel is not None and self._mode_cancel.is_set():
                self.tts.jobs.stop()
                break
            self.tts.jobs.wait(0.05)

    async def _read_voice_mode(self) -> str:
        from prompt_toolkit.application import run_in_terminal
        from prompt_toolkit.application.current import set_app
        from prompt_toolkit.key_binding import KeyBindings

        bindings = KeyBindings()
        cancelled = Event()
        phase = "idle"
        direct = False
        followup = False
        shown = None
        worker = None
        wake_loading = None
        loop = asyncio.get_running_loop()

        def show(state: str) -> None:
            nonlocal shown
            if shown != state:
                shown = state
                self._pipeline_print(state)

        @bindings.add("f8")
        def listen_now(_event):
            nonlocal followup
            if self._mode_muted or (phase == "capture" and (direct or followup) and not cancelled.is_set()):
                return
            self._mode_listen = True
            followup = False
            cancelled.set()
            self.tts.jobs.stop()

        @bindings.add("f9")
        def toggle_mute(_event):
            nonlocal followup
            self._mode_muted = not self._mode_muted
            self._mode_listen = followup = False
            if self._mode_muted:
                cancelled.set()
                self.tts.jobs.stop()
                show("Muted")
            self.recorder.set_muted(self._mode_muted)

        @bindings.add("escape", eager=True)
        def escape(_event):
            nonlocal followup
            self._mode_listen = followup = False
            cancelled.set()
            self._cancel_application_clarification()
            self.tts.jobs.stop()

        prompt = self._mode_prompt(key_bindings=bindings)
        typed = asyncio.create_task(prompt.prompt_async("Voice> "))

        def confirm_tool(confirm: Callable[[], bool]) -> bool:
            def read() -> bool:
                try:
                    return not cancelled.is_set() and confirm()
                except (EOFError, KeyboardInterrupt):
                    cancelled.set()
                    return False

            async def ask() -> bool:
                with set_app(prompt.app):
                    return await run_in_terminal(read)

            return asyncio.run_coroutine_threadsafe(ask(), loop).result()

        def capture_question() -> Recording:
            self._require_stt()
            if direct or followup:
                timeout = self.settings.NEON_VOICE_FOLLOWUP_SECONDS if followup else self.settings.NEON_VAD_START_TIMEOUT_SECONDS
                return self.recorder.record(speech_start_timeout=timeout, stop=cancelled)
            score, reset, _ = self._wake_detector
            reset()
            return self._record_wake(score, cancelled, mode=True)

        async def finish_wake_loading() -> None:
            nonlocal wake_loading
            try:
                self._wake_detector = await asyncio.shield(wake_loading)
            except AudioError as exc:
                self._pipeline_print(f"Wake standby unavailable. F8 still works. {exc}")
            wake_loading = None

        self._mode_terminal = confirm_tool
        try:
            while not typed.done():
                phase = "idle"
                if self._mode_muted or not self._wake_ready():
                    if self._mode_muted:
                        show("Muted")
                    await asyncio.wait((typed,), timeout=0.05)
                    continue
                if not (self._mode_listen or followup or self._wake_detector):
                    if self._mode_try_wake:
                        self._mode_try_wake = False
                        wake_loading = asyncio.create_task(asyncio.to_thread(load_detector))
                    if wake_loading is not None and wake_loading.done():
                        await finish_wake_loading()
                        continue
                    show("Standby · F8 to listen")
                    await asyncio.wait((typed,), timeout=0.05)
                    continue
                direct = self._mode_listen
                self._mode_listen = False
                cancelled = Event()
                phase = "capture"
                show("Listening" if direct or followup else "Standby · Waiting for Hey NEON")
                worker = asyncio.create_task(asyncio.to_thread(capture_question))
                await asyncio.wait((typed, worker), return_when=asyncio.FIRST_COMPLETED)
                if typed.done():
                    break
                was_followup = followup
                followup = False
                try:
                    recording = worker.result()
                except (RecordingCancelled, NoSpeechDetected):
                    continue
                except AudioError as exc:
                    if cancelled.is_set():
                        continue
                    if direct or was_followup:
                        raise
                    self._wake_detector = None
                    self._pipeline_print(f"Wake standby stopped. F8 still works. {exc}")
                    continue
                if cancelled.is_set() or self._mode_muted:
                    continue
                phase = "turn"
                shown = None
                self._mode_cancel = cancelled
                worker = asyncio.create_task(asyncio.to_thread(
                    self._ask, lambda: recording, followup=was_followup, mode_cancel=cancelled,
                ))
                await asyncio.wait((typed, worker), return_when=asyncio.FIRST_COMPLETED)
                if typed.done():
                    break
                worker.result()
                self._mode_cancel = None
                if not cancelled.is_set() and not self._mode_muted and self._mode_continuous:
                    # Playback completion determines whether the next capture is a follow-up.
                    while not typed.done() and not cancelled.is_set() and not self._mode_muted and not self._wake_ready():
                        await asyncio.wait((typed,), timeout=0.05)
                    _, outcome = self.pipeline.snapshot()
                    followup = bool(not cancelled.is_set() and not self._mode_muted and outcome and (
                        outcome.spoken_completed or (not self._mode_reply and outcome.description in {
                            "Completed (text only)", "Verified (text only)",
                        })
                    ))
            return typed.result().strip()
        finally:
            cancelled.set()
            typed.cancel()
            await asyncio.gather(typed, *([worker] if worker is not None else []), return_exceptions=True)
            self._mode_terminal = None
            self._mode_cancel = None
            if wake_loading is not None:
                await finish_wake_loading()

    def _schedule_followup(self) -> None:
        state, outcome = self.pipeline.snapshot()
        self._followup_pending = (
            self._wake_detector is not None and self.continuous_enabled and self.reply_enabled and self.tts.enabled
            and (state != State.IDLE or (outcome is not None and outcome.spoken_completed))
        )

    def _barge(self, action: str) -> None:
        if action in ("on", "off"):
            self.barge_enabled = action == "on"
            self._forget_trust(barge=self.barge_enabled)
        elif action == "interrupt":
            if not self.barge_enabled:
                raise AudioError("Manual interruption is disabled. Use /voice barge on first.")
            if self._respond is None:
                raise AudioError("Voice conversation is unavailable in this session.")
            self._followup_pending = False
            self._barge_metrics.cancel(self.tts.jobs)
            if not self._wake_ready():
                raise AudioError("The prior voice turn is still closing. Try again when it finishes.")
            self._ask(lambda: self._record(vad=True))
            self._schedule_followup()
            return
        elif action != "status":
            self._pipeline_print("Use /voice barge on, off, status or interrupt.")
            return
        state = "enabled" if self.barge_enabled else "disabled"
        self._pipeline_print(f"Manual barge-in {state}. Use /voice barge interrupt during speech.\n"
                             f"{self._barge_metrics.describe()}")

    def _continuous(self, action: str) -> None:
        if action in ("on", "off"):
            self.continuous_enabled = action == "on"
            if self._voice_mode:
                self._mode_continuous = self.continuous_enabled
            if not self.continuous_enabled:
                self._followup_pending = False
            self._forget_trust(continuous=self.continuous_enabled)
        elif action != "status":
            self._pipeline_print("Use /voice continuous on, off or status.")
            return
        scope = "saved" if self._saved_trust is not None else "this session"
        state = "on" if self.continuous_enabled else "off"
        self._pipeline_print(f"Continuous conversation {state} ({scope}) | "
                             f"Follow-up window {self.settings.NEON_VOICE_FOLLOWUP_SECONDS:g} s")

    def _wake_ready(self) -> bool:
        return self.tts.jobs.status == "idle" and self.pipeline.snapshot()[0] == State.IDLE

    def conversation_route_changed(self) -> None:
        if self._voice_mode:
            self._stop_voice_mode()
        self._followup_pending = False
        if self._saved_trust is None or self._saved_trust.wake_autostart is None:
            return
        self._wake_detector = None
        try:
            self._forget_trust(wake_autostart=None)
        except TrustError as exc:
            self._pipeline_print(str(exc))
        else:
            self._pipeline_print("Wake auto-start cleared after the conversation route changed.")

    def _ask(self, capture: Callable[[], Recording], *, streaming: bool = False, followup: bool = False,
             mode_cancel: Event | None = None) -> None:
        unified = mode_cancel is not None

        def stop_listening(text: str) -> bool:
            if not is_stop_listening(text):
                return False
            self._cancel_application_clarification()
            return True

        self.pipeline.run(
            validate=self._require_stt, capture=capture,
            transcribe=self._transcribe_audio,
            respond=self._respond, max_record_seconds=self.settings.NEON_AUDIO_MAX_RECORD_SECONDS,
            spoken_reply=self._mode_reply if unified else self.reply_enabled,
            stream_respond=self._stream_respond if streaming else None,
            stop_listening=stop_listening if followup or unified else None,
            cancel=mode_cancel, automatic_voice=unified,
        )

    def _arm_wake(self) -> None:
        if self._respond is None:
            raise AudioError("Voice conversation is unavailable in this session.")
        self._require_stt()
        if self.settings.NEON_AUDIO_SAMPLE_RATE != RATE:
            raise AudioError("Hey NEON requires a 16000 Hz microphone sample rate.")
        if self._wake_detector is None:
            self._wake_detector = load_detector()

    def _wake(self, action: str) -> None:
        if action == "on":
            self._arm_wake()
            self._mode_try_wake = False
            self._pipeline_print("Hey NEON wake listening enabled for this session.")
        elif action == "off":
            self._wake_detector = None
            self._mode_try_wake = False
            self._followup_pending = False
            self._forget_trust(wake_autostart=None)
            self._pipeline_print("Wake listening disabled.")
        elif action == "autostart on":
            saved = self._saved_trust
            if saved is None or not (saved.microphone and saved.groq_allowed):
                raise AudioError("Use /voice trust on to save microphone and Groq STT permissions before enabling wake auto-start.")
            if self.settings.NEON_AUDIO_SAMPLE_RATE != RATE:
                raise AudioError("Hey NEON requires a 16000 Hz microphone sample rate.")
            scope = permission_scopes(self.settings, saved.salt)["wake_autostart"]
            self._forget_trust(wake_autostart=scope)
            self._pipeline_print("Wake auto-start saved. The microphone will listen for Hey NEON at future startups.")
        elif action == "autostart off":
            self._forget_trust(wake_autostart=None)
            self._pipeline_print("Wake auto-start disabled for future startups.")
        elif action == "calibrate":
            self._calibrate_wake()
        elif action == "debug" or action in ("debug on", "debug off"):
            if action != "debug":
                self._wake_debug = action == "debug on"
            self._pipeline_print(f"Wake debug {'on' if self._wake_debug else 'off'} for this session.")
        elif action == "sensitivity" or action.startswith("sensitivity "):
            value = action.removeprefix("sensitivity").strip()
            if value == "reset":
                self._wake_diagnostics.threshold = self.settings.NEON_WAKE_THRESHOLD
            elif value:
                try:
                    threshold = float(value)
                except ValueError:
                    threshold = float("nan")
                if not isfinite(threshold) or not WAKE_THRESHOLD_MIN <= threshold <= WAKE_THRESHOLD_MAX:
                    raise AudioError(f"Use /voice wake sensitivity <{WAKE_THRESHOLD_MIN:g}–{WAKE_THRESHOLD_MAX:g}> or reset.")
                self._wake_diagnostics.threshold = threshold
            self._pipeline_print(f"Wake threshold {self._wake_diagnostics.threshold:.3f} for this session. Lower values are more sensitive.")
        elif action == "status":
            state = "disabled" if self._wake_detector is None else (
                "armed" if self._wake_ready() else "paused during voice output"
            )
            self._pipeline_print(f"Hey NEON wake detector (local openWakeWord): {state}\n{self._wake_diagnostics.describe()}")
        else:
            self._pipeline_print("Use /voice wake on, off, status, autostart on|off, sensitivity, debug on|off or calibrate.")

    def _calibrate_wake(self) -> None:
        if not self.recorder.enabled:
            raise AudioError("Use /voice on to enable the microphone before wake calibration.")
        if not self._wake_ready():
            raise AudioError("Wait for the current voice turn to finish before wake calibration.")
        if self.settings.NEON_AUDIO_SAMPLE_RATE != RATE:
            raise AudioError("Hey NEON requires a 16000 Hz microphone sample rate.")
        score, reset, _ = self._wake_detector or load_detector()
        reset()
        calibration = WakeCalibration(self._pipeline_print)
        capture = WakeCapture(score, Event(), WakeDiagnostics(self._wake_diagnostics.threshold), observe=calibration.observe)
        self._pipeline_print("Local wake calibration takes 34 seconds. Follow the prompts at normal speaking volume.")
        try:
            self.recorder.record(wake_capture=capture)
        except RecordingCancelled:
            if not capture.observation_complete:
                raise
        if capture.observation_complete:
            self._pipeline_print(calibration.recommendation(self._wake_diagnostics.threshold))

    def _record(self, seconds: float | None = None, *, vad: bool = False) -> Recording:
        if self.tts.jobs.status != "idle":
            raise AudioError("TTS is active. Wait for it to finish or use /voice tts stop before recording.")
        options = {} if seconds is None else {"seconds": seconds}
        if vad:
            options["vad"] = True
        recording = self.recorder.record(
            before_start=lambda seconds: self.console.print(
                "NEON: Listening. Speak now. Recording stops after a pause. Press Ctrl+C to cancel."
                if vad else f"NEON: Recording for {seconds:g} seconds. Press Ctrl+C to cancel."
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
        if command == "last":
            result = self.pipeline.last_transcript
            if result is None:
                self._pipeline_print("No recent voice transcript in this session.")
            else:
                self._pipeline_print(f"Raw transcript: {display_transcript(result.original_text)}")
                if result.display_text != result.original_text:
                    self._pipeline_print(f"Normalized transcript: {display_transcript(result.display_text)}")
            return
        if command == "benchmark" or command.startswith("benchmark "):
            self._benchmark(command.split()[1:])
        elif command == "status":
            key = self.settings.GROQ_API_KEY
            configured = key is not None and bool(key.get_secret_value().strip())
            self.console.print(
                f"STT provider: {self.settings.NEON_STT_PROVIDER}\n"
                f"Model: {self.settings.NEON_STT_MODEL}\n"
                f"Language preference: {self.language}\n"
                f"Technical vocabulary hints: {'On' if self.settings.NEON_STT_HINTS_ENABLED else 'Off'}\n"
                f"Cloud permitted by configuration: {'Yes' if self.settings.NEON_STT_CLOUD_ENABLED else 'No'}\n"
                f"Cloud authorized for this session: {'Yes' if self.cloud_consent.granted else 'No'}\n"
                f"API key configured: {'Yes' if configured else 'No'}\n"
                "Free-only policy: On (requires your Free-plan confirmation)\n"
                f"Network timeout: {self.settings.NEON_STT_TIMEOUT_SECONDS:g} seconds\n"
                f"{timeout_summary(self.settings.NEON_STT_TIMEOUT_SECONDS)}"
            )
        elif command == "on":
            self._authorize_cloud()
        elif command == "off":
            if self._voice_mode:
                self._stop_voice_mode()
            self._wake_detector = None
            self._followup_pending = False
            self._revoke_stt()
            self._forget_trust(groq_free_plan=None, groq_upload=None, wake_autostart=None)
            self.console.print("Cloud transcription authorization revoked.")
        else:
            action, _, language = command.partition(" ")
            language = language.strip()
            if action == "language" and language in STT_LANGUAGES:
                self.language = language
                self.console.print(f"Transcription language preference: {self.language}.")
            else:
                self.console.print(f"Use /voice stt status, on, off or language <{'|'.join(STT_LANGUAGES)}>. "
                                   "Use /voice stt benchmark [MODE ...] to compare recognition.")

    def _performance(self, action: str) -> None:
        history = self.pipeline.performance
        if action == "status":
            self._pipeline_print(f"Detailed voice profiling: {'enabled' if history is not None else 'disabled'}")
        elif history is None:
            self._pipeline_print("Detailed voice profiling is disabled.")
        elif action == "last":
            last = history.last()
            self._pipeline_print(last.describe() if last is not None else "No voice performance samples.")
        elif action == "json":
            last = history.last()
            self._pipeline_print(json.dumps(last.record() if last is not None else None))
        elif action == "summary":
            self._pipeline_print(history.summary())
        elif action == "reset":
            history.reset()
            self._pipeline_print("Voice performance history cleared.")
        else:
            self._pipeline_print("Use /voice perf status, last, json, summary or reset.")

    def _benchmark(self, modes: list[str]) -> None:
        modes = modes or ["auto", "en"]
        if not 2 <= len(modes) <= 4 or len(set(modes)) != len(modes) or any(mode not in STT_LANGUAGES for mode in modes):
            raise TranscriptionError("Choose 2 to 4 different modes from auto, en, hi and hinglish.")
        provider = self._require_stt()
        self._pipeline_print(
            f"STT benchmark: {', '.join(modes)}. One recording will be sent to Groq {len(modes)} times "
            f"({len(modes)} sequential cloud requests, using the configured model and quota)."
        )
        try:
            approved = self.console.input("Approve these benchmark uploads? [y/N] ").strip().lower() in ("y", "yes")
            if not approved:
                self._pipeline_print("STT benchmark declined.")
                return
            audio = TranscriptionAudio(
                recording=self._record(), max_seconds=self.settings.NEON_AUDIO_MAX_RECORD_SECONDS,
            )
            signal = audio.diagnostics
            self._pipeline_print(
                f"Input: {audio.recording.sample_rate} Hz, {audio.recording.duration:.2f} s | "
                f"Peak: {signal.peak} | RMS: {signal.rms:.1f} | Clipping: {'Yes' if signal.clipping else 'No'}"
            )
            for mode in modes:
                self.cloud_consent.require()
                result = provider.transcribe(audio, language=mode, consent=self.cloud_consent)
                self._pipeline_print(f"{mode} · {result.latency_seconds:.3f} s · {display_transcript(result.original_text)}")
                if result.display_text != result.original_text:
                    self._pipeline_print(f"{mode} normalized · {display_transcript(result.display_text)}")
                if result.normalization_status == "failed":
                    self._pipeline_print(f"{mode}: normalization failed; original shown.")
        except (KeyboardInterrupt, EOFError):
            self._pipeline_print("STT benchmark cancelled. Requests already sent are unaffected.")

    def _authorize_cloud(self) -> None:
        if self._voice_mode:
            self._stop_voice_mode()
        self._wake_detector = None
        self._followup_pending = False
        self._revoke_stt()
        try:
            create_stt_provider(self.settings).validate_configuration()
            request_cloud_consent(self.cloud_consent, self.console)
        finally:
            if not self.cloud_consent.granted:
                self._forget_trust(groq_free_plan=None, groq_upload=None, wake_autostart=None)

    def _require_stt(self):
        if not self.recorder.enabled:
            raise AudioError("Voice is disabled. Use /voice on to enable recording for this session.")
        self.cloud_consent.require()
        provider = self._stt_session or create_stt_provider(self.settings)
        provider.validate_configuration()
        if isinstance(provider, GroqSpeechToText) and self._stt_session is None:
            provider.enable_connection_reuse()
            self._stt_session = provider
        return provider

    def _transcribe_audio(self, provider, audio):
        return provider.transcribe(audio, language=self.language, consent=self.cloud_consent)

    def _pipeline_status(self) -> None:
        state, last = self.pipeline.snapshot()
        name, model = self._model_info() if self._model_info is not None else ("unavailable", "unavailable")
        self._pipeline_print(
            f"Voice pipeline: {state.value}\n"
            f"Microphone: {'enabled' if self.recorder.enabled else 'disabled'}\n"
            f"STT: {self.settings.NEON_STT_PROVIDER} / {self.settings.NEON_STT_MODEL} ({self.language}) | "
            f"Cloud authorized: {'Yes' if self.cloud_consent.granted else 'No'}\n"
            f"Conversation: {name} / {model}\n"
            f"TTS: {self.tts.provider} / {self.tts.last_reply_voice or self.tts.reply_voice} | "
            f"Enabled: {'Yes' if self.tts.enabled else 'No'} | "
            f"Cloud authorized: {'Yes' if self.tts.cloud_authorized else 'No'} | Job: {self.tts.jobs.status}\n"
            f"Spoken replies: {'enabled' if self.reply_enabled else 'disabled'}\n"
            f"Last interaction: {last.description if last else 'none'}"
        )
        if last is not None and self.settings.NEON_VOICE_PIPELINE_DIAGNOSTICS:
            self._pipeline_print(last.timing_summary())

    def _transcribe(self, arguments: list[str]) -> None:
        seconds = self._transcription_seconds(arguments)
        provider = self._require_stt()
        try:
            audio = TranscriptionAudio(
                recording=self._record(seconds), max_seconds=self.settings.NEON_AUDIO_MAX_RECORD_SECONDS,
            )
            self.console.print(f"NEON: Transcribing using {provider.name} {provider.model}...")
            try:
                result = self._transcribe_audio(provider, audio)
            finally:
                del audio
        except KeyboardInterrupt:
            raise TranscriptionError("Transcription cancelled locally. Groq may already have received the audio.") from None
        # Render remote text literally and remove terminal control characters.
        transcript = display_transcript(result.display_text)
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
