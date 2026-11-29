import asyncio
from dataclasses import replace
from threading import Event, Thread
from time import perf_counter
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.llm.base import LLMResponse
from neon.voice import audio, cli
from neon.voice.errors import RecordingCancelled
from neon.voice.models import SpeechDetection
from neon.voice.stt.base import TranscriptionError
from neon.voice.tts.base import Capabilities, PlaybackResult, SpeechError, Voice
from neon.voice.tts.cli import TTSCommands
from neon.voice.tts.service import SpeechService
from neon.voice.vad import NoSpeechDetected
from test_voice_audio import capture, feed
from test_voice_pipeline import setup, transcript
from test_voice_pipeline_cli import make_transcript, session
from test_voice_trust import trusted
from test_voice_vad import FakeDetector, QUIET, VOICE


class AudioOnlyPrompt:
    async def prompt_async(self, _):
        await asyncio.Event().wait()


def arm(voice, prompt=AudioOnlyPrompt):
    score, reset = Mock(), Mock()
    voice._wake_detector = (score, reset, prompt)
    voice.handle("continuous on")
    return reset


def test_followup_waits_for_playback_and_uses_vad_without_another_wake(setup):
    voice, _, recorder, stt, respond, tts = setup
    playing, release = Event(), Event()
    stt.transcribe.side_effect = [transcript("How much RAM is installed?"), transcript("How much is free?")]

    def play(*args):
        args[-1]("playing")
        playing.set()
        assert release.wait(2)
        return tts.speak.return_value

    tts.speak.side_effect = play

    class Prompt(AudioOnlyPrompt):
        async def prompt_async(self, label):
            if "follow-up" in label:
                assert playing.wait(1)
                recorder.record.assert_called_once()
                release.set()
            await super().prompt_async(label)

    reset = arm(voice, Prompt)
    try:
        assert voice.read_input() == ""
        assert voice.read_input() == ""
        voice.tts.jobs.wait(2)
    finally:
        release.set()
    reset.assert_called_once()
    assert [call.args[0] for call in respond.call_args_list] == ["How much RAM is installed?", "How much is free?"]
    assert recorder.record.call_args.kwargs["speech_start_timeout"] == 10
    assert voice._followup_pending


def test_inactivity_ends_followup_without_upload_and_rearms_wake(setup):
    voice, _, recorder, stt, respond, _ = setup
    question = recorder.record.return_value
    recorder.record.side_effect = [question, NoSpeechDetected(SpeechDetection("speech start timeout", None, 0, 0)), question]
    reset = arm(voice)
    voice.read_input()
    voice.read_input()
    assert not voice._followup_pending
    stt.transcribe.assert_called_once()
    respond.assert_called_once()
    voice.read_input()
    assert reset.call_count == 2
    assert "wake_capture" in recorder.record.call_args.kwargs


@pytest.mark.parametrize("phrase", ["Stop listening!", "सुनना बंद करो।", "Sunna band karo."])
def test_spoken_stop_ends_chain_before_chat_or_tts(setup, phrase):
    voice, _, recorder, stt, respond, tts = setup
    stt.transcribe.side_effect = [transcript("First question."), transcript(phrase)]
    arm(voice)
    voice.read_input()
    voice.read_input()
    assert not voice._followup_pending
    assert voice._wake_detector is not None and voice.continuous_enabled
    assert voice.pipeline.snapshot()[1].description == "Stopped listening"
    assert recorder.record.call_count == stt.transcribe.call_count == 2
    respond.assert_called_once()
    tts.speak.assert_called_once()


@pytest.mark.parametrize("failure", ["stt", "chat", "tts"])
def test_provider_failure_ends_chain_without_retry(setup, failure):
    voice, _, recorder, stt, respond, tts = setup
    arm(voice)
    if failure == "stt":
        stt.transcribe.side_effect = [transcript("First."), TranscriptionError("Provider unavailable.")]
    elif failure == "chat":
        respond.side_effect = ["First answer.", None]
    else:
        tts.speak.side_effect = [tts.speak.return_value, SpeechError("Playback failed.")]
    voice.read_input()
    voice.read_input()
    voice.tts.jobs.wait(2)
    if voice._followup_pending:
        voice.read_input()
    assert not voice._followup_pending and voice._wake_detector is not None
    assert recorder.record.call_count == stt.transcribe.call_count == 2


@pytest.mark.parametrize("command", ["/voice continuous off", "/voice stt off", "/voice trust off"])
def test_typed_exit_joins_followup_before_revocation(setup, monkeypatch, tmp_path, command):
    voice, _, recorder, stt, _, _ = setup
    voice._trust_path = tmp_path / "trust.json"
    opened, closed = Event(), Event()

    class Prompt(AudioOnlyPrompt):
        async def prompt_async(self, label):
            if "follow-up" in label:
                assert await asyncio.to_thread(opened.wait, 2)
                return command
            await super().prompt_async(label)

    arm(voice, Prompt)
    voice.read_input()

    def record(**options):
        opened.set()
        assert options["stop"].wait(2)
        closed.set()
        raise RecordingCancelled()

    monkeypatch.setattr(recorder, "record", record)
    assert voice.read_input() == command
    assert closed.is_set()
    voice.handle(command.removeprefix("/voice "))
    stt.transcribe.assert_called_once()
    assert not voice._followup_pending


