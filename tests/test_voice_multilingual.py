from unittest.mock import Mock

import pytest

from neon.core.config import load_settings
from neon.llm.base import LLMResponse
from neon.voice import cli
from neon.voice.tts.base import Capabilities, PlaybackResult, Voice
from neon.voice.tts.cli import TTSCommands
from neon.voice.tts.language import TerminalLanguage, query_language, speech_script
from neon.voice.tts.service import SpeechService
from test_voice_pipeline import setup, transcript
from test_voice_pipeline_cli import make_transcript, session


@pytest.mark.parametrize(("question", "answer", "language", "voice_id", "spoken"), [
    ("How much RAM is free?", "16 GB RAM is free.", "en", "en-GB-SoniaNeural", "16 GB RAM is free."),
    ("कितनी RAM खाली है?", "16 GB RAM खाली है।", "hi", "hi-IN-SwaraNeural", "16 GB RAM खाली है।"),
    ("Kitni RAM free hai?", "Aapke system mein 16 GB RAM free hai.", "hinglish", "hi-IN-SwaraNeural",
     "आपके system में 16 GB RAM free है."),
    ("Please reply in Hindi.", "जी, बिल्कुल।", "hi", "hi-IN-SwaraNeural", "जी, बिल्कुल।"),
    ("???", "अभी 16 GB RAM खाली है।", "hi", "hi-IN-SwaraNeural", "अभी 16 GB RAM खाली है।"),
])
def test_reply_uses_language_specific_voice_and_reports_selection(setup, question, answer, language, voice_id, spoken):
    voice, console, _, stt, respond, edge = setup
    stt.transcribe.return_value = transcript(question)
    respond.return_value = answer
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    text, options, *_ = edge.speak.call_args.args
    assert (text, options.language, options.voice) == (spoken, language, voice_id)
    voice.handle("perf last")
    assert f"{voice_id} ({language})" in console.print.call_args.args[0]


def test_roman_hindi_conversion_preserves_technical_terms_amounts_and_identifiers():
    value = "Main aapki help kar sakti hoon. 5 GHz band par CPU usage 25% hai; `hai --rate 12 ms` chalu hai."
    assert speech_script(value, "hinglish") == (
        "मैं आपकी help कर सकती हूँ. 5 GHz band पर CPU usage 25% है; `hai --rate 12 ms` चालू है."
    )
    assert speech_script("The main drive has 5 GB free.", "en") == "The main drive has 5 GB free."


def test_configured_hinglish_voice_and_manual_override(setup, tmp_path):
    voice, _, _, stt, respond, edge = setup
    path = tmp_path / ".env"
    path.write_text("LLM_PROVIDER=test\nNEON_TTS_VOICE_HINGLISH=hi-IN-MadhurNeural\n", encoding="utf-8")
    voice.tts.settings = load_settings(path).model_copy(update={"NEON_TTS_CLOUD_ENABLED": True})
    stt.transcribe.return_value = transcript("Kitna RAM free hai?")
    respond.return_value = "16 GB RAM free hai."
    for choice, expected in [("auto", "hi-IN-MadhurNeural"), ("en-GB-SoniaNeural", "en-GB-SoniaNeural"),
                             ("auto", "hi-IN-MadhurNeural")]:
        voice.handle(f"tts voice {choice}")
        voice.handle("ask")
        voice.tts.jobs.wait(2)
        assert edge.speak.call_args.args[1].voice == expected


def test_terminal_hinglish_romanizes_words_split_across_deltas():
    terminal = TerminalLanguage(query_language("Kitni RAM free hai?"))
    rendered = "".join(terminal.render(part, final=False) for part in ("16 GB RAM खा", "ली है", "।")) + terminal.render("")
    assert rendered == "16 GB RAM khaali hai।"
    hindi = TerminalLanguage(query_language("कितनी RAM खाली है?"))
    assert hindi.render("16 GB RAM खाली है।") == "16 GB RAM खाली है।"


def test_language_switches_with_current_query_and_pins_streamed_voice(session, monkeypatch):
    import main

    console, chat, stt, _, _ = session
    settings = main.load_settings().model_copy(update={"NEON_TTS_CLOUD_ENABLED": True, "NEON_VOICE_REPLY_ENABLED": True})
    monkeypatch.setattr(main, "load_settings", lambda: settings)
    edge = Mock(capabilities=Capabilities(online=True, pitch=True))
    edge.name = "edge"
    edge.speak.side_effect = lambda text, options, *_: PlaybackResult(Voice(options.voice, "Voice", ("hi-IN",)), 0.1)
    monkeypatch.setattr(cli, "TTSCommands",
                        lambda settings, con: TTSCommands(settings, con, SpeechService(settings, {"edge": edge})))
    commands = iter(("/voice stt on", "/voice tts on", "/voice ask", "/voice ask --no-tools", "/exit"))
    console.input.side_effect = lambda prompt: "yes" if "[y/N]" in prompt else next(commands)
    stt.transcribe.side_effect = [make_transcript("Please check the computer.", "en"),
                                  make_transcript("Kitna RAM free hai?", "hinglish")]
    chat.generate.return_value = LLMResponse(text="The computer is ready.")
    first = "Aapke computer mein 16 GB RAM खाली है।"
    second = " CPU usage abhi 25 percent hai."

    def generate(request, publish):
        assert [m.text for m in request.messages][-2:] == ["The computer is ready.", "Kitna RAM free hai?"]
        publish(first[:first.index("खाली") + 2])
        publish(first[first.index("खाली") + 2:] + second)
        return LLMResponse(text=first + second)

    chat.generate_stream.side_effect = generate
    # Simulate time at the terminal after the first spoken reply and before exiting the second.
    original = cli.VoiceCommands.read_input

    def read_input(self):
        self.tts.jobs.wait(2)
        return original(self)

    monkeypatch.setattr(cli.VoiceCommands, "read_input", read_input)
    assert main.main() == 0
    assert [call.args[1].voice for call in edge.speak.call_args_list] == [
        "en-GB-SoniaNeural", "hi-IN-SwaraNeural", "hi-IN-SwaraNeural",
    ]
    assert "आपके computer में 16 GB RAM खाली है।" == edge.speak.call_args_list[1].args[0]
    assert "CPU usage अभी 25 percent है." == edge.speak.call_args_list[2].args[0]
    terminal = "".join(call.args[0] for call in console.print.call_args_list if call.kwargs.get("end") == "")
    assert "16 GB RAM khaali hai" in terminal
    assert "खाली" not in terminal
    assert chat.generate.call_count == chat.generate_stream.call_count == 1
