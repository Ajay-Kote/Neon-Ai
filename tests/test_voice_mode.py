import asyncio
from threading import Event, get_ident
from unittest.mock import Mock

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput

import main
from neon.core.config import Settings
from neon.voice import cli
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import SpeechDetection
from neon.voice.trust import VoiceTrust, permission_scopes, write_trust
from neon.voice.vad import NoSpeechDetected
from support.voice_session import session, setup


def inactive():
    return NoSpeechDetected(SpeechDetection("speech start timeout", None, 0, 0))


def install_prompt(monkeypatch, script):
    class Prompt:
        def __init__(self, *, key_bindings):
            self.bindings = key_bindings

        async def prompt_async(self, _):
            def press(key):
                self.bindings.get_bindings_for_keys((key,))[0].handler(None)

            return await script(press)

    monkeypatch.setattr(cli, "load_prompt", lambda: Prompt)


async def wait_for(event):
    assert await asyncio.to_thread(event.wait, 3)


def test_first_question_and_f8_work_with_missing_wake_model(setup, monkeypatch):
    voice, _, recorder, stt, _, _ = setup
    wake_failed, second = Event(), Event()
    loader = Mock(side_effect=AudioError("No local model"))

    def load():
        wake_failed.set()
        assert second.wait(3)
        return loader()

    def record(*, speech_start_timeout, stop):
        assert speech_start_timeout == voice.settings.NEON_VAD_START_TIMEOUT_SECONDS
        if recorder.record.call_count == 2:
            second.set()
            assert stop.wait(3)
            raise RecordingCancelled()
        raise inactive()

    async def script(press):
        await wait_for(wake_failed)
        press(Keys.F8)
        await wait_for(second)
        return "/voice stop"

    recorder.record.side_effect = record
    monkeypatch.setattr(cli, "load_detector", load)
    install_prompt(monkeypatch, script)
    voice.handle("start")
    voice.handle("start")
    loader.assert_not_called()
    assert voice.read_input() == "/voice stop"
    loader.assert_called_once()
    assert recorder.record.call_count == 2
    stt.transcribe.assert_not_called()
    voice.handle("stop")
    voice.console.input.return_value = "typed question"
    assert voice.read_input() == "typed question"
    assert voice.cloud_consent.granted


def test_f8_during_playback_waits_for_output_to_close(setup, monkeypatch):
    voice, _, recorder, stt, _, tts = setup
    playing, closed, new_capture, stopping, allow_close = (Event() for _ in range(5))
    recording = recorder.record.return_value

    def play(_, options, cancel, phase):
        assert options.language == "en"
        assert options.voice == voice.settings.NEON_TTS_VOICE_EN
        phase("playing")
        with cancel.wake_on_cancel(stopping.set):
            playing.set()
            assert stopping.wait(3)
            assert allow_close.wait(3)
            closed.set()
            cancel.check()

    def record(*, speech_start_timeout, stop):
        if recorder.record.call_count == 1:
            return recording
        assert closed.is_set() and voice.tts.jobs.status == "idle"
        assert speech_start_timeout == voice.settings.NEON_VAD_START_TIMEOUT_SECONDS
        new_capture.set()
        assert stop.wait(3)
        raise RecordingCancelled()

    async def script(press):
        await wait_for(playing)
        assert voice.tts.jobs.status == "playing"
        press(Keys.F8)
        await wait_for(stopping)
        assert recorder.record.call_count == 1
        allow_close.set()
        await wait_for(new_capture)
        return "/exit"

    tts.speak.side_effect = play
    recorder.record.side_effect = record
    install_prompt(monkeypatch, script)
    voice.language = "hi"
    voice.tts.restore_voice("configured-voice")
    voice.handle("start")
    assert voice.read_input() == "/exit"
    assert recorder.record.call_count == 2
    assert stt.transcribe.call_args.kwargs["language"] == "hi"
    assert voice.tts.options.voice == "configured-voice"


def test_mute_blocks_f8_and_escape_cancels_capture(setup, monkeypatch):
    voice, _, recorder, stt, _, _ = setup
    opened, muted_closed, reopened, escaped = Event(), Event(), Event(), Event()
    monkeypatch.setattr(cli, "load_detector", Mock(side_effect=AudioError("No local model")))

    def record(*, speech_start_timeout, stop):
        first = recorder.record.call_count == 1
        (opened if first else reopened).set()
        assert stop.wait(3)
        (muted_closed if first else escaped).set()
        raise RecordingCancelled()

    async def script(press):
        await wait_for(opened)
        press(Keys.F9)
        await wait_for(muted_closed)
        press(Keys.F8)
        await asyncio.sleep(0.08)
        assert recorder.record.call_count == 1
        press(Keys.F9)
        press(Keys.F8)
        await wait_for(reopened)
        press(Keys.Escape)
        await wait_for(escaped)
        return "/exit"

    recorder.record.side_effect = record
    install_prompt(monkeypatch, script)
    voice.handle("start")
    assert voice.read_input() == "/exit"
    stt.transcribe.assert_not_called()


