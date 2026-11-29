from threading import Event
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

import main
from neon.core.config import ENV_FIELDS, Settings, load_settings
from neon.llm.base import LLMResponse
from neon.voice import cli as voice_cli
from neon.voice.tts.base import (
    Cancellation, Capabilities, OnlineSpeechUnavailable, PlaybackResult, SpeechCancelled, SpeechError,
    SpeechOptions, Voice,
)
from neon.voice.tts.cli import SAMPLES, TTSCommands
from neon.voice.tts.service import MAX_TEXT_CHARS, SpeechService

VOICE = Voice("VoiceId", "Test Voice", ("en-IN",), "Male")


@pytest.fixture
def providers():
    result = {}
    for name, online in (("edge", True), ("sapi", False)):
        provider = Mock(capabilities=Capabilities(online, online))
        provider.name = name
        provider.voices.return_value = (VOICE,)
        provider.speak.return_value = PlaybackResult(VOICE, 0.5)
        result[name] = provider
    return result


def commands(providers, **overrides):
    settings = Settings.model_validate({"LLM_PROVIDER": "test", **overrides})
    console = Mock()
    return TTSCommands(settings, console, SpeechService(settings, providers)), console


def printed(console):
    return "\n".join(call.args[0] for call in console.print.call_args_list)


def test_tts_defaults_and_capabilities_do_not_open_provider(providers):
    tts, console = commands(providers)
    tts.handle("status")
    tts.handle("providers")
    tts.handle("help")
    tts.speak("Hello")
    assert "TTS: disabled | Provider: edge" in printed(console)
    assert "Cloud authorized: No" in printed(console)
    assert "Playback: idle | Offline fallback: disabled" in printed(console)
    assert "edge | online" in printed(console)
    assert "sapi | offline" in printed(console)
    assert "/voice speak <text>" in printed(console)
    assert "Use /voice tts on" in printed(console)
    console.input.assert_not_called()
    for provider in providers.values():
        provider.voices.assert_not_called()
        provider.speak.assert_not_called()


@pytest.mark.parametrize(("field", "value"), [
    ("NEON_TTS_PROVIDER", "other"), ("NEON_TTS_LANGUAGE", "fr"), ("NEON_TTS_VOICE", "../bad id"),
    ("NEON_TTS_RATE", -51), ("NEON_TTS_RATE", 1.5), ("NEON_TTS_VOLUME", -1), ("NEON_TTS_VOLUME", 101),
    ("NEON_TTS_PITCH", -51), ("NEON_TTS_PITCH", 51), ("NEON_TTS_TIMEOUT_SECONDS", 0),
    ("NEON_TTS_TIMEOUT_SECONDS", 61), ("NEON_TTS_OFFLINE_FALLBACK_ENABLED", "invalid"),
])
def test_config_rejects_invalid_settings(field, value):
    with pytest.raises(ValidationError):
        Settings(LLM_PROVIDER="test", **{field: value})


def test_loads_tts_env_file_without_requiring_credentials(tmp_path, monkeypatch):
    for field in ENV_FIELDS:
        monkeypatch.delenv(field, raising=False)
    config = tmp_path / ".env"
    config.write_text(
        "LLM_PROVIDER=test\nNEON_TTS_ENABLED=true\nNEON_TTS_PROVIDER=sapi\nNEON_TTS_LANGUAGE=hinglish\n"
        "NEON_TTS_RATE=-10\nNEON_TTS_VOLUME=75\nNEON_TTS_OFFLINE_FALLBACK_ENABLED=true\n",
        encoding="utf-8",
    )
    settings = load_settings(config)
    assert settings.NEON_TTS_ENABLED and settings.NEON_TTS_OFFLINE_FALLBACK_ENABLED
    assert settings.NEON_TTS_PROVIDER == "sapi" and settings.NEON_TTS_LANGUAGE == "hinglish"
    assert settings.NEON_TTS_RATE == -10 and settings.NEON_TTS_VOLUME == 75
    assert not settings.NEON_TTS_CLOUD_ENABLED


