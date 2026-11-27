"""Groq Whisper transcription over a single, in-memory multipart request."""

import json
import re
from time import monotonic

import httpx
from pydantic import ValidationError

from neon.core.config import STT_LANGUAGES, STTLanguage, Settings
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionError, TranscriptionResult
from neon.voice.stt.normalization import normalize_transcription

TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MAX_RESPONSE_BYTES = 64 * 1024
HINGLISH_PROMPT = (
    "Hinglish: Hindi aur English ko Roman script mein likhein. "
    "Keep English technical terms, app names, contact names, numbers, and commands as spoken. "
    "Sirf sune gaye shabd likhein. No translation or added words."
)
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


class GroqSpeechToText:
    name = "Groq"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.model = settings.NEON_STT_MODEL
        self._settings = settings
        self._transport = transport

    @property
    def key_configured(self) -> bool:
        key = self._settings.GROQ_API_KEY
        return key is not None and bool(key.get_secret_value().strip())

    def validate_configuration(self) -> None:
        if not self._settings.NEON_STT_CLOUD_ENABLED:
            raise TranscriptionError("Cloud transcription is disabled in configuration. Set NEON_STT_CLOUD_ENABLED=true and restart.")
        if not self.key_configured:
            raise TranscriptionError("Set GROQ_API_KEY in your local configuration before using transcription.")
        if not re.fullmatch(r"[!-~]+", self._settings.GROQ_API_KEY.get_secret_value().strip()):
            raise TranscriptionError("GROQ_API_KEY contains invalid characters. Check your local configuration.")

    def transcribe(
        self, audio: TranscriptionAudio, *, language: STTLanguage, consent: CloudConsent,
    ) -> TranscriptionResult:
        self.validate_configuration()
        consent.require()
        if language not in STT_LANGUAGES:
            raise TranscriptionError("Choose auto, en, hi or hinglish for transcription.")
        audio.require_limit(self._settings.NEON_AUDIO_MAX_RECORD_SECONDS)
        fields = {"model": self.model, "temperature": "0", "response_format": "json"}
        if language in ("en", "hi"):
            fields["language"] = language
        elif language == "hinglish":
            fields["prompt"] = HINGLISH_PROMPT

        wav = audio.recording.wav_bytes()
        try:
            consent.require()
            started = monotonic()
            body = self._request(fields, wav, started)
        except KeyboardInterrupt:
            raise TranscriptionError("Transcription cancelled locally. Groq may already have received the audio.") from None
        except httpx.TimeoutException:
            raise TranscriptionError("Groq transcription timed out. Check your connection or try a shorter recording.") from None
        except httpx.ConnectError:
            raise TranscriptionError("Could not connect securely to Groq. Check internet access, DNS and TLS certificates.") from None
        except (httpx.HTTPError, OSError, ValueError):
            raise TranscriptionError("Groq transcription connection failed. Check your network and try again.") from None
        finally:
            del wav

        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise TranscriptionError("Groq returned invalid transcription JSON. Try again later.") from None
        transcript = payload.get("text") if isinstance(payload, dict) else None
        try:
            if isinstance(transcript, str):
                transcript.encode("utf-8")
            result = TranscriptionResult(
                text=transcript, provider=self.name, model=self.model, requested_language=language,
                audio_duration=audio.recording.duration, latency_seconds=monotonic() - started,
            )
        except (ValidationError, UnicodeError):
            raise TranscriptionError("Groq returned no usable transcript. Speak clearly and try again.") from None
        return normalize_transcription(result)

    def _request(self, fields: dict[str, str], wav: bytes, started: float) -> bytearray:
        timeout = self._settings.NEON_STT_TIMEOUT_SECONDS
        deadline = started + timeout
        key = self._settings.GROQ_API_KEY.get_secret_value().strip()
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            follow_redirects=False, trust_env=False, transport=self._transport,
        ) as client:
            with client.stream(
                "POST", TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
                data=fields, files={"file": ("recording.wav", wav, "audio/wav")},
            ) as response:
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
                        raise httpx.ReadTimeout("Transcription response exceeded the configured timeout.")
                    if len(chunk) > MAX_RESPONSE_BYTES - len(body):
                        raise TranscriptionError("Groq returned an oversized transcription response.")
                    body.extend(chunk)
                if monotonic() >= deadline:
                    raise httpx.ReadTimeout("Transcription response exceeded the configured timeout.")
                return body
