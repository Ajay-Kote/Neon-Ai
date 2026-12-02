"""Groq Whisper transcription over a single, in-memory multipart request."""

from contextlib import contextmanager
import json
from time import monotonic

import httpx
from pydantic import ValidationError

from neon.core.config import STT_LANGUAGES, STTLanguage, Settings, canonical_api_key, valid_api_key
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionCancelled, TranscriptionError, TranscriptionResult
from neon.voice.stt.normalization import is_transcription_prompt_echo, normalize_assistant_address, normalize_transcription
from neon.utils.timing import active_trace, measure, note

TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MAX_RESPONSE_BYTES = 64 * 1024
CONNECT_TIMEOUT_CAP = 5.0
HTTP_PHASES = {
    "connection.connect_tcp": "STT DNS and TCP connect",
    "connection.start_tls": "STT TLS handshake",
    "http11.send_request_headers": "STT request headers",
    "http11.send_request_body": "STT multipart upload",
    "http11.receive_response_headers": "STT wait for response headers",
    "http11.receive_response": "STT wait for response headers",
    "http11.receive_response_body": "STT response body",
    "http11.response_closed": "STT response close",
}
HINGLISH_PROMPT = (
    "Hinglish transcript in Roman script. English technical terms, app names, contact names, numbers, and commands."
)
VOCABULARY = "NEON, RAM, CPU, GPU, SSD, Wi-Fi, Bluetooth, Java, Python, GitHub, VS Code, Windows, PowerShell."
APPLICATION_SPELLINGS = "Brave, Microsoft Edge, Chrome, Firefox, Notepad, Calculator, WhatsApp."


def transcription_fields(model: str, language: STTLanguage, hints_enabled: bool) -> dict[str, str]:
    fields = {"model": model, "temperature": "0", "response_format": "json"}
    if language in ("en", "hi"):
        fields["language"] = language
    prompt = HINGLISH_PROMPT if language == "hinglish" else ""
    if hints_enabled:
        heading = "संभावित तकनीकी शब्दों की वर्तनी:" if language == "hi" else "Possible technical spellings, only if spoken:"
        prompt = f"{prompt} {heading} {VOCABULARY} {APPLICATION_SPELLINGS}".strip()
    if prompt:
        fields["prompt"] = prompt
    return fields
HTTP_ERRORS = {
    400: "Groq rejected the transcription request. Check the audio format and model availability.",
    401: "Groq rejected the API key. Check GROQ_API_KEY for the intended organization.",
    402: "Groq requires billing for this request. Check your organization's Free-plan status.",
    403: "Groq denied transcription access. Check the key's project and model permissions.",
    404: "The configured transcription model is unavailable. Check project model access in Groq Console.",
    408: "Groq timed out processing the request. Try a shorter recording.",
    413: "Groq rejected the audio size. Reduce NEON_AUDIO_RECORD_SECONDS.",
    422: "Groq could not process the audio. Try another recording.",
    429: "Groq's transcription quota or rate limit was reached. Check organization limits and try later.",
}


def timeout_summary(seconds: float) -> str:
    return (
        f"DNS/TCP and TLS connect timeout setting: {min(CONNECT_TIMEOUT_CAP, seconds):g} s each\n"
        f"Read/write inactivity and pool timeouts: {seconds:g} s\n"
        f"Elapsed response budget: {seconds:g} s (checked on body reads, no hard interrupt)\n"
        "HTTP retries: 0 | Redirects: off | Environment proxies: off"
    )


class HTTPTrace:
    def __init__(self) -> None:
        self._starts: dict[str, float] = {}

    def __call__(self, event: str, _info: dict) -> None:
        # Trace payloads can contain requests, headers and exceptions. Ignore them entirely.
        phase, _, state = event.rpartition(".")
        label = HTTP_PHASES.get(phase)
        if label is None:
            return
        if state == "started":
            self._starts[phase] = monotonic()
        elif state in ("complete", "failed") and phase in self._starts:
            started = self._starts.pop(phase)
            note(label, seconds=monotonic() - started, failed=state == "failed", at=started)


