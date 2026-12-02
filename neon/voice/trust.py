"""Local opt-in voice permissions scoped to the settings the user approved."""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from neon.core.config import Settings, TTSProviderName, TTSVoice, canonical_api_key

TRUST_FILE = Path(__file__).resolve().parents[2] / "data" / "voice-trust.json"
Fingerprint = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class TrustError(RuntimeError):
    """Display-safe trust storage error."""


class VoiceTrust(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: Literal[1] = 1
    salt: Fingerprint
    microphone: Fingerprint | None = None
    groq_free_plan: Fingerprint | None = None
    groq_upload: Fingerprint | None = None
    edge: Fingerprint | None = None
    spoken_replies: bool
    continuous: bool = False
    barge: bool = False
    tts_voice: TTSVoice | None = None
    tts_voice_provider: TTSProviderName | None = None
    wake_autostart: Fingerprint | None = None

    @property
    def groq_allowed(self) -> bool:
        return bool(self.groq_free_plan and self.groq_upload)


def permission_scopes(settings: Settings, salt: str) -> dict[str, str]:
    def fingerprint(*values: object) -> str:
        return hashlib.sha256(json.dumps([salt, *values], separators=(",", ":")).encode()).hexdigest()

    microphone = fingerprint("microphone", settings.NEON_VOICE_ENABLED, settings.NEON_MIC_DEVICE,
                             settings.NEON_AUDIO_SAMPLE_RATE)
    def credential(key) -> str | None:
        return canonical_api_key(key) if key is not None else None

    stt = fingerprint("groq", settings.NEON_STT_PROVIDER, settings.NEON_STT_CLOUD_ENABLED,
                      credential(settings.GROQ_API_KEY),
                      settings.NEON_STT_MODEL, float(settings.NEON_AUDIO_MAX_RECORD_SECONDS))
    # Wake turns also hand the transcript to the configured conversation route.
    fallback = settings.LLM_FALLBACK_ORDER if settings.LLM_FALLBACK_ENABLED else ()
    providers = {
        "gemini": (settings.GEMINI_MODEL, credential(settings.GEMINI_API_KEY)),
        "groq": (settings.GROQ_MODEL, settings.GROQ_FREE_TIER_CONFIRMED),
        "openrouter": (settings.OPENROUTER_MODEL, credential(settings.OPENROUTER_API_KEY),
                       settings.OPENROUTER_MODEL_FALLBACK_ENABLED, settings.OPENROUTER_MODEL_FALLBACK_ORDER),
    }
    route = fingerprint(tuple((name, providers.get(name)) for name in (settings.LLM_PROVIDER, *fallback)))
    return {
        "microphone": microphone,
        "groq_free_plan": stt,
        "groq_upload": stt,
        "edge": fingerprint("edge", settings.NEON_TTS_PROVIDER, settings.NEON_TTS_ENABLED,
                            settings.NEON_TTS_CLOUD_ENABLED),
        "wake_autostart": fingerprint("hey neon", microphone, stt, route, float(settings.NEON_VAD_MAX_SECONDS),
                                      float(settings.NEON_VAD_START_TIMEOUT_SECONDS), settings.NEON_VAD_TRAILING_MS,
                                      settings.NEON_VAD_PREROLL_MS, settings.NEON_VAD_MIN_SPEECH_MS),
    }


def read_trust(path: Path) -> VoiceTrust | None:
    try:
        with path.open("rb") as stream:
            data = stream.read(4097)
        if len(data) > 4096:
            raise ValueError
        return VoiceTrust.model_validate_json(data)
    except FileNotFoundError:
        return None
    except (OSError, ValidationError, ValueError):
        raise TrustError("Saved voice permissions could not be read. Use /voice trust reset or configure them again.") from None


def write_trust(path: Path, saved: VoiceTrust | None) -> None:
    temporary = None
    try:
        if saved is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".voice-trust-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(saved.model_dump_json(indent=2).encode())
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
            temporary = None
    except OSError:
        raise TrustError("Could not update saved voice permissions. Check access to data/voice-trust.json.") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
