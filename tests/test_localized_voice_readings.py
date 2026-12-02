from unittest.mock import Mock

import httpx
import pytest

from neon.core.agent import NeonAgent
from neon.core.prompts import DIRECT_READING_HINT
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.llm.voice_budget import voice_request_budget
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.voice.pipeline import VoiceAnswer
from neon.voice.stt.base import TranscriptionError
from neon.voice.tts.language import DEVANAGARI
from support.speech_to_text import audio, consent, make_provider
from support.voice_session import arm, setup, transcript


READINGS = {
    "get_battery_status": {"percent": 95.25, "charging": False, "ac_connected": True},
    "get_memory_usage": {"percent": 50, "used_bytes": 8 << 30, "total_bytes": 16 << 30, "available_bytes": 8 << 30},
    "get_cpu_usage": {"percent": 25.5, "logical_cores": 6},
    "get_local_time": {"local_time": "2026-11-27T10:01:02+05:30"},
}


def make_agent(*, detailed=False):
    registry = ToolRegistry()
    handlers = {}
    for name, reading in READINGS.items():
        handlers[name] = registry.tool(name, "Read a verified value.", NoArguments, category="system",
                                       capabilities=frozenset({"system"}),
                                       permission=PermissionLevel.READ_ONLY)(Mock(return_value=reading))
    provider = Mock()
    return (NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock()),
                      response_style="detailed" if detailed else "concise"), provider, handlers)


def answer_for(name):
    return LLMResponse(tool_calls=(ToolCall(name=name, id="reading", arguments={DIRECT_READING_HINT: True}),))


@pytest.mark.parametrize(("name", "value", "questions", "expected"), [
    ("get_battery_status", "95.25", ("What is my battery level?", "My laptop ka battery kitna hai?", "बैटरी कितनी है?"),
     ("Your battery", "Aapki battery", "आपकी बैटरी")),
    ("get_memory_usage", "8", ("How much RAM is available?", "RAM kitni available hai?", "कितनी RAM उपलब्ध है?"),
     ("gibibytes", "available hai", "उपलब्ध है")),
    ("get_cpu_usage", "25.5", ("What is CPU usage?", "Abhi CPU usage kitna hai?", "अभी CPU का उपयोग कितना है?"),
     ("Your current CPU usage", "Abhi CPU usage", "अभी CPU का उपयोग")),
    ("get_local_time", "10:01:02", ("What is the time?", "Abhi kitne baje hain?", "अभी कितने बजे हैं?"),
     ("The local time", "Abhi local time", "स्थानीय समय")),
])
def test_direct_readings_localize_all_languages_without_model_continuation(name, value, questions, expected):
    for index, (question, phrase) in enumerate(zip(questions, expected, strict=True)):
        agent, provider, handlers = make_agent()
        provider.generate.return_value = answer_for(name)
        with voice_request_budget(10, 25, 1):
            reply = agent.respond(question, voice_turn=True, recover_tool_results=True)
        provider.generate.assert_called_once()
        handlers[name].assert_called_once_with()
        assert phrase in reply.spoken_presentation and value in reply.spoken_presentation and value in reply.user_text
        assert bool(DEVANAGARI.search(reply.user_text)) == (index == 2)
        if name == "get_local_time":
            assert READINGS[name]["local_time"] in reply.user_text
            assert "UTC+05:30" in reply.spoken_presentation


@pytest.mark.parametrize(("query", "heading", "localized"), [
    ("What is my battery percentage?", "Recovered answer", "Your battery"),
    ("My laptop ka battery kitna hai?", "Verified readings se jawab mila", "Aapki battery"),
    ("बैटरी कितनी है?", "सत्यापित रीडिंग", "आपकी बैटरी"),
    ("What is my battery percentage? Answer in Hindi.", "सत्यापित रीडिंग", "आपकी बैटरी"),
])
def test_recovered_reading_localizes_heading_and_verified_values(query, heading, localized):
    agent, provider, handlers = make_agent(detailed=True)
    provider.generate.side_effect = [answer_for("get_battery_status"), ProviderError("Read timeout", "timeout")]
    with voice_request_budget(10, 25, 1):
        reply = agent.respond(query, voice_turn=True, recover_tool_results=True)
    assert reply.voice_outcome == "Recovered" and heading in reply.user_text
    assert localized in reply.spoken_presentation and "95.25" in reply.spoken_presentation
    handlers["get_battery_status"].assert_called_once_with()


def test_continuous_tools_switch_english_hinglish_hindi_english(setup):
    voice, console, _, stt, _, edge = setup
    agent, provider, _ = make_agent()
    names = ("get_local_time", "get_battery_status", "get_memory_usage", "get_cpu_usage")
    provider.generate.side_effect = [answer_for(name) for name in names]

    def respond(question):
        with voice_request_budget(10, 25, 1):
            result = agent.respond(question, voice_turn=True, recover_tool_results=True)
        return VoiceAnswer(result.spoken_presentation, result.voice_outcome or "Completed")

    voice.bind_agent(respond, lambda: ("test", "model"))
    stt.transcribe.side_effect = [transcript(question) for question in (
        "What is the time?", "My laptop ka battery kitna hai?", "कितनी RAM उपलब्ध है?", "What is CPU usage?",
    )]
    reset = arm(voice)
    for _ in names:
        assert voice.read_input() == ""
    voice.tts.jobs.wait(2)
    assert [call.args[1].voice for call in edge.speak.call_args_list] == [
        "en-GB-SoniaNeural", "hi-IN-SwaraNeural", "hi-IN-SwaraNeural", "en-GB-SoniaNeural",
    ]
    assert "आपकी battery 95.25 percent है" in edge.speak.call_args_list[1].args[0]
    reset.assert_called_once()
    voice.handle("perf last")
    assert "Detected query language: en" in console.print.call_args.args[0]


def test_current_query_wins_when_speech_arrives_in_english(setup):
    voice, console, _, stt, respond, edge = setup
    stt.transcribe.return_value = transcript("Abhi CPU usage kitna hai?")
    respond.return_value = "CPU usage is 25 percent."
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    assert edge.speak.call_args.args[1].voice == "hi-IN-SwaraNeural"
    voice.handle("perf last")
    assert "Detected language: en | Reason: current query language" in console.print.call_args.args[0]
    assert "Detected query language: hinglish" in console.print.call_args.args[0]


def test_exact_groq_echo_never_returns_a_transcript(consent, audio):
    provider = make_provider(lambda _: httpx.Response(200, json={"text": "No translation or added words."}))
    with pytest.raises(TranscriptionError, match="repeated a recognition hint"):
        provider.transcribe(audio, language="hinglish", consent=consent)


def test_prompt_echo_from_any_transcription_path_never_calls_agent(setup):
    voice, console, _, stt, respond, edge = setup
    stt.transcribe.return_value = transcript("No translation or added words.")
    voice.handle("ask")
    respond.assert_not_called()
    edge.speak.assert_not_called()
    assert "repeated a recognition hint" in str(console.print.call_args_list)


def test_unrelated_voice_tool_call_cannot_read_local_clock():
    agent, provider, handlers = make_agent()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="get_local_time"),))
    with pytest.raises(ProviderError, match="without a time request"):
        agent.respond("Show me an example in Java.", voice_turn=True)
    handlers["get_local_time"].assert_not_called()
    assert "get_local_time" not in {tool.name for tool in provider.generate.call_args.args[0].tools}
