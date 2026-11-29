from array import array
from unittest.mock import Mock

import httpx
import pytest

from neon.core.config import load_stt_settings
from neon.utils.timing import active_trace
from neon.voice.models import Recording
from neon.voice.stt import diagnostic
from neon.voice.stt.groq import GroqSpeechToText


@pytest.mark.parametrize(("mode", "answers", "status", "exit_code"), [
    ("fixed", ["yes", "yes"], 200, 0),
    ("vad", ["yes", "yes"], 503, 1),
    ("fixed", ["no"], 200, 1),
    ("vad", ["yes", "no"], 200, 1),
])
def test_standalone_diagnostic_gates_capture_and_upload(tmp_path, monkeypatch, mode, answers, status, exit_code):
    monkeypatch.setenv("LLM_PROVIDER", "invalid unrelated setting")
    monkeypatch.setenv("NEON_TTS_PROVIDER", "invalid unrelated setting")
    monkeypatch.setenv("NEON_STT_CLOUD_ENABLED", "true")
    monkeypatch.setenv("GROQ_API_KEY", "private-key")
    settings = load_stt_settings(tmp_path / "missing.env")
    monkeypatch.setattr(diagnostic, "load_stt_settings", lambda: settings)
    console = Mock()
    console.input.side_effect = answers
    monkeypatch.setattr(diagnostic, "Console", lambda **kwargs: console)
    handler = Mock(return_value=httpx.Response(status, json={"text": "private transcript"}))
    provider = GroqSpeechToText(settings, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(diagnostic, "create_stt_provider", lambda _: provider)
    recorder = Mock()
    recorder.record.return_value = Recording(16000, array("h", [500] * 1600).tobytes())
    create_recorder = Mock(return_value=recorder)
    monkeypatch.setattr(diagnostic, "AudioRecorder", create_recorder)

    assert diagnostic.main(["--mode", mode, "--seconds", "2"]) == exit_code
    assert active_trace.get() is None
    if answers == ["yes", "yes"]:
        handler.assert_called_once()
        assert recorder.record.call_args.args == (2.0,)
        assert recorder.record.call_args.kwargs["vad"] is (mode == "vad")
        assert [call.args for call in recorder.set_enabled.call_args_list] == [(True,), (False,)]
        assert f"STT HTTP status | {status}" in str(console.print.call_args_list)
    else:
        create_recorder.assert_not_called()
        handler.assert_not_called()
    assert "private-key" not in str(console.print.call_args_list)
    assert "private transcript" not in str(console.print.call_args_list)