class GroqSpeechToText:
    name = "Groq"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.model = settings.NEON_STT_MODEL
        self._settings = settings
        self._transport = transport
        self._reuse_connection = False
        self._session_client: httpx.Client | None = None

    def enable_connection_reuse(self) -> None:
        """Keep one idle connection for serial, explicitly authorized session turns."""
        self._reuse_connection = True

    def close(self) -> None:
        client, self._session_client = self._session_client, None
        if client is not None:
            client.close()

    def _new_client(self) -> httpx.Client:
        timeout = self._settings.NEON_STT_TIMEOUT_SECONDS
        transport = self._transport if self._transport is not None else httpx.HTTPTransport(
            retries=0, trust_env=False,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1, keepalive_expiry=30),
        )
        return httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT_CAP, timeout)),
            follow_redirects=False, trust_env=False, transport=transport,
        )

    @contextmanager
    def _http_session(self):
        if not self._reuse_connection:
            with self._new_client() as client:
                yield client
            return
        if self._session_client is None:
            self._session_client = self._new_client()
        try:
            yield self._session_client
        except (KeyboardInterrupt, httpx.TransportError):
            self.close()
            raise

    @property
    def key_configured(self) -> bool:
        return bool(canonical_api_key(self._settings.GROQ_API_KEY))

    def validate_configuration(self) -> None:
        if not self._settings.NEON_STT_CLOUD_ENABLED:
            raise TranscriptionError("Cloud transcription is disabled in configuration. Set NEON_STT_CLOUD_ENABLED=true and restart.")
        if not self.key_configured:
            raise TranscriptionError("Set GROQ_API_KEY in your local configuration before using transcription.")
        if not valid_api_key(canonical_api_key(self._settings.GROQ_API_KEY)):
            raise TranscriptionError("GROQ_API_KEY contains invalid characters. Check your local configuration.")

    def transcribe(
        self, audio: TranscriptionAudio, *, language: STTLanguage, consent: CloudConsent,
    ) -> TranscriptionResult:
        self.validate_configuration()
        consent.require()
        if language not in STT_LANGUAGES:
            raise TranscriptionError("Choose auto, en, hi or hinglish for transcription.")
        audio.require_limit(self._settings.NEON_AUDIO_MAX_RECORD_SECONDS)
        with measure("STT request fields"):
            fields = transcription_fields(self.model, language, self._settings.NEON_STT_HINTS_ENABLED)

        wav = audio.wav
        recording = audio.recording
        mode = "VAD" if recording.speech_detection is not None else "fixed"
        note("STT WAV", f"{mode} | {recording.sample_rate} Hz | mono PCM16 | "
             f"{recording.sample_count} frames | {recording.duration:.3f} s | {len(wav)} bytes")
        try:
            consent.require()
            started = monotonic()
            with measure("STT HTTP"):
                body = self._request(fields, wav, started)
        except KeyboardInterrupt:
            note("STT HTTP failure", "Interrupted", failed=True)
            raise TranscriptionCancelled("Transcription cancelled locally. Groq may already have received the audio.") from None
        except httpx.TimeoutException as exc:
            note("STT HTTP failure", type(exc).__name__, failed=True)
            raise TranscriptionError("Groq transcription timed out. Check your connection or try a shorter recording.") from None
        except httpx.ConnectError:
            note("STT HTTP failure", "ConnectError", failed=True)
            raise TranscriptionError("Could not connect securely to Groq. Check internet access, DNS and TLS certificates.") from None
        except (httpx.HTTPError, OSError, ValueError) as exc:
            note("STT HTTP failure", type(exc).__name__, failed=True)
            raise TranscriptionError("Groq transcription connection failed. Check your network and try again.") from None
        finally:
            del wav

        try:
            with measure("STT JSON parsing"):
                payload = json.loads(body)
        except (ValueError, RecursionError):
            raise TranscriptionError("Groq returned invalid transcription JSON. Try again later.") from None
        transcript = payload.get("text") if isinstance(payload, dict) else None
        needles = self._settings.credential_needles()
        try:
            if isinstance(transcript, str):
                transcript.encode("utf-8")
                if any(secret in transcript for secret in needles):
                    raise TranscriptionError("Transcription contained a configured credential. Please repeat your question.")
                if is_transcription_prompt_echo(transcript):
                    note("STT transcript rejected", "Recognized transcription hint echo", failed=True)
                    raise TranscriptionError("Transcription repeated a recognition hint. Please repeat your question.")
            result = TranscriptionResult(
                text=transcript, provider=self.name, model=self.model, requested_language=language,
                audio_duration=audio.recording.duration, latency_seconds=monotonic() - started,
            )
        except (ValidationError, UnicodeError):
            raise TranscriptionError("Groq returned no usable transcript. Speak clearly and try again.") from None
        result = normalize_assistant_address(normalize_transcription(result))
        if any(secret in result.display_text for secret in needles):
            raise TranscriptionError("Transcription contained a configured credential. Please repeat your question.")
        return result

    def _request(self, fields: dict[str, str], wav: bytes, started: float) -> bytearray:
        timeout = self._settings.NEON_STT_TIMEOUT_SECONDS
        deadline = started + timeout
        key = canonical_api_key(self._settings.GROQ_API_KEY)
        extensions = {"trace": HTTPTrace()} if active_trace.get() is not None else None
        if extensions is not None:
            note("STT HTTP configuration", timeout_summary(timeout).replace("\n", " | "))
        with self._http_session() as client:
            with client.stream(
                "POST", TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
                data=fields, files={"file": ("recording.wav", wav, "audio/wav")},
                extensions=extensions,
            ) as response:
                note("STT HTTP status", str(response.status_code), failed=not response.is_success)
                if not response.is_success:
                    guidance = HTTP_ERRORS.get(response.status_code)
                    if guidance is None:
                        guidance = (
                            "Groq transcription is temporarily unavailable. Try again later."
                            if response.status_code >= 500 else "Groq returned an unexpected transcription status."
                        )
                    raise TranscriptionError(guidance)
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise TranscriptionError("Groq returned an unexpected transcription response encoding.")
                body = bytearray()
                for chunk in response.iter_bytes():
                    if monotonic() >= deadline:
                        note("STT elapsed response budget exceeded", failed=True)
                        raise httpx.ReadTimeout("Transcription response exceeded the configured timeout.")
                    if len(chunk) > MAX_RESPONSE_BYTES - len(body):
                        raise TranscriptionError("Groq returned an oversized transcription response.")
                    body.extend(chunk)
                if monotonic() >= deadline:
                    note("STT elapsed response budget exceeded", failed=True)
                    raise httpx.ReadTimeout("Transcription response exceeded the configured timeout.")
                return body