def test_online_config_gate_and_permission_separate(providers):
    tts, console = commands(providers)
    tts.handle("on")
    assert "disabled in configuration" in printed(console)
    console.input.assert_not_called()
    permitted, console = commands(providers, NEON_TTS_ENABLED=True, NEON_TTS_CLOUD_ENABLED=True)
    permitted.speak("Hello")
    permitted.handle("voices")
    assert "not authorized" in printed(console)
    for reply in ("No", KeyboardInterrupt(), "yes"):
        console.input.side_effect = [reply]
        permitted.handle("on")
    assert "text leaves this computer" in printed(console)
    assert "authorization declined" in printed(console)
    assert permitted.cloud_authorized
    providers["edge"].speak.assert_not_called()
    providers["edge"].voices.assert_not_called()
    permitted.handle("voices")
    permitted.jobs.wait(2)
    providers["edge"].voices.assert_called_once()
    assert "VoiceId | Test Voice | en-IN | Male" in printed(console)


@pytest.mark.parametrize("language", ["en", "hi", "hinglish", "auto"])
def test_offline_speech_uses_language_sample_without_cloud(providers, language):
    tts, console = commands(providers, NEON_TTS_PROVIDER="sapi")
    tts.handle("on")
    tts.handle(f"language {language}")
    tts.handle("test")
    tts.jobs.wait(2)
    assert providers["sapi"].speak.call_args.args[0] == SAMPLES[language]
    assert providers["sapi"].speak.call_args.args[1].language == language
    assert "TTS completed using sapi" in printed(console)
    assert "Preparation:" in printed(console)
    providers["edge"].speak.assert_not_called()
    console.input.assert_not_called()


def test_session_options_and_provider_switch(providers):
    tts, console = commands(providers, NEON_TTS_CLOUD_ENABLED=True)
    console.input.return_value = "yes"
    for command in ("on", "rate -20", "volume 65", "pitch 12", "voice VoiceId", "language hinglish", "provider sapi"):
        tts.handle(command)
    assert tts.provider == "edge"
    assert "Set pitch to 0" in printed(console)
    for command in ("pitch 0", "provider sapi", "pitch 5", "rate NaN", "volume 101", "language invalid", "status"):
        tts.handle(command)
    assert tts.options == SpeechOptions(language="hinglish", rate=-20, volume=65)
    assert "Cloud authorized: No" in printed(console)
    assert "Pitch: unsupported" in printed(console)
    assert "whole number" in printed(console)
    assert "Choose auto, en, hi or hinglish" in printed(console)
    tts.handle("provider edge")
    tts.speak("Hello")
    assert "not authorized" in printed(console)
    providers["edge"].speak.assert_not_called()


@pytest.mark.parametrize("text", ["", "A" * (MAX_TEXT_CHARS + 1), "secret=hidden-value", "raw-configured-key", "abc\x00def"])
def test_invalid_and_credential_text_rejected_before_synthesis(providers, text, caplog):
    tts, console = commands(providers, NEON_TTS_PROVIDER="sapi", GROQ_API_KEY="raw-configured-key")
    tts.handle("on")
    tts.speak(text)
    tts.jobs.wait(2)
    assert not text or text not in printed(console) + caplog.text
    providers["sapi"].speak.assert_not_called()


def test_opt_in_fallback_requires_authorized_online_attempt(providers):
    tts, console = commands(
        providers, NEON_TTS_CLOUD_ENABLED=True, NEON_TTS_OFFLINE_FALLBACK_ENABLED=True,
    )
    providers["edge"].speak.side_effect = OnlineSpeechUnavailable("Edge unavailable.")
    tts.speak("Hello")
    providers["sapi"].speak.assert_not_called()
    console.input.return_value = "y"
    tts.handle("on")
    tts.handle("voice OnlineVoice")
    tts.speak("Hello")
    tts.jobs.wait(2)
    assert providers["sapi"].speak.call_args.args[1].voice == "auto"
    assert "offline SAPI fallback" in printed(console)
    assert "sapi (offline fallback)" in printed(console)
    assert tts.provider == "edge"