def test_followup_capture_late_speech_and_silence_use_separate_window(capture, monkeypatch):
    recorder, backend = capture
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = lambda: feed(backend, QUIET * 491 + VOICE * 18 + QUIET * 35)
    question = recorder.record(2, speech_start_timeout=10)
    assert question.speech_detection.detected_after > 9.8
    assert question.duration <= 2
    stream.start.side_effect = lambda: feed(backend, QUIET * 500 + VOICE * 18)
    with pytest.raises(NoSpeechDetected) as exc:
        recorder.record(2, speech_start_timeout=10)
    assert exc.value.diagnostics.stop_reason == "speech start timeout"
    assert stream.close.call_count == 2


def test_cancelling_real_recorder_followup_releases_stream(capture):
    recorder, backend = capture
    stop, started = Event(), Event()
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = started.set
    errors = []

    def record():
        try:
            recorder.record(speech_start_timeout=10, stop=stop)
        except RecordingCancelled as exc:
            errors.append(exc)

    worker = Thread(target=record)
    worker.start()
    try:
        assert started.wait(2)
    finally:
        stop.set()
        worker.join(2)
    assert not worker.is_alive() and len(errors) == 1
    stream.close.assert_called_once_with(ignore_errors=False)


def test_wake_recording_reports_prepared_capture_time(setup):
    voice, _, recorder, _, _, _ = setup
    now = perf_counter()
    recorder.record.return_value = replace(recorder.record.return_value, capture_started_at=now - 0.9, capture_ended_at=now)
    voice._wake_detector = (Mock(), Mock(), AudioOnlyPrompt)
    voice.read_input()
    voice.tts.jobs.wait(2)
    timings = dict(voice.pipeline.snapshot()[1].timings)
    assert timings["Recording"] == pytest.approx(0.9)
    assert timings["Total"] >= timings["Recording"]


def test_continuous_preference_is_opt_in_and_restored_with_trust(trusted):
    first, create, _ = trusted
    assert not first.continuous_enabled
    first.handle("continuous on")
    second = create(NEON_VOICE_FOLLOWUP_SECONDS=6)
    second.restore_trust()
    assert second.continuous_enabled and second._wake_detector is None
    assert second.settings.NEON_VOICE_FOLLOWUP_SECONDS == 6
    second.handle("continuous off")
    third = create()
    third.restore_trust()
    assert not third.continuous_enabled


def test_default_followup_window_is_ten_seconds():
    assert Settings(LLM_PROVIDER="test").NEON_VOICE_FOLLOWUP_SECONDS == 10


def test_followup_reuses_the_same_agent_history(session, monkeypatch):
    import main

    console, chat, stt, recorder, _ = session
    commands = iter(("/voice stt on", "/voice tts on", "/voice continuous on", "/voice wake on"))
    console.input.side_effect = lambda prompt: "yes" if "[y/N]" in prompt else next(commands)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test", NEON_TTS_CLOUD_ENABLED=True))
    stt.transcribe.side_effect = [make_transcript("My favorite language is Python.", "en"),
                                  make_transcript("What is my favorite language?", "en")]
    chat.generate.side_effect = [LLMResponse(text="I will remember Python."), LLMResponse(text="Python.")]
    edge = Mock(capabilities=Capabilities(online=True, pitch=True))
    edge.name = "edge"
    edge.speak.return_value = PlaybackResult(Voice("en-GB-SoniaNeural", "Sonia", ("en-GB",)), 0.2)
    monkeypatch.setattr(cli, "TTSCommands",
                        lambda settings, con: TTSCommands(settings, con, SpeechService(settings, {"edge": edge})))
    monkeypatch.setattr(cli, "load_detector", lambda: (Mock(), Mock(), AudioOnlyPrompt))
    prompts = iter((False, True, None))

    async def next_input(prompt, listen, ready, *, followup=False):
        expected = next(prompts)
        if expected is None:
            return "/exit"
        assert expected is followup
        async with asyncio.timeout(2):
            while not ready():
                await asyncio.sleep(0.01)
        return listen(Event())

    monkeypatch.setattr(cli, "prompt_or_record", next_input)
    assert main.main() == 0
    assert recorder.record.call_count == 2
    assert [message.text for message in chat.generate.call_args.args[0].messages] == [
        "My favorite language is Python.", "I will remember Python.", "What is my favorite language?",
    ]
