from threading import Event
from unittest.mock import Mock

import pytest

from neon.voice import audio
from neon.voice.models import SpeechDetection
from neon.voice.stt.base import TranscriptionError
from neon.voice.tts.base import PlaybackResult, Voice
from neon.voice.vad import NoSpeechDetected
from test_voice_audio import capture, feed
from test_voice_pipeline import output, setup, transcript
from test_voice_trust import trusted
from test_voice_vad import FakeDetector, QUIET


def hold_speech(edge, started, cleaned):
    def play(text, options, cancel, phase):
        wake = Event()
        try:
            with cancel.wake_on_cancel(wake.set):
                phase("playing")
                started.set()
                assert wake.wait(2)
            cancel.check()
        finally:
            cleaned.set()

    edge.speak.side_effect = play


def test_manual_barge_stops_output_then_captures_once_and_preserves_language(setup):
    voice, console, recorder, stt, respond, edge = setup
    started, cleaned = Event(), Event()
    next_started, next_cleaned = Event(), Event()
    cleanups = [cleaned, cleaned, next_cleaned]
    seen = []

    def record(**options):
        seen.append((cleanups[len(seen)].is_set(), voice.tts.jobs.status, options.get("vad")))
        return recorder.record.return_value

    recorder.record.side_effect = record
    stt.transcribe.side_effect = [transcript("What is available?"), transcript("Abhi kitni RAM free hai?"),
                                  transcript("Now answer in English.")]
    respond.side_effect = ["The computer is ready.", "16 GB RAM available hai.", "It is ready."]
    hold_speech(edge, started, cleaned)
    first_playback = edge.speak.side_effect
    hold_speech(edge, next_started, next_cleaned)
    second_playback = edge.speak.side_effect

    def speak_after_interrupt(text, options, *_):
        return PlaybackResult(Voice(options.voice, "Voice", ("en-GB",)), 0.2)

    playbacks = iter((first_playback, second_playback, speak_after_interrupt))
    edge.speak.side_effect = lambda *args: next(playbacks)(*args)
    voice.handle("vad off")
    voice.handle("ask")
    assert started.wait(2)
    voice.handle("barge interrupt")
    assert recorder.record.call_count == 1 and not cleaned.is_set()
    voice.handle("barge on")
    voice.handle("barge interrupt")
    assert cleaned.is_set()
    assert next_started.wait(2)
    voice.handle("barge interrupt")
    voice.tts.jobs.wait(2)
    assert seen == [(False, "idle", None), (True, "idle", True), (True, "idle", True)]
    assert respond.call_count == stt.transcribe.call_count == 3
    assert [call.args[1].voice for call in edge.speak.call_args_list] == [
        "en-GB-SoniaNeural", "hi-IN-SwaraNeural", "en-GB-SoniaNeural",
    ]
    voice.handle("barge status")
    assert "Interrupt requests: 2" in output(console) and "300 ms target" in output(console)


@pytest.mark.parametrize("failure", ["noise", "provider", "consent"])
def test_interruption_failures_end_cleanly_without_replaying_original_turn(setup, failure):
    voice, _, recorder, stt, respond, edge = setup
    started, cleaned = Event(), Event()
    hold_speech(edge, started, cleaned)
    voice.handle("ask")
    assert started.wait(2)
    voice.handle("barge on")
    if failure == "noise":
        recorder.record.side_effect = NoSpeechDetected(SpeechDetection("speech start timeout", None, 0, 0))
    elif failure == "provider":
        stt.transcribe.side_effect = TranscriptionError("Transcription failed.")
    else:
        voice.cloud_consent.revoke()
    voice.handle("barge interrupt")
    respond.assert_called_once()
    assert cleaned.is_set() and voice.tts.jobs.status == "idle"
    assert stt.transcribe.call_count == (2 if failure == "provider" else 1)
    assert recorder.record.call_count == (1 if failure == "consent" else 2)


def test_cleanup_timeout_prevents_capture(setup, monkeypatch):
    voice, console, recorder, stt, _, _ = setup
    jobs = Mock(status="playing")
    monkeypatch.setattr(voice.tts, "jobs", jobs)
    voice.handle("barge on")
    voice.handle("barge interrupt")
    jobs.stop.assert_called_once()
    jobs.wait.assert_called_once_with(2)
    recorder.record.assert_not_called()
    stt.transcribe.assert_not_called()
    assert "still closing" in output(console)


def test_speaker_audio_cannot_trigger_capture_and_non_speech_closes_stream(setup, capture, monkeypatch):
    voice, _, _, stt, _, edge = setup
    recorder, backend = capture
    voice.recorder = recorder
    monkeypatch.setattr(audio, "create_detector", FakeDetector)
    started, cleaned = Event(), Event()
    hold_speech(edge, started, cleaned)
    voice.handle("barge on")
    voice.tts.speak("Audio from the speaker.")
    assert started.wait(2)
    backend.RawInputStream.assert_not_called()
    stream = backend.RawInputStream.return_value
    stream.start.side_effect = lambda: feed(backend, QUIET * 250)
    voice.handle("barge interrupt")
    assert cleaned.is_set()
    backend.RawInputStream.assert_called_once()
    stream.close.assert_called_once_with(ignore_errors=False)
    stt.transcribe.assert_not_called()


def test_manual_barge_preference_is_off_by_default_and_restored_from_trust(trusted):
    first, create, _ = trusted
    assert not first.barge_enabled
    first.handle("barge on")
    second = create()
    second.restore_trust()
    assert second.barge_enabled and second._wake_detector is None
    second.handle("barge off")
    third = create()
    third.restore_trust()
    assert not third.barge_enabled
