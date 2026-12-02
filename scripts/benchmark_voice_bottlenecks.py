"""Offline comparisons for desktop dispatch, Edge buffering and voice deadlines."""

import asyncio
import json
from statistics import median
from threading import Event, Thread
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import miniaudio

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, ToolCall
from neon.llm.gemini import GeminiProvider
from neon.llm.voice_budget import voice_request_budget
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.voice.tts import streaming
from neon.voice.tts.base import Cancellation, SpeechOptions
from neon.voice.tts.edge import EdgeProvider
from scripts.benchmark_live_performance import SimulatedDesktop
from scripts.gemini_diagnostic import mocked_response


def dispatch(preview_seconds):
    class Desktop(SimulatedDesktop):
        def execute(self, call, **kwargs):
            if call.name == "launch_application":
                stamps["dispatch_ms"] = (perf_counter() - started) * 1000
                callback = kwargs.get("on_authorized")
                if callback is not None:
                    callback("Notepad")
                stamps["after_feedback_ms"] = (perf_counter() - started) * 1000
            return super().execute(call, **kwargs)

    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="open_application"),))
    executor = Desktop(create_tool_registry(), PermissionPolicy(), lambda *args, **kwargs: None)
    agent = NeonAgent(provider, executor=executor)
    stamps = {}
    started = perf_counter()
    with patch("neon.core.agent.InputTurn.capture", return_value=None):
        agent.respond("Open Notepad.", voice_turn=True,
                      action_feedback=(lambda _: sleep(preview_seconds)) if preview_seconds else (lambda _: None))
    stamps["verified_turn_ms"] = (perf_counter() - started) * 1000
    stamps["feedback_wait_ms"] = stamps["after_feedback_ms"] - stamps.pop("dispatch_ms")
    stamps.pop("after_feedback_ms")
    stamps["verified"] = any(result.name == "launch_application" and result.ok for result in agent.last_tool_results)
    return stamps


class CallbackStop(Exception):
    pass


class CallbackAbort(Exception):
    pass


class SimulatedSpeaker:
    def __init__(self, *, callback, finished_callback, **_):
        self.callback, self.finished_callback = callback, finished_callback
        self.closed = Event()
        self.thread = None

    def start(self):
        def transfer():
            try:
                while not self.closed.wait(.020):
                    self.callback(bytearray(960), 480, None, None)
            except (CallbackStop, CallbackAbort):
                pass
            finally:
                self.finished_callback()

        self.thread = Thread(target=transfer, daemon=True)
        self.thread.start()

    def close(self, **_):
        self.closed.set()
        if self.thread is not None:
            self.thread.join()


def playback(prebuffer_ms, *, read_bytes=streaming.MP3_READ_CHUNK_BYTES):
    frame = bytes.fromhex("fff364c0") + bytes(140)  # Valid 24-kHz MPEG-2 silent frame.

    async def audio():
        await asyncio.sleep(.025)
        for _ in range(36):
            yield {"type": "audio", "data": frame}
            await asyncio.sleep(.012)

    edge = SimpleNamespace(Communicate=lambda *args, **kwargs: SimpleNamespace(stream=audio))
    speaker = SimpleNamespace(RawOutputStream=SimulatedSpeaker, CallbackStop=CallbackStop,
                              CallbackAbort=CallbackAbort)
    with (patch("neon.voice.tts.edge.import_module", return_value=edge),
          patch.object(streaming, "MP3_READ_CHUNK_BYTES", read_bytes),
          patch("neon.voice.tts.streaming.output_backend", return_value=(miniaudio, speaker, 24000, 1))):
        provider = EdgeProvider(streaming=True, prebuffer_ms=prebuffer_ms)
        samples = [provider.speak("Notepad launched.", SpeechOptions(voice="en-GB-SoniaNeural"),
                                  Cancellation(), lambda _: None) for _ in range(3)]
    return {"encoded_read_bytes": read_bytes, "pcm_prebuffer_ms": prebuffer_ms,
            "cold_first_pcm_ms": samples[0].first_pcm_seconds * 1000,
            "warm_first_pcm_ms_median": median(sample.first_pcm_seconds * 1000 for sample in samples[1:]),
            "warm_first_audio_ms_median": median(sample.first_audio_seconds * 1000 for sample in samples[1:]),
            "warm_first_decoded_ms_median": median(sample.first_decoded_seconds * 1000 for sample in samples[1:]),
            "warm_playback_start_ms_median": median(sample.playback_start_seconds * 1000 for sample in samples[1:]),
            "underruns": sum(sample.underruns for sample in samples)}


def timeout(attempt_seconds):
    now, limits = [0.0], []

    def handle(request):
        read = request.extensions["timeout"]["read"]
        limits.append(read)
        now[0] += min(7.2, read)
        if read < 7.2:
            raise httpx.ReadTimeout("Synthetic response wait.", request=request)
        return mocked_response(request)

    settings = Settings(GEMINI_API_KEY="fixture-key", GEMINI_MODEL="gemini-fixture")
    provider = GeminiProvider(settings, transport=httpx.MockTransport(handle))
    try:
        with (patch("neon.llm.request_budget.monotonic", lambda: now[0]),
              patch("neon.llm.voice_budget.monotonic", lambda: now[0]),
              patch("neon.llm.gemini.sleep", lambda delay: now.__setitem__(0, now[0] + delay)),
              voice_request_budget(attempt_seconds, settings.NEON_VOICE_AI_BUDGET_SECONDS, 1)):
            try:
                provider.generate(LLMRequest(messages=(Message(role="user", text="Synthetic"),)))
            except ProviderError as exc:
                outcome = exc.category
            else:
                outcome = "ok"
    finally:
        provider.close()
    return {"outcome": outcome, "simulated_elapsed_seconds": now[0], "wire_read_timeouts": limits}


def dispatch_median(preview_seconds):
    samples = [dispatch(preview_seconds) for _ in range(3)]
    return {"verified_turn_ms": median(sample["verified_turn_ms"] for sample in samples),
            "feedback_wait_ms": median(sample["feedback_wait_ms"] for sample in samples),
            "verified": all(sample["verified"] for sample in samples)}


if __name__ == "__main__":
    settings = Settings(LLM_PROVIDER="test")
    print(json.dumps({
        "mode": "offline_only",
        "announcement": {"simulated_previous_150_ms_preview": dispatch_median(.15), "terminal_feedback": dispatch_median(0)},
        "playback_same_decoder_blocks_and_fixture": {"previous_buffers": playback(180, read_bytes=1024),
                                                    "current": playback(settings.NEON_TTS_PREBUFFER_MS)},
        "timeout": {"previous": timeout(5), "current": timeout(settings.NEON_VOICE_AI_ATTEMPT_SECONDS)},
    }, indent=2))
