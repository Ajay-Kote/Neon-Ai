from array import array
from unittest.mock import Mock

import httpx
import pytest

import main
from neon.core.config import Settings
from neon.llm.base import LLMResponse
from neon.voice import cli
from neon.voice.errors import AudioError, RecordingCancelled
from neon.voice.models import Recording
from neon.voice.stt import normalization
from neon.voice.stt.groq import GroqSpeechToText

STT_ON = ["/voice stt on", "yes", "yes"]
TEST_KEY = "private-mock-key"


@pytest.fixture
def terminal(monkeypatch):
    console = Mock()
    provider = Mock(model="gemini-test", generate=Mock(return_value=LLMResponse(text="Text response")))
    fake_router = Mock(create=Mock(return_value=provider))
    recorder = Mock(enabled=True)
    recording = Recording(16000, array("h", [146, -146] * 800).tobytes())

    def record(*, before_start, seconds=0.1):
        before_start(seconds)
        return recording

    recorder.record.side_effect = record
    handler = Mock(return_value=httpx.Response(200, json={"text": "मेरे laptop की battery कितनी है? [literal]"}))
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "LLMRouter", lambda: fake_router)
    monkeypatch.setattr(cli, "AudioRecorder", lambda settings: recorder)
    monkeypatch.setattr(
        cli, "create_stt_provider",
        lambda settings: GroqSpeechToText(settings, transport=httpx.MockTransport(handler)),
    )

    def run(commands, **overrides):
        settings = Settings.model_validate({
            "GEMINI_API_KEY": "test-gemini", "GEMINI_MODEL": "gemini-test",
            "GROQ_API_KEY": TEST_KEY, "NEON_STT_CLOUD_ENABLED": True, **overrides,
        })
        monkeypatch.setattr(main, "load_settings", lambda: settings)
        console.input.side_effect = [*commands, "/exit"]
        console.print.reset_mock()
        assert main.main() == 0
        assert fake_router.create.call_args.args[0].LLM_PROVIDER == "gemini"
        return "\n".join(call.args[0] for call in console.print.call_args_list)

    return run, console, recorder, handler, provider


def test_transcription_display_does_not_change_chat_or_log_private_data(terminal, caplog):
    run, console, recorder, handler, provider = terminal
    transcript = "मेरे laptop की battery कितनी है? [literal]"
    output = run(["/voice on", *STT_ON, "/voice stt language hi", "/voice transcribe", "Hello"])
    assert "Audio leaves this computer" in output
    assert "quotas and billing settings" in output
    assert "verified in Groq Console" in str(console.input.call_args_list)
    assert "Allow microphone audio uploads" in str(console.input.call_args_list)
    assert output.index("Recording for") < output.index("Recording completed") < output.index("Transcribing using")
    assert f"Transcript: {transcript}" in output
    assert "Transcription latency:" in output
    console.print.assert_any_call(f"Transcript: {transcript}", markup=False, highlight=False)
    recorder.record.assert_called_once()
    handler.assert_called_once()
    provider.generate.assert_called_once()
    assert [message.text for message in provider.generate.call_args.args[0].messages] == ["Hello"]
    assert transcript not in caplog.text
    assert TEST_KEY not in output + caplog.text
    assert "RIFF" not in output + caplog.text


@pytest.mark.parametrize(
    ("commands", "overrides", "message"),
    [
        (["/voice on", "/voice transcribe"], {}, "Use /voice stt on"),
        (["/voice stt on", "no", "/voice transcribe"], {}, "Confirm the organization's Free plan"),
        (["/voice stt on", "yes", "no", "/voice transcribe"], {}, "remains disabled"),
        (["/voice stt on", KeyboardInterrupt(), "/voice transcribe"], {}, "authorization cancelled"),
        (["/voice stt on", "/voice transcribe"], {"GROQ_API_KEY": None}, "Set GROQ_API_KEY"),
        (["/voice stt on", "/voice transcribe"], {"NEON_STT_CLOUD_ENABLED": False}, "disabled in configuration"),
        (STT_ON + ["/voice stt off", "/voice transcribe"], {}, "authorization revoked"),
        (STT_ON + ["/voice off", "/voice on", "/voice transcribe"], {}, "Use /voice stt on"),
    ],
)
def test_missing_preconditions_never_record_or_upload(terminal, commands, overrides, message):
    run, _, recorder, handler, _ = terminal
    output = run(commands, **overrides)
    assert message in output
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_voice_disabled_despite_cloud_authorization(terminal):
    run, _, recorder, handler, _ = terminal
    recorder.enabled = False
    assert "Use /voice on" in run([*STT_ON, "/voice transcribe"])
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_status_and_session_language_do_not_record_or_upload(terminal):
    run, _, recorder, handler, _ = terminal
    output = run(["/voice stt language invalid", "/voice stt language en", "/voice status", "/voice stt status"])
    assert "language <auto|en|hi|hinglish>" in output
    assert "STT provider: groq" in output
    assert "whisper-large-v3-turbo" in output
    assert "Language preference: en" in output
    assert "Cloud authorized for this session: No" in output
    assert "API key configured: Yes" in output
    assert "Free-only policy: On" in output
    assert "Network timeout: 20 seconds" in output
    assert TEST_KEY not in output
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_session_consent_and_language_are_not_persisted(terminal):
    run, _, recorder, handler, _ = terminal
    assert "authorized for this session: Yes" in run([*STT_ON, "/voice stt language hi", "/voice stt status"])
    output = run(["/voice stt status", "/voice transcribe"])
    assert "authorized for this session: No" in output
    assert "Language preference: auto" in output
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_local_voice_test_does_not_upload_when_cloud_is_authorized(terminal):
    run, _, recorder, handler, _ = terminal
    output = run([*STT_ON, "/voice test"])
    assert "RMS amplitude: 146.00" in output
    recorder.record.assert_called_once()
    handler.assert_not_called()
    assert "Transcript:" not in output


