import io
import wave
from array import array
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock

import httpx
import pytest

from neon.core.config import Settings
from neon.utils.timing import Trace, active_trace
from neon.voice.models import Recording
from neon.voice.stt import groq
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionError

TEST_KEY = "test-credential"


@pytest.fixture
def consent():
    consent = CloudConsent()
    consent.grant(free_plan_confirmed=True, upload_approved=True)
    return consent


@pytest.fixture
def audio():
    recording = Recording(16000, array("h", [146, -146] * 800).tobytes())
    return TranscriptionAudio(recording=recording, max_seconds=30)


def make_provider(handler, **overrides):
    settings = Settings.model_validate({
        "LLM_PROVIDER": "test", "NEON_STT_CLOUD_ENABLED": True, "GROQ_API_KEY": TEST_KEY, **overrides,
    })
    return groq.GroqSpeechToText(settings, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("language", "transcript", "model"),
    [
        ("auto", "NEON मेरे laptop mein कितनी RAM available hai?", "whisper-large-v3-turbo"),
        ("en", "How much RAM is currently being used?", "whisper-large-v3-turbo"),
        ("hi", "मेरे लैपटॉप की बैटरी कितनी है?", "whisper-large-v3"),
        ("hinglish", "Neon Chrome open करो YouTube पर Java Tutorial", "whisper-large-v3-turbo"),
    ],
)
def test_real_multipart_encoding_with_mock_transport(consent, audio, monkeypatch, language, transcript, model):
    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == "https://api.groq.com/openai/v1/audio/transcriptions"
        assert request.headers["Authorization"] == f"Bearer {TEST_KEY}"
        assert request.extensions["timeout"] == {"connect": 5.0, "read": 20, "write": 20, "pool": 20}
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode() + request.read(),
        )
        parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        file = parts.pop("file")
        assert file.get_filename() == "recording.wav"
        assert file.get_content_type() == "audio/wav"
        with wave.open(io.BytesIO(file.get_payload(decode=True)), "rb") as stream:
            assert stream.getparams()[:4] == (1, 2, 16000, 1600)
            assert stream.readframes(1600) == audio.recording.pcm
        fields = {"model": model, "response_format": "json", "temperature": "0"}
        if language in ("en", "hi"):
            fields["language"] = language
        elif language == "hinglish":
            fields["prompt"] = groq.HINGLISH_PROMPT
        assert {key: part.get_payload(decode=True).decode() for key, part in parts.items()} == fields
        return httpx.Response(200, json={"text": f"  {transcript}\n", "confidence": 1})

    monkeypatch.setattr(groq, "monotonic", Mock(side_effect=[10, 10.25, 10.5, 10.75]))
    handler = Mock(side_effect=respond)
    result = make_provider(handler, NEON_STT_MODEL=model).transcribe(audio, language=language, consent=consent)
    handler.assert_called_once()
    assert (result.text, result.provider, result.model, result.requested_language) == (transcript, "Groq", model, language)
    assert result.audio_duration == 0.1
    assert result.latency_seconds == 0.75
    assert result.detected_language is None
    assert transcript not in repr(result)
    assert result.original_text == transcript
    if language == "hinglish":
        assert result.display_text == "Neon Chrome open karo YouTube par Java Tutorial"
        assert result.normalization_status == "normalized"
        assert result.normalization_latency_seconds >= 0
    else:
        assert result.display_text == transcript
        assert result.normalization_status == "not_requested"
        assert result.normalization_latency_seconds is None


@pytest.mark.parametrize(
    ("status", "message"),
    [(302, "unexpected"), (400, "rejected the transcription request"), (401, "rejected the API key"),
     (402, "requires billing"), (403, "denied transcription access"), (404, "model is unavailable"),
     (408, "timed out"), (413, "audio size"), (422, "could not process"), (429, "quota"), (503, "unavailable")],
)
def test_http_errors_do_not_follow_redirects_retry_or_leak_response(consent, audio, status, message, caplog):
    handler = Mock(return_value=httpx.Response(
        status, json={"error": "PRIVATE RESPONSE BODY"}, headers={"Location": "https://example.invalid/"},
    ))
    with pytest.raises(TranscriptionError, match=message) as exc:
        make_provider(handler).transcribe(audio, language="auto", consent=consent)
    handler.assert_called_once()
    assert "PRIVATE RESPONSE BODY" not in str(exc.value) + caplog.text
    assert TEST_KEY not in str(exc.value) + caplog.text


@pytest.mark.parametrize(
    ("content", "message"),
    [(b"{broken", "invalid transcription JSON"), (b"[]", "no usable transcript"), (b"{}", "no usable transcript"),
     (b'{"text":42}', "no usable transcript"), (b'{"text":" "}', "no usable transcript"),
     (br'{"text":"\ud800"}', "no usable transcript"), (b"x" * 65537, "oversized")],
)
def test_invalid_response(consent, audio, content, message):
    handler = Mock(return_value=httpx.Response(200, content=content))
    with pytest.raises(TranscriptionError, match=message):
        make_provider(handler).transcribe(audio, language="auto", consent=consent)
    handler.assert_called_once()


