"""Orchestrate one explicit voice turn, with playback on the existing TTS worker."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
import re
from threading import Event, Lock
from time import monotonic, perf_counter

from neon.utils.timing import Trace, active_trace, note
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording, SpeechDetection
from neon.voice.performance import PerformanceHistory, Sample
from neon.voice.response_formatter import format_spoken_response
from neon.voice.reply_stream import StreamedReply
from neon.voice.stt.base import (
    SpeechToTextProvider, TranscriptionAudio, TranscriptionCancelled, TranscriptionError, TranscriptionResult,
)
from neon.voice.stt.normalization import is_transcription_prompt_echo
from neon.voice.tts.base import SpeechCancelled, SpeechError, SpeechResult
from neon.voice.tts.cli import TTSCommands
from neon.voice.tts.language import resolve_reply_language
from neon.voice.vad import NoSpeechDetected

_TERMINAL_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def strip_terminal_controls(text: str) -> str:
    return _TERMINAL_CONTROLS.sub("", text)


def display_transcript(text: str) -> str:
    return strip_terminal_controls(text).strip()


class State(StrEnum):
    IDLE = "idle"
    VALIDATING = "validating"
    RECORDING = "recording"
    VALIDATING_AUDIO = "validating audio"
    TRANSCRIBING = "transcribing"
    PROCESSING = "processing"
    WAITING_FOR_PERMISSION = "waiting for typed permission"
    SYNTHESIZING = "synthesizing"
    SPEAKING = "speaking"


@dataclass(frozen=True)
class VoiceOutcome:
    description: str
    timings: tuple[tuple[str, float], ...]
    spoken_completed: bool = False

    def timing_summary(self) -> str:
        return " | ".join(f"{stage}: {seconds:.3f} s" for stage, seconds in self.timings)


@dataclass(frozen=True)
class VoiceAnswer:
    text: str
    outcome: str


@contextmanager
def _timed(timings: dict[str, float], label: str) -> Iterator[None]:
    started = monotonic()
    try:
        yield
    finally:
        timings[label] = monotonic() - started


class VoicePipeline:
    def __init__(self, tts: TTSCommands, report: Callable[[str], None], *, max_chars: int, diagnostics: bool,
                 perf_enabled: bool = True, perf_history_size: int = 50) -> None:
        self.tts = tts
        self._report = report
        self._max_chars = max_chars
        self._diagnostics = diagnostics
        self._lock = Lock()
        self._state = State.IDLE
        self._last: VoiceOutcome | None = None
        self.last_transcript: TranscriptionResult | None = None
        self.performance = PerformanceHistory(perf_history_size) if perf_enabled else None

    def snapshot(self) -> tuple[State, VoiceOutcome | None]:
        with self._lock:
            return self._state, self._last

    def _set_state(self, state: State) -> None:
        with self._lock:
            self._state = state

    @contextmanager
    def typed_permission(self) -> Iterator[None]:
        with self._lock:
            in_voice_turn = self._state == State.PROCESSING
            if in_voice_turn:
                self._state = State.WAITING_FOR_PERMISSION
        try:
            yield
        finally:
            if in_voice_turn:
                self._set_state(State.PROCESSING)

    def stop_speech(self) -> bool:
        state, _ = self.snapshot()
        return state in (State.SYNTHESIZING, State.SPEAKING) and self.tts.jobs.stop()

    def _report_detection(self, detection: SpeechDetection, timings: dict[str, float]) -> None:
        note("VAD recording stop", detection.stop_reason)
        self._report(f"VAD recording stop: {detection.stop_reason}. Speech boundaries are estimated.")
        if detection.detected_after is not None:
            timings["VAD speech detected (audio offset)"] = detection.detected_after
        timings["VAD voiced audio"] = detection.voiced_seconds
        timings["VAD trailing silence"] = detection.trailing_seconds
        if detection.processing_seconds is not None:
            timings["VAD detector processing"] = detection.processing_seconds

    def run(
        self, *, validate: Callable[[], SpeechToTextProvider], capture: Callable[[], Recording],
        transcribe: Callable[[SpeechToTextProvider, TranscriptionAudio], TranscriptionResult],
        respond: Callable[[str], str | VoiceAnswer | None], max_record_seconds: float, spoken_reply: bool,
        stream_respond: Callable[[str, Callable[[str], None]], str | VoiceAnswer | None] | None = None,
        stop_listening: Callable[[str], bool] | None = None,
        cancel: Event | None = None, automatic_voice: bool = False,
    ) -> None:
        def check_cancelled() -> None:
            if cancel is not None and cancel.is_set():
                raise RecordingCancelled()

        with self._lock:
            if self._state != State.IDLE:
                raise AudioError("A voice interaction is already active. Wait or use /voice pipeline stop.")
            self._state = State.VALIDATING
            self.last_transcript = None
        started = monotonic()
        submission_at = perf_counter()
        timings: dict[str, float] = {}
        deferred = False
        outcome = "Error"
        streamed = None
        token = active_trace.set(Trace() if self.performance is not None else None)
        try:
            check_cancelled()
            provider = validate()
            self._set_state(State.RECORDING)
            self._report("NEON: This voice turn sends the transcript to the active conversation provider.")
            with _timed(timings, "Recording"):
                recording = capture()
            check_cancelled()
            recorded_at = perf_counter()
            if recording.capture_started_at is not None and recording.capture_ended_at is not None:
                recorded_at = recording.capture_ended_at
                timings["Recording"] = max(0, recorded_at - recording.capture_started_at)
                started -= max(0, submission_at - recording.capture_started_at)
                submission_at = recording.capture_started_at
            detection = recording.speech_detection
            speech_end = detection.estimated_end_at if detection is not None else None
            if detection is not None:
                self._report_detection(detection, timings)
            if self.performance is not None:
                note("Captured PCM", f"{recording.size_bytes} bytes; {recording.sample_rate} Hz",
                     seconds=recording.duration)
            self._set_state(State.VALIDATING_AUDIO)
            with _timed(timings, "Audio validation"):
                audio = TranscriptionAudio(recording=recording, max_seconds=max_record_seconds)
            del recording

            self._set_state(State.TRANSCRIBING)
            self._report("NEON: Transcribing...")
            try:
                check_cancelled()
                with _timed(timings, "STT"):
                    transcript = transcribe(provider, audio)
            finally:
                del audio
            check_cancelled()
            self.last_transcript = transcript
            if transcript.normalization_latency_seconds is not None:
                timings["Normalization"] = transcript.normalization_latency_seconds
                timings["STT"] = max(0.0, timings["STT"] - timings["Normalization"])
            if transcript.normalization_status == "failed":
                self._report("Hinglish normalization failed. Using the original transcription.")
            note("STT language", f"Requested {transcript.requested_language} · detected {transcript.detected_language or 'unavailable'}")
            text = display_transcript(transcript.display_text)
            if not text:
                raise TranscriptionError("Transcription contained no usable text. Try speaking again.")
            if is_transcription_prompt_echo(text) or is_transcription_prompt_echo(transcript.original_text):
                note("STT transcript rejected", "Recognized transcription hint echo", failed=True)
                raise TranscriptionError("Transcription repeated a recognition hint. Please repeat your question.")
            self._report(f"You (voice): {text}")
            if stop_listening is not None and (stop_listening(text) or stop_listening(transcript.original_text)):
                outcome = "Stopped listening"
                self._report("Follow-up listening stopped. Waiting for Hey NEON.")
                return

            self._set_state(State.PROCESSING)
            self._report("NEON: Thinking...")

            def mark_playback(phase: str) -> None:
                if (
                    phase in ("playing", "playback submitted") and speech_end is not None
                    and "Estimated speech end to playback start" not in timings
                ):
                    timings["Estimated speech end to playback start"] = perf_counter() - speech_end
                if (phase in ("playing", "playback submitted") and self.performance is not None
                        and "Recording end to playback start" not in timings):
                    now = perf_counter()
                    timings["Recording end to playback start"] = now - recorded_at
                    timings["Interaction start to playback start"] = now - submission_at

            def speech_phase(phase: str) -> None:
                mark_playback(phase)
                if streamed is None:
                    self._speech_phase(phase)
                elif phase == "playing":
                    # Avoid interleaving a status line with the incremental answer.
                    self._set_state(State.SPEAKING)

            with _timed(timings, "AI processing"):
                check_cancelled()
                if stream_respond is None:
                    answer = respond(text)
                else:
                    streamed = StreamedReply(
                        self.tts, self._max_chars, spoken_reply, timings, speech_phase,
                        lambda result, error: self._speech_finished(result, error, started, timings,
                                                                    submission_at=submission_at),
                        question=text,
                    )
                    answer = stream_respond(text, streamed.observe)
            check_cancelled()
            if answer is None:
                outcome = (
                    "Partially completed (incomplete model stream)" if "LLM first text delta" in timings
                    else "AI processing failed"
                )
                return
            answer_outcome = answer.outcome if isinstance(answer, VoiceAnswer) else "Completed"
            answer_text = answer.text if isinstance(answer, VoiceAnswer) else answer
            outcome = f"{answer_outcome} (text only)"
            if streamed is not None:
                streamed.complete(answer_text)
                deferred = streamed.started
                if deferred:
                    return
            if not spoken_reply or not answer_text:
                return
            try:
                with _timed(timings, "Response formatting"):
                    self.tts.service.check_credentials(answer_text)
                    reply_language = resolve_reply_language(text, answer_text, prefer_query=True)
                    speech = format_spoken_response(reply_language.speech_text(answer_text), self._max_chars)
                if not speech:
                    self._report("Spoken reply skipped. The answer contains no speakable text.")
                    return
                self._set_state(State.SYNTHESIZING)
                check_cancelled()
                self.tts.start_speech(
                    speech, reply=True, reply_language=reply_language, phase_changed=speech_phase,
                    finished=lambda result, error: self._speech_finished(
                        result, error, started, timings, answer_outcome, submission_at=submission_at,
                    ),
                    queue_if_busy=True, **({"automatic": True} if automatic_voice else {}),
                )
                deferred = True
                if cancel is not None and cancel.is_set():
                    self.tts.jobs.stop()
            except SpeechError as exc:
                self._report(f"Spoken reply skipped. {exc}")
        except (RecordingCancelled, TranscriptionCancelled, KeyboardInterrupt):
            outcome = "Cancelled"
            self.stop_speech()
            self._report("Voice interaction cancelled. Any requests already sent or tools already run are unaffected.")
        except (AudioError, TranscriptionError) as exc:
            state, _ = self.snapshot()
            outcome = f"Failed during {state.value}"
            if isinstance(exc, NoSpeechDetected):
                self._report_detection(exc.diagnostics, timings)
            self._report(str(exc))
        except Exception:
            state, _ = self.snapshot()
            outcome = f"Failed during {state.value}"
            self._report(f"Voice interaction failed during {state.value}. Try again from the prompt.")
        finally:
            try:
                if not deferred:
                    if streamed is not None and streamed.started:
                        streamed.abort()
                    self._finish(outcome, started, timings)
            finally:
                active_trace.reset(token)

    def _speech_phase(self, phase: str) -> None:
        if phase in ("playing", "playback submitted"):
            self._set_state(State.SPEAKING)
            self._report("NEON: Speaking...")

    def _speech_finished(
        self, result: SpeechResult | None, error: SpeechError | None, started: float, timings: dict[str, float],
        answer_outcome: str = "Completed", *, submission_at: float | None = None,
    ) -> None:
        if isinstance(error, SpeechCancelled):
            outcome = "Spoken reply cancelled (text answer retained)"
        elif error is not None or result is None:
            outcome = "Spoken reply failed (text answer retained)"
            if error is not None:
                self._report(f"Speech error. {error}")
        else:
            outcome = answer_outcome
            playback = result.playback
            self._report(f"Spoken reply used {result.provider} / {playback.voice.id}.")
            if playback.synthesis_seconds is not None:
                timings["TTS synthesis"] = playback.synthesis_seconds
            if playback.first_audio_seconds is not None:
                timings["TTS first audio received"] = playback.first_audio_seconds
            for label, value in (
                ("TTS first decoded PCM", playback.first_decoded_seconds),
                ("TTS playback start from synthesis start", playback.playback_start_seconds),
                ("TTS first PCM delivered", playback.first_pcm_seconds),
            ):
                if value is not None:
                    timings[label] = value
            if playback.playback_start_seconds is not None and playback.synthesis_seconds is not None:
                note("Streaming playback before synthesis completion",
                     "yes" if playback.playback_start_seconds < playback.synthesis_seconds else "no")
                note("Streaming underruns", str(playback.underruns))
            timings["Playback"] = playback.playback_seconds
            timings["TTS total"] = result.total_seconds
            first_pcm = playback.first_pcm_at
            trace = active_trace.get()
            if trace is not None:
                observed = [trace.started_at + event.offset_seconds for event in trace.events
                            if event.stage == "Playback requested to first PCM delivered"
                            and event.offset_seconds is not None]
                if observed:
                    first_pcm = min((*observed, first_pcm)) if first_pcm is not None else min(observed)
            if submission_at is not None and first_pcm is not None:
                timings["Interaction start to first device PCM"] = max(0, first_pcm - submission_at)
            note("Final TTS and playback", seconds=result.total_seconds)
        if answer_outcome != "Completed" and outcome != answer_outcome:
            outcome = f"{answer_outcome} ({outcome.split(' (', 1)[0].lower()})"
        self._finish(outcome, started, timings, spoken_completed=error is None and result is not None
                     and answer_outcome in {"Completed", "Verified"})

    def _finish(self, outcome: str, started: float, timings: dict[str, float], *, spoken_completed: bool = False) -> None:
        trace = active_trace.get()
        if trace is not None:
            requests = [event for event in trace.events if event.stage == "Model request"]
            rounds = sum(event.stage == "Agent model round" for event in trace.events)
            if requests or rounds:
                note("LLM request count", f"{len(requests)} measured transport requests · {rounds} agent rounds")
            if requests:
                timings["LLM requests"] = sum(event.seconds or 0 for event in requests)
        summary = VoiceOutcome(outcome, (*timings.items(), ("Total", monotonic() - started)), spoken_completed)
        if self.performance is not None and trace is not None:
            totals = dict(summary.timings)
            if outcome.startswith("Completed") or outcome in {"Verified", "Verified (text only)"}:
                exclusive = ("Recording", "Audio validation", "STT", "Normalization", "AI processing",
                             "Response formatting", "TTS total")
                if "LLM first speakable sentence" not in totals:
                    note("Unattributed wall time", seconds=max(0, totals["Total"] - sum(
                        totals.get(stage, 0) for stage in exclusive
                    )))
            self.performance.append(Sample(outcome, summary.timings, tuple(trace.events), trace.turn_id))
        try:
            self._report(f"Voice interaction · {outcome}")
            if self._diagnostics:
                self._report(summary.timing_summary())
        finally:
            with self._lock:
                self._last = summary
                self._state = State.IDLE