def test_silence_is_rejected_before_provider_transcribe(terminal, monkeypatch):
    run, _, recorder, handler, _ = terminal
    recorder.record.side_effect = None
    recorder.record.return_value = Recording(16000, bytes(3200))
    transcribe = Mock()
    monkeypatch.setattr(GroqSpeechToText, "transcribe", transcribe)
    output = run([*STT_ON, "/voice transcribe"])
    assert "Insufficient audio signal" in output
    assert "No audio was uploaded" in output
    transcribe.assert_not_called()
    handler.assert_not_called()


@pytest.mark.parametrize("error", [RecordingCancelled("Recording cancelled."), AudioError("Recording timed out.")])
def test_capture_failure_returns_to_prompt_without_upload(terminal, error):
    run, _, recorder, handler, provider = terminal
    recorder.record.side_effect = error
    assert str(error) in run([*STT_ON, "/voice transcribe", "Hello"])
    handler.assert_not_called()
    provider.generate.assert_called_once()


def test_ctrl_c_during_upload_returns_to_prompt(terminal):
    run, _, _, handler, provider = terminal
    handler.side_effect = KeyboardInterrupt
    output = run([*STT_ON, "/voice transcribe", "Hello"])
    assert "Groq may already have received the audio" in output
    assert "Text response" in output
    handler.assert_called_once()
    provider.generate.assert_called_once()


def test_transcript_terminal_controls_are_removed(terminal):
    run, _, _, handler, _ = terminal
    handler.return_value = httpx.Response(200, json={"text": "NEON\x1b[2J\x07\x9b [literal]"})
    output = run([*STT_ON, "/voice transcribe"])
    assert "Transcript: NEON[2J [literal]" in output
    assert not any(character in output for character in ("\x1b", "\x07", "\x9b"))


def test_hinglish_mode_and_per_command_duration(terminal, caplog):
    run, _, recorder, handler, provider = terminal
    original = "Neon Chrome open करो YouTube पर Java Tutorial"
    handler.return_value = httpx.Response(200, json={"text": original})
    output = run([
        *STT_ON, "/voice stt language hinglish", "/voice stt status",
        "/voice transcribe --seconds 8.5", "/voice transcribe",
    ])
    assert "Language preference: hinglish" in output
    assert "Recording for 8.5 seconds" in output
    assert "Transcript: Neon Chrome open karo YouTube par Java Tutorial" in output
    assert "Normalization: normalized" in output
    assert "Normalization latency:" in output
    assert "seconds" not in recorder.record.call_args.kwargs
    assert recorder.record.call_args_list[0].kwargs["seconds"] == 8.5
    assert handler.call_count == 2
    assert original not in output + caplog.text
    assert TEST_KEY not in output + caplog.text
    provider.generate.assert_not_called()


@pytest.mark.parametrize(
    "arguments", ["--seconds", "--seconds abc", "--seconds nan", "--seconds inf", "--seconds 0",
                  "--seconds 31", "--seconds 5 extra", "8"],
)
def test_invalid_duration_never_records_or_uploads(terminal, arguments):
    run, _, recorder, handler, _ = terminal
    output = run([*STT_ON, f"/voice transcribe {arguments}"])
    assert ("Use /voice transcribe" in output) or ("Recording duration must be between 0.1 and 30 seconds" in output)
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_longer_hinglish_recording_still_requires_consent(terminal):
    run, _, recorder, handler, _ = terminal
    output = run(["/voice on", "/voice transcribe --seconds 8"], NEON_STT_LANGUAGE="hinglish")
    assert "Use /voice stt on" in output
    recorder.record.assert_not_called()
    handler.assert_not_called()


def test_failed_normalization_displays_original_with_safe_status(terminal, monkeypatch):
    run, _, _, handler, _ = terminal
    original = "Chrome पर Java"
    handler.return_value = httpx.Response(200, json={"text": original})
    monkeypatch.setattr(normalization, "romanize_hinglish", Mock(side_effect=ValueError("private detail")))
    output = run([*STT_ON, "/voice transcribe"], NEON_STT_LANGUAGE="hinglish")
    assert f"Transcript: {original}" in output
    assert "failed (showing original transcript)" in output
    assert "private detail" not in output
    handler.assert_called_once()