def test_start_without_stt_consent_keeps_typed_prompt(setup, monkeypatch):
    voice, _, recorder, _, _, _ = setup
    load = Mock()
    monkeypatch.setattr(cli, "load_prompt", load)
    voice.cloud_consent.revoke()
    voice.handle("start")
    voice.console.input.return_value = "/exit"
    assert voice.read_input() == "/exit"
    recorder.record.assert_not_called()
    load.assert_not_called()


def test_voice_flag_starts_with_restored_grants_without_confirmation(session, monkeypatch):
    console, _, _, recorder, _ = session
    opened = Event()

    def record(*, speech_start_timeout, stop):
        opened.set()
        assert stop.wait(3)
        raise RecordingCancelled()

    async def script(_):
        await wait_for(opened)
        return "/exit"

    settings = Settings(LLM_PROVIDER="test", GROQ_API_KEY="isolated-test-credential", NEON_STT_CLOUD_ENABLED=True)
    monkeypatch.setattr(main, "load_settings", lambda: settings)
    salt = "a" * 64
    scopes = permission_scopes(settings, salt)
    write_trust(cli.TRUST_FILE, VoiceTrust(
        salt=salt, microphone=scopes["microphone"], groq_free_plan=scopes["groq_free_plan"],
        groq_upload=scopes["groq_upload"], spoken_replies=False,
    ))
    original_trust = cli.TRUST_FILE.read_bytes()
    recorder.record.side_effect = record
    install_prompt(monkeypatch, script)
    assert main.main(["--voice"]) == 0
    console.input.assert_not_called()
    recorder.record.assert_called_once()
    assert cli.TRUST_FILE.read_bytes() == original_trust


def test_real_prompt_decodes_f8_and_escape_during_voice_mode(setup, monkeypatch):
    voice, _, recorder, stt, _, _ = setup
    ready, listening, closed = Event(), Event(), Event()
    load_prompt = cli.load_prompt

    def record(*, speech_start_timeout, stop):
        if recorder.record.call_count == 1:
            raise inactive()
        listening.set()
        assert stop.wait(3)
        closed.set()
        raise RecordingCancelled()

    def no_model():
        ready.set()
        raise AudioError("No local model")

    with create_pipe_input() as pipe:
        class Prompt(load_prompt()):
            def __init__(self, **kwargs):
                super().__init__(input=pipe, output=DummyOutput(), **kwargs)
                self.app.ttimeoutlen = 0.05

            async def prompt_async(self, label):
                async def keys():
                    await wait_for(ready)
                    pipe.send_text("\x1b[19~")
                    await wait_for(listening)
                    pipe.send_text("\x1b")
                    await wait_for(closed)
                    pipe.send_text("/exit\r")

                async with asyncio.TaskGroup() as group:
                    group.create_task(keys())
                    prompt = group.create_task(super().prompt_async(label))
                return prompt.result()

        monkeypatch.setattr(cli, "load_prompt", lambda: Prompt)
        monkeypatch.setattr(cli, "load_detector", no_model)
        recorder.record.side_effect = record
        voice.handle("start")
        assert voice.read_input() == "/exit"
    stt.transcribe.assert_not_called()


def test_followup_inactivity_returns_to_wake_standby(setup, monkeypatch):
    voice, _, recorder, stt, _, _ = setup
    standby = Event()
    detector = Mock(return_value=(Mock(), Mock(), Mock()))

    def record(**options):
        if recorder.record.call_count == 1:
            return recording
        if recorder.record.call_count == 2:
            assert options["speech_start_timeout"] == voice.settings.NEON_VOICE_FOLLOWUP_SECONDS
            raise inactive()
        wake = options["wake_capture"]
        standby.set()
        assert wake.stop.wait(3)
        raise RecordingCancelled()

    async def script(_):
        await wait_for(standby)
        return "/exit"

    recording = recorder.record.return_value
    recorder.record.side_effect = record
    monkeypatch.setattr(cli, "load_detector", detector)
    install_prompt(monkeypatch, script)
    voice.handle("start")
    assert voice.read_input() == "/exit"
    detector.assert_called_once()
    stt.transcribe.assert_called_once()