@pytest.mark.parametrize(
    ("error", "message"),
    [(httpx.ReadTimeout("secret"), "timed out"), (httpx.ConnectError("secret TLS or DNS"), "DNS and TLS"),
     (httpx.ReadError("secret"), "connection failed"), (KeyboardInterrupt(), "cancelled locally")],
)
def test_network_errors_and_interrupt_close_client(consent, audio, monkeypatch, error, message):
    handler = Mock(side_effect=error)
    provider = make_provider(handler)
    close = Mock()
    monkeypatch.setattr(provider._transport, "close", close)
    with pytest.raises(TranscriptionError, match=message) as exc:
        provider.transcribe(audio, language="auto", consent=consent)
    assert "secret" not in str(exc.value)
    handler.assert_called_once()
    close.assert_called_once()


def test_slow_response_closes_stream_and_client(consent, audio, monkeypatch):
    class Stream(httpx.SyncByteStream):
        close = Mock()

        def __iter__(self):
            yield b'{"text":"private"}'

    stream = Stream()
    provider = make_provider(lambda request: httpx.Response(200, stream=stream))
    close = Mock()
    monkeypatch.setattr(provider._transport, "close", close)
    monkeypatch.setattr(groq, "monotonic", Mock(side_effect=[10, 31]))
    with pytest.raises(TranscriptionError, match="timed out"):
        provider.transcribe(audio, language="auto", consent=consent)
    stream.close.assert_called_once()
    close.assert_called_once()


def test_phase_trace_and_timeout_report_only_safe_metadata(consent, audio):
    trace = Trace()

    def respond(request):
        assert request.extensions["timeout"] == {"connect": 2, "read": 2, "write": 2, "pool": 2}
        callback = request.extensions["trace"]
        for phase, outcome in [("connection.connect_tcp", "complete"), ("connection.start_tls", "failed"),
                               ("unknown.private-phase", "failed")]:
            callback(f"{phase}.started", {"request": request})
            callback(f"{phase}.{outcome}", {"exception": "private transport detail"})
        raise httpx.ConnectTimeout("private transport detail")

    handler = Mock(side_effect=respond)
    token = active_trace.set(trace)
    try:
        with pytest.raises(TranscriptionError, match="timed out"):
            make_provider(handler, NEON_STT_TIMEOUT_SECONDS=2).transcribe(audio, language="auto", consent=consent)
    finally:
        active_trace.reset(token)
    handler.assert_called_once()
    events = {event.stage: event for event in trace.events}
    assert not events["STT DNS and TCP connect"].failed
    assert events["STT TLS handshake"].failed
    assert events["STT TLS handshake"].seconds >= 0
    assert events["STT HTTP failure"].detail == "ConnectTimeout"
    assert "fixed | 16000 Hz | mono PCM16 | 1600 frames" in events["STT WAV"].detail
    for private in ("private transport detail", "private-phase", TEST_KEY, "Bearer"):
        assert private not in repr(trace)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"GROQ_API_KEY": None}, "Set GROQ_API_KEY"),
        ({"GROQ_API_KEY": "bad\nkey"}, "invalid characters"),
        ({"NEON_STT_CLOUD_ENABLED": False}, "disabled in configuration"),
        ({"NEON_AUDIO_MAX_RECORD_SECONDS": 0.1}, "configured audio limit"),
    ],
)
def test_provider_configuration_failures_never_send_audio(consent, audio, overrides, message):
    handler = Mock()
    if "NEON_AUDIO_MAX_RECORD_SECONDS" in overrides:
        overrides = {**overrides, "NEON_AUDIO_RECORD_SECONDS": 0.1}
        audio = TranscriptionAudio(
            recording=Recording(16000, audio.recording.pcm * 2), max_seconds=30,
        )
    with pytest.raises(TranscriptionError, match=message):
        make_provider(handler, **overrides).transcribe(audio, language="auto", consent=consent)
    handler.assert_not_called()


@pytest.mark.parametrize(("free", "upload"), [(False, True), (True, False), (False, False)])
def test_provider_checks_both_permissions_before_initializing_http(audio, monkeypatch, free, upload):
    consent = CloudConsent()
    consent.grant(free_plan_confirmed=free, upload_approved=upload)
    create_client = Mock()
    monkeypatch.setattr(httpx, "Client", create_client)
    with pytest.raises(TranscriptionError, match="disabled"):
        make_provider(Mock()).transcribe(audio, language="auto", consent=consent)
    create_client.assert_not_called()
