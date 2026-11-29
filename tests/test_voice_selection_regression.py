from unittest.mock import Mock

import pytest

from neon.voice.tts.base import PlaybackResult, Voice
from neon.voice.tts.language import query_language, resolve_reply_language
from neon.voice.trust import read_trust
from test_voice_continuous import arm
from test_voice_pipeline import setup, transcript
from test_voice_trust import trusted


def test_continuous_reply_switches_sonia_swara_sonia_for_reported_followup(setup):
    voice, console, recorder, stt, respond, edge = setup
    stt.transcribe.side_effect = [transcript("Show me an example."), transcript("Mujhe Java mein"),
                                  transcript("Now explain the loop in English.")]
    respond.side_effect = ["Here is an example.", "Bilkul, main aapko Java mein samjhaungi.",
                           "The loop prints each item."]
    edge.speak.side_effect = lambda text, options, *_: PlaybackResult(Voice(options.voice, "Test", ("en-GB",)), 0.2)
    detector_reset = arm(voice)
    for _ in range(3):
        assert voice.read_input() == ""
    voice.tts.jobs.wait(2)
    assert [call.args[1].voice for call in edge.speak.call_args_list] == [
        "en-GB-SoniaNeural", "hi-IN-SwaraNeural", "en-GB-SoniaNeural",
    ]
    assert edge.speak.call_args_list[1].args[0] == "बिल्कुल, मैं आपको Java में समझाऊँगी."
    assert [call.args[0] for call in respond.call_args_list][1] == "Mujhe Java mein"
    detector_reset.assert_called_once()
    assert all("speech_start_timeout" in call.kwargs for call in recorder.record.call_args_list[1:])
    voice.handle("tts status")
    assert "Reason: explicit language request" in console.print.call_args.args[0]


@pytest.mark.parametrize("text", ["Mujhe Java mein", "MUJHE JAVA MEIN", "Java me", "Java main."])
def test_short_roman_hindi_is_hinglish(text):
    assert query_language(text) == "hinglish"


def test_language_comes_from_reply_and_honors_explicit_requests():
    assert query_language("How does the Java main method work?") == "en"
    current = resolve_reply_language("Tell me about the example.", "Yeh Java mein chalega.")
    assert (current.detected, current.selected, current.reason) == ("hinglish", "hinglish", "current response language")
    assert current.speech_text("Yeh Java mein chalega.") == "यह Java में चलेगा."
    requested = resolve_reply_language("Please answer in Hindi.", "Here is the example.")
    assert (requested.detected, requested.selected, requested.reason) == ("en", "hi", "explicit language request")
    assert resolve_reply_language("Hindi mein.", "The example.").selected == "hi"
    assert resolve_reply_language("Mujhe Java mein", "Java.").selected == "hinglish"
    assert resolve_reply_language("Mujhe Java mein", "Bilkul.").speech_text("Bilkul.") == "बिल्कुल."


def test_config_override_manual_choice_and_auto_across_restarts(trusted):
    _, create, path = trusted

    def restart():
        instance = create(NEON_TTS_VOICE="en-GB-SoniaNeural")
        instance.restore_trust()
        return instance

    def speak(instance):
        result = Mock()
        result.provider = "edge"
        result.playback = PlaybackResult(Voice("test", "Test", ("en-GB",)), 0.1)
        instance.tts.service.speak = Mock(return_value=result)
        language = resolve_reply_language("Mujhe Java mein", "Bilkul, Java mein samjhaungi.")
        instance.tts.start_speech(language.speech_text("Bilkul, Java mein samjhaungi."), reply=True, reply_language=language)
        instance.tts.jobs.wait(2)
        return instance.tts.service.speak.call_args.args[2].voice, instance.tts.last_reply_selection

    first = restart()
    selected, diagnostic = speak(first)
    assert selected == "en-GB-SoniaNeural"
    assert "Detected language: hinglish | Reason: manual voice from configuration | Manual voice override: on" in diagnostic
    first.handle("tts voice en-IN-NeerjaNeural")
    assert read_trust(path).tts_voice == "en-IN-NeerjaNeural"
    second = restart()
    selected, diagnostic = speak(second)
    assert selected == "en-IN-NeerjaNeural" and "manual voice from trusted settings" in diagnostic
    second.handle("tts voice auto")
    saved = read_trust(path)
    assert saved.tts_voice == "auto" and saved.groq_allowed and saved.edge
    third = restart()
    selected, diagnostic = speak(third)
    assert selected == "hi-IN-SwaraNeural"
    assert "Reason: current response language | Manual voice override: off" in diagnostic
