"""Expose at most two bounded speech segments from a tool-free text stream."""

import re
from threading import Event, Lock
from time import perf_counter

from neon.voice.response_formatter import format_spoken_response
from neon.voice.tts.base import Cancellation, SpeechError
from neon.voice.tts.language import resolve_reply_language

_BOUNDARY = re.compile(r"[.!?।！？](?=\s)")
_ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "prof.", "e.g.", "i.e.", "etc.", "vs."}


class StreamedReply:
    def __init__(self, tts, max_chars: int, speak: bool, timings: dict, phase, finished, *, question: str = "") -> None:
        self.tts = tts
        self.max_chars = max_chars
        self.speak = speak
        self.timings = timings
        self.phase = phase
        self.finished = finished
        self.question = question
        self.started_at = perf_counter()
        self.generation_ended: float | None = None
        self.prefix = ""
        self.first_end = 0
        self.first_length = 0
        self.started = False
        self._ready = Event()
        self._lock = Lock()
        self._tail = ""
        self._done = False
        self._aborted = False
        self._worker_result = None

    def observe(self, delta: str) -> None:
        self.timings.setdefault("LLM first text delta", perf_counter() - self.started_at)
        if self.first_end or len(self.prefix) > self.max_chars:
            return
        self.prefix += delta[:self.max_chars + 1 - len(self.prefix)]
        if any(symbol in self.prefix for symbol in ("\x60", "~~~", "://", "[")):
            return
        for match in _BOUNDARY.finditer(self.prefix):
            candidate = self.prefix[:match.end()]
            last = candidate.split()[-1].lower()
            if last in _ABBREVIATIONS or re.fullmatch(r"(?:[a-z]\.){1,4}", last):
                continue
            if len(candidate.strip()) < 30 or len(candidate) > self.max_chars // 2:
                continue
            language = resolve_reply_language(self.question, candidate, prefer_query=True)
            spoken = format_spoken_response(language.speech_text(candidate), self.max_chars // 2)
            if not spoken:
                continue
            self.first_end = match.end()
            self.timings["LLM first speakable sentence"] = perf_counter() - self.started_at
            if self.speak:
                try:
                    self.tts.start_streamed_reply(
                        spoken, self._next_text, reply_language=language,
                        phase_changed=self.phase, finished=self._speech_done,
                    )
                except SpeechError:
                    # The usual post-generation path still reports access or playback errors.
                    return
                self.first_length = len(spoken)
                self.started = True
            return

    def complete(self, answer: str) -> None:
        self.generation_ended = perf_counter()
        generation_seconds = self.generation_ended - self.started_at
        self.timings["LLM generation completion"] = generation_seconds
        if not self.started:
            if "LLM first speakable sentence" not in self.timings and format_spoken_response(answer, self.max_chars):
                self.timings["LLM first speakable sentence"] = generation_seconds
            return
        text = answer[self.first_end:]
        tail = format_spoken_response(resolve_reply_language(self.question, text, prefer_query=True).speech_text(text),
                                      self.max_chars - self.first_length)
        with self._lock:
            self._tail = tail
            self._done = True
            worker_result = self._worker_result
            self._ready.set()
        if worker_result is not None:
            self._report(*worker_result)

    def abort(self) -> None:
        with self._lock:
            self._aborted = True
            self._tail = ""
            self._ready.set()
        if self.started:
            self.tts.jobs.stop()
            self.tts.jobs.wait(2)

    def _next_text(self, cancel: Cancellation) -> str:
        with cancel.wake_on_cancel(self._ready.set):
            self._ready.wait()
            cancel.check()
            return self._tail

    def _speech_done(self, result, error) -> None:
        with self._lock:
            if self._aborted:
                return
            if not self._done:
                self._worker_result = (result, error)
                return
        self._report(result, error)

    def _report(self, result, error) -> None:
        if result is not None and result.playback.first_pcm_at is not None:
            first_pcm = result.playback.first_pcm_at
            self.timings["First PCM from LLM start"] = max(0, first_pcm - self.started_at)
            end = result.playback.first_segment_ended_at
            if end is not None:
                self.timings["LLM/TTS playback overlap"] = max(0, min(self.generation_ended, end) - first_pcm)
        self.finished(result, error)