@pytest.mark.parametrize("key", [Keys.Escape, Keys.F9])
def test_cancelling_during_stt_discards_result_before_chat(setup, monkeypatch, key):
    voice, console, _, stt, respond, tts = setup
    transcribing, reply = Event(), Event()
    transcript = stt.transcribe.return_value

    def transcribe(*args, **kwargs):
        transcribing.set()
        assert reply.wait(3)
        return transcript

    def no_model():
        raise AudioError("No local model")

    async def script(press):
        await wait_for(transcribing)
        press(key)
        reply.set()
        await wait_for(cancelled)
        return "/exit"

    cancelled = Event()
    console.print.side_effect = lambda text, **_: cancelled.set() if "Voice interaction cancelled" in text else None
    stt.transcribe.side_effect = transcribe
    monkeypatch.setattr(cli, "load_detector", no_model)
    install_prompt(monkeypatch, script)
    voice.handle("start")
    assert voice.read_input() == "/exit"
    respond.assert_not_called()
    tts.speak.assert_not_called()


@pytest.mark.parametrize(("prompt", "preview", "language"), [
    ("Open Notepad", "Opening Notepad.", "en"),
    ("नोटपैड खोलो", "नोटपैड खोल रही हूँ।", "hi"),
    ("Notepad kholo", "Notepad khol rahi hoon.", "hinglish"),
])
def test_action_preview_finishes_before_returning_to_dispatch(setup, prompt, preview, language):
    voice, _, _, _, _, tts = setup
    voice._mode_cancel = Event()
    voice._mode_reply = True
    voice.speak_action_preview(prompt, preview)
    tts.speak.assert_called_once()
    assert tts.speak.call_args.args[1].language == language
    assert voice.tts.jobs.status == "idle"


def test_escape_during_action_preview_stops_speech_and_blocks_dispatch(setup, monkeypatch):
    voice, console, _, _, respond, tts = setup
    playing, stopped, cancelled = Event(), Event(), Event()
    dispatch = Mock()

    def play(_, options, cancel, phase):
        with cancel.wake_on_cancel(stopped.set):
            playing.set()
            assert stopped.wait(3)
            cancel.check()

    def respond_with_action(_):
        voice.speak_action_preview("Open Notepad", "Opening Notepad.")
        voice.check_turn_cancelled()
        dispatch()

    async def script(press):
        await wait_for(playing)
        press(Keys.Escape)
        await wait_for(cancelled)
        return "/exit"

    console.print.side_effect = lambda text, **_: cancelled.set() if "Voice interaction cancelled" in text else None
    tts.speak.side_effect = play
    respond.side_effect = respond_with_action
    install_prompt(monkeypatch, script)
    voice.handle("start")
    assert voice.read_input() == "/exit"
    assert stopped.is_set()
    dispatch.assert_not_called()


def test_tool_confirmation_runs_on_the_terminal_thread(setup, monkeypatch):
    voice, _, recorder, _, respond, tts = setup
    confirmed, following = Event(), Event()
    terminal_thread = get_ident()
    recording = recorder.record.return_value

    def confirm():
        assert get_ident() == terminal_thread
        confirmed.set()
        return True

    def respond_with_tool(_):
        assert get_ident() != terminal_thread
        assert voice.confirm_in_terminal(confirm)
        return "Tool completed."

    def record(*, speech_start_timeout, stop):
        if recorder.record.call_count == 1:
            return recording
        following.set()
        assert stop.wait(3)
        raise RecordingCancelled()

    with create_pipe_input() as pipe:
        load_prompt = cli.load_prompt

        class Prompt(load_prompt()):
            def __init__(self, **kwargs):
                super().__init__(input=pipe, output=DummyOutput(), **kwargs)

            async def prompt_async(self, label):
                async def exit_after_followup():
                    await wait_for(following)
                    pipe.send_text("/exit\r")

                async with asyncio.TaskGroup() as group:
                    group.create_task(exit_after_followup())
                    prompt = group.create_task(super().prompt_async(label))
                return prompt.result()

        voice.tts.cloud_authorized = False
        respond.side_effect = respond_with_tool
        recorder.record.side_effect = record
        monkeypatch.setattr(cli, "load_prompt", lambda: Prompt)
        voice.handle("start")
        assert voice.read_input() == "/exit"
    assert confirmed.is_set()
    tts.speak.assert_not_called()