@pytest.mark.parametrize(("provider", "enabled", "pitch", "failure"), [
    ("edge", False, 0, OnlineSpeechUnavailable("offline")),
    ("edge", True, 0, SpeechError("No compatible output device.")),
    ("edge", True, 0, SpeechCancelled("TTS stopped.")),
    ("edge", True, 10, OnlineSpeechUnavailable("offline")),
    ("sapi", True, 0, SpeechError("offline")),
])
def test_fallback_never_masks_cancellation_output_error_pitch_or_offline_failure(providers, provider, enabled, pitch, failure):
    settings = Settings(
        LLM_PROVIDER="test", NEON_TTS_CLOUD_ENABLED=True, NEON_TTS_OFFLINE_FALLBACK_ENABLED=enabled,
    )
    service = SpeechService(settings, providers)
    providers[provider].speak.side_effect = failure
    with pytest.raises(SpeechError):
        service.speak(provider, "Hello", SpeechOptions(pitch=pitch), True, Cancellation(), Mock())
    providers["sapi" if provider == "edge" else "edge"].speak.assert_not_called()


def test_stop_interrupts_background_playback_and_prevents_overlap(providers):
    tts, console = commands(providers, NEON_TTS_PROVIDER="sapi", NEON_TTS_ENABLED=True)
    started, wake = Event(), Event()

    def speak(text, options, cancel, phase):
        with cancel.wake_on_cancel(wake.set):
            phase("playing")
            started.set()
            if not wake.wait(2):
                raise SpeechError("Test did not cancel playback.")
            cancel.check()

    providers["sapi"].speak.side_effect = speak
    tts.speak("Private first text")
    assert started.wait(2)
    tts.handle("status")
    tts.speak("Private second text")
    tts.handle("stop")
    tts.jobs.wait(2)
    assert "Playback: playing" in printed(console)
    assert "TTS is busy" in printed(console)
    assert "TTS stopped." in printed(console)
    assert "Private" not in printed(console)
    assert tts.jobs.status == "idle"
    providers["sapi"].speak.assert_called_once()


@pytest.mark.parametrize("command", ["tts off", "off", "exit"])
def test_tts_authorization_revoked_without_using_stt_consent(providers, monkeypatch, command):
    tts, console = commands(providers, NEON_TTS_CLOUD_ENABLED=True)
    monkeypatch.setattr(voice_cli, "TTSCommands", lambda settings, term: tts)
    voice = voice_cli.VoiceCommands(tts.settings, console)
    voice.cloud_consent.grant(free_plan_confirmed=True, upload_approved=True)
    assert not tts.cloud_authorized
    console.input.return_value = "yes"
    voice.handle("tts on")
    assert tts.cloud_authorized
    if command == "exit":
        voice.close()
    else:
        voice.handle(command)
    assert not tts.cloud_authorized
    assert not tts.enabled
    assert voice.cloud_consent.granted is (command == "tts off")
    providers["edge"].speak.assert_not_called()


def test_capture_never_starts_while_tts_is_active(providers, monkeypatch):
    tts, console = commands(providers)
    monkeypatch.setattr(voice_cli, "TTSCommands", lambda settings, term: tts)
    monkeypatch.setattr(type(tts.jobs), "status", property(lambda self: "playing"))
    voice = voice_cli.VoiceCommands(tts.settings, console)
    voice.recorder = Mock()
    voice.handle("test")
    assert "before recording" in printed(console)
    voice.recorder.record.assert_not_called()


def test_main_speak_routes_only_to_tts_and_does_not_enter_chat_history(providers, monkeypatch, caplog):
    tts, console = commands(providers, NEON_TTS_PROVIDER="sapi", NEON_TTS_ENABLED=True)
    conversation = Mock(model="gemini-test", generate=Mock(return_value=LLMResponse(text="Text response.")))
    router = Mock(create=Mock(return_value=conversation))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "load_settings", lambda: tts.settings)
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(voice_cli, "TTSCommands", lambda settings, term: tts)
    inputs = iter(["/voice speak Private instructions", "Hello chat", "/exit"])

    def input_line(*args):
        tts.jobs.wait(2)
        return next(inputs)

    console.input.side_effect = input_line
    assert main.main() == 0
    providers["sapi"].speak.assert_called_once()
    conversation.generate.assert_called_once()
    assert [item.text for item in conversation.generate.call_args.args[0].messages] == ["Hello chat"]
    assert "Private instructions" not in printed(console) + caplog.text
    assert not tts.enabled
