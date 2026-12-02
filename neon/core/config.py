"""Load local settings without leaking configuration inputs in errors."""

import os
import re
from pathlib import Path
from typing import Annotated, Literal, Self, get_args

from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    Json,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def canonical_api_key(key: SecretStr | None) -> str:
    """Return the credential used for transport authentication."""
    return key.get_secret_value().strip() if key is not None else ""


def valid_api_key(key: str) -> bool:
    return re.fullmatch(r"[!-~]+", key) is not None


STTLanguage = Literal["auto", "en", "hi", "hinglish"]
STT_LANGUAGES = get_args(STTLanguage)
TTSLanguage = Literal["auto", "en", "hi", "hinglish"]
TTSProviderName = Literal["edge", "sapi"]
TTSVoice = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,255}$")]
TTSRate = Annotated[int, Field(ge=-50, le=50)]
TTSVolume = Annotated[int, Field(ge=0, le=100)]
TTSPitch = Annotated[int, Field(ge=-50, le=50)]
TTSTimeout = Annotated[int, Field(ge=1, le=60)]
MAX_TTS_TEXT_CHARS = 600
WAKE_THRESHOLD_DEFAULT = 0.40
WAKE_THRESHOLD_MIN = 0.20
WAKE_THRESHOLD_MAX = 0.95
ENV_FIELDS = (
    "GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL",
    "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "LLM_PROVIDER",
    "LLM_FALLBACK_ENABLED", "LLM_FALLBACK_ORDER", "LLM_ALLOW_PAID_MODELS",
    "LLM_QUOTA_PROFILES", "LLM_QUOTA_DB", "LLM_GEMINI_PROJECT_QUOTA", "LLM_QUOTA_HEADROOM", "LLM_SIMPLE_TIMEOUT_FLOOR_SECONDS",
    "LLM_ATTEMPT_TIMEOUT_SECONDS", "LLM_CONNECT_TIMEOUT_SECONDS", "LLM_REQUEST_DEADLINE_SECONDS",
    "LLM_MAX_RETRIES", "LLM_RETRY_BACKOFF_SECONDS", "LLM_MAX_RETRY_AFTER_SECONDS",
    "GROQ_FREE_TIER_CONFIRMED", "LOG_LEVEL",
    "OPENROUTER_MODEL_FALLBACK_ENABLED", "OPENROUTER_MODEL_FALLBACK_ORDER", "NEON_RESPONSE_STYLE",
    "NEON_INTENT_ROUTING_MODE", "NEON_INTENT_MODEL_DIR",
    "NEON_CONTEXT_MAX_TURNS", "NEON_CONTEXT_HISTORY_BYTES", "NEON_CONTEXT_RECENT_TURNS", "NEON_COMPACT_TOOL_RESULTS",
    "NEON_VOICE_ENABLED", "NEON_MIC_DEVICE", "NEON_AUDIO_SAMPLE_RATE",
    "NEON_WAKE_THRESHOLD",
    "NEON_AUDIO_RECORD_SECONDS", "NEON_AUDIO_MAX_RECORD_SECONDS",
    "NEON_VAD_ENABLED", "NEON_VAD_START_TIMEOUT_SECONDS", "NEON_VAD_TRAILING_MS",
    "NEON_VAD_PREROLL_MS", "NEON_VAD_MIN_SPEECH_MS", "NEON_VAD_MAX_SECONDS",
    "NEON_STT_PROVIDER", "NEON_STT_MODEL", "NEON_STT_LANGUAGE",
    "NEON_STT_TIMEOUT_SECONDS", "NEON_STT_CLOUD_ENABLED",
    "NEON_TTS_ENABLED", "NEON_TTS_PROVIDER", "NEON_TTS_CLOUD_ENABLED", "NEON_TTS_LANGUAGE",
    "NEON_TTS_VOICE", "NEON_TTS_RATE", "NEON_TTS_VOLUME", "NEON_TTS_PITCH",
    "NEON_TTS_VOICE_EN", "NEON_TTS_VOICE_HI", "NEON_TTS_VOICE_HINGLISH",
    "NEON_TTS_TIMEOUT_SECONDS", "NEON_TTS_OFFLINE_FALLBACK_ENABLED",
    "NEON_TTS_STREAMING_ENABLED", "NEON_TTS_PREBUFFER_MS",
    "NEON_VOICE_REPLY_ENABLED", "NEON_VOICE_FOLLOWUP_SECONDS", "NEON_VOICE_SPOKEN_MAX_CHARS", "NEON_VOICE_PIPELINE_DIAGNOSTICS",
    "NEON_VOICE_PERF_ENABLED", "NEON_VOICE_PERF_HISTORY_SIZE", "NEON_STT_HINTS_ENABLED",
    "NEON_VOICE_CONCISE_REPLIES",
    "NEON_VOICE_AI_ATTEMPT_SECONDS", "NEON_VOICE_AI_BUDGET_SECONDS", "NEON_VOICE_AI_MAX_RETRIES",
    "NEON_CONFIRM_ALL_APP_LAUNCHES", "NEON_MIN_BRIGHTNESS",
    "NEON_FILE_SEARCH_MAX_ENTRIES", "NEON_FILE_SEARCH_SECONDS", "NEON_SCREENSHOT_DIRECTORY",
)


class ConfigurationError(ValueError):
    """A configuration problem safe to display to the user."""


GEMINI_PRIORITY = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.8-flash")
ProfileKey = Literal["gemini", "groq", "openrouter", "gemini-3.5-flash-lite", "gemini-3.8-flash"]


class ProjectQuota(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rpm: int | None = Field(default=None, gt=0)
    tpm: int | None = Field(default=None, gt=0)
    rpd: int | None = Field(default=None, gt=0)


class QuotaProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    free_tier_verified: bool
    tool_calling_verified: bool
    rpm: int | None = Field(default=None, gt=0)
    tpm: int | None = Field(default=None, gt=0)
    rpd: int | None = Field(default=None, gt=0)
    rpm_threshold: int | None = Field(default=None, gt=0)
    context_tokens: int | None = Field(default=None, gt=0)
    payload_bytes: int | None = Field(default=None, gt=0)
    daily_reset: Literal["pacific", "utc", "rolling"] | None = None


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str | None = None
    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str | None = None
    GROQ_FREE_TIER_CONFIRMED: bool = False
    OPENROUTER_API_KEY: SecretStr | None = None
    OPENROUTER_MODEL: str | None = None
    OPENROUTER_MODEL_FALLBACK_ENABLED: bool = False
    OPENROUTER_MODEL_FALLBACK_ORDER: tuple[str, ...] = ()
    NEON_RESPONSE_STYLE: Literal["concise", "detailed"] = "concise"
    NEON_INTENT_ROUTING_MODE: Literal["off", "observe", "active"] = "observe"
    NEON_INTENT_MODEL_DIR: Path | None = None
    NEON_CONTEXT_MAX_TURNS: int = Field(default=12, ge=0, le=100)
    NEON_CONTEXT_HISTORY_BYTES: int = Field(default=3072, ge=0, le=1_048_576)
    NEON_CONTEXT_RECENT_TURNS: int = Field(default=3, ge=1, le=100)
    NEON_COMPACT_TOOL_RESULTS: bool = True
    NEON_CONFIRM_ALL_APP_LAUNCHES: bool = False
    NEON_MIN_BRIGHTNESS: int = Field(default=10, ge=1, le=100)
    NEON_FILE_SEARCH_MAX_ENTRIES: int = Field(default=4000, ge=50, le=20000)
    NEON_FILE_SEARCH_SECONDS: float = Field(default=1.5, ge=0.1, le=5)
    NEON_SCREENSHOT_DIRECTORY: Path | None = None
    LLM_PROVIDER: str = "gemini"
    LLM_FALLBACK_ENABLED: bool = False
    LLM_FALLBACK_ORDER: tuple[str, ...] = ("gemini", "groq", "openrouter")
    LLM_QUOTA_PROFILES: dict[ProfileKey, QuotaProfile] = Field(default_factory=dict)
    LLM_GEMINI_PROJECT_QUOTA: Json[ProjectQuota] | ProjectQuota | None = None
    LLM_QUOTA_HEADROOM: float = Field(default=.10, gt=0, lt=1)
    LLM_SIMPLE_TIMEOUT_FLOOR_SECONDS: float = Field(default=10, ge=.1, le=120)
    LLM_QUOTA_DB: Path = ENV_FILE.parent / "data" / "provider-quota.sqlite3"
    LLM_ALLOW_PAID_MODELS: bool = False
    LLM_ATTEMPT_TIMEOUT_SECONDS: float = Field(default=20, ge=0.1, le=120)
    LLM_CONNECT_TIMEOUT_SECONDS: float = Field(default=5, ge=0.1, le=30)
    LLM_REQUEST_DEADLINE_SECONDS: float = Field(default=30, ge=0.1, le=180)
    LLM_MAX_RETRIES: int | None = Field(default=None, ge=0, le=3)
    LLM_RETRY_BACKOFF_SECONDS: float = Field(default=0.5, ge=0.01, le=5)
    LLM_MAX_RETRY_AFTER_SECONDS: float = Field(default=1, ge=0, le=10)
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("LLM_QUOTA_PROFILES", mode="before")
    @classmethod
    def parse_quota_profiles(cls, value):
        if isinstance(value, str):
            return TypeAdapter(dict[ProfileKey, QuotaProfile]).validate_json(value)
        return value

    NEON_VOICE_ENABLED: bool = False
    NEON_VOICE_REPLY_ENABLED: bool = True
    NEON_VOICE_FOLLOWUP_SECONDS: float = Field(default=10, ge=0.5, le=60)
    NEON_VOICE_SPOKEN_MAX_CHARS: int = Field(default=MAX_TTS_TEXT_CHARS, ge=80, le=MAX_TTS_TEXT_CHARS)
    NEON_VOICE_PIPELINE_DIAGNOSTICS: bool = True
    NEON_VOICE_PERF_ENABLED: bool = True
    NEON_VOICE_PERF_HISTORY_SIZE: int = Field(default=50, ge=1, le=50)
    NEON_STT_HINTS_ENABLED: bool = False
    NEON_VOICE_CONCISE_REPLIES: bool = True
    NEON_VOICE_AI_ATTEMPT_SECONDS: float = Field(default=10, ge=1, le=30)
    NEON_VOICE_AI_BUDGET_SECONDS: float = Field(default=18, ge=1, le=90)
    NEON_VOICE_AI_MAX_RETRIES: int = Field(default=1, ge=0, le=1)
    NEON_MIC_DEVICE: Literal["default"] | int = "default"
    NEON_AUDIO_SAMPLE_RATE: int = Field(default=16000, ge=8000, le=48000)
    NEON_WAKE_THRESHOLD: float = Field(default=WAKE_THRESHOLD_DEFAULT, ge=WAKE_THRESHOLD_MIN, le=WAKE_THRESHOLD_MAX)
    NEON_AUDIO_RECORD_SECONDS: float = Field(default=5, ge=0.1, le=60)
    NEON_AUDIO_MAX_RECORD_SECONDS: float = Field(default=30, ge=0.1, le=60)
    NEON_VAD_ENABLED: bool = True
    NEON_VAD_START_TIMEOUT_SECONDS: float = Field(default=5, ge=0.5, le=15)
    NEON_VAD_TRAILING_MS: int = Field(default=700, ge=200, le=2500)
    NEON_VAD_PREROLL_MS: int = Field(default=300, ge=0, le=1000)
    NEON_VAD_MIN_SPEECH_MS: int = Field(default=250, ge=60, le=2000)
    NEON_VAD_MAX_SECONDS: float = Field(default=30, ge=1, le=60)
    NEON_STT_PROVIDER: Literal["groq"] = "groq"
    NEON_STT_MODEL: Literal["whisper-large-v3-turbo", "whisper-large-v3"] = "whisper-large-v3-turbo"
    NEON_STT_LANGUAGE: STTLanguage = "auto"
    NEON_STT_TIMEOUT_SECONDS: float = Field(default=20, ge=1, le=60)
    NEON_STT_CLOUD_ENABLED: bool = False
    NEON_TTS_ENABLED: bool = False
    NEON_TTS_PROVIDER: TTSProviderName = "edge"
    NEON_TTS_CLOUD_ENABLED: bool = False
    NEON_TTS_LANGUAGE: TTSLanguage = "auto"
    NEON_TTS_VOICE: TTSVoice = "auto"
    NEON_TTS_VOICE_EN: TTSVoice = "en-GB-SoniaNeural"
    NEON_TTS_VOICE_HI: TTSVoice = "hi-IN-SwaraNeural"
    NEON_TTS_VOICE_HINGLISH: TTSVoice = "hi-IN-SwaraNeural"
    NEON_TTS_RATE: TTSRate = 0
    NEON_TTS_VOLUME: TTSVolume = 100
    NEON_TTS_PITCH: TTSPitch = 0
    NEON_TTS_TIMEOUT_SECONDS: TTSTimeout = 20
    NEON_TTS_OFFLINE_FALLBACK_ENABLED: bool = False
    NEON_TTS_STREAMING_ENABLED: bool = True
    NEON_TTS_PREBUFFER_MS: int = Field(default=120, ge=50, le=1000)

    @field_validator("NEON_MIC_DEVICE", mode="before")
    @classmethod
    def parse_mic_device(cls, value: object) -> str | int:
        if type(value) is int and value >= 0:
            return value
        if isinstance(value, str):
            value = value.strip().lower()
            if value == "default":
                return value
            if re.fullmatch(r"[0-9]{1,10}", value):
                return int(value)
        raise ValueError("Use default or a non-negative microphone index from /voice devices.")

    @model_validator(mode="after")
    def validate_recording_limit(self) -> Self:
        if self.NEON_AUDIO_RECORD_SECONDS > self.NEON_AUDIO_MAX_RECORD_SECONDS:
            raise ValueError("NEON_AUDIO_RECORD_SECONDS must not exceed NEON_AUDIO_MAX_RECORD_SECONDS.")
        return self

    @field_validator("LLM_PROVIDER", "LOG_LEVEL", mode="before")
    @classmethod
    def normalize_enum(cls, value: object, info: ValidationInfo) -> object:
        if not isinstance(value, str):
            return value
        return value.strip().upper() if info.field_name == "LOG_LEVEL" else value.strip().lower()

    @field_validator("LLM_PROVIDER")
    @classmethod
    def validate_provider(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", value):
            raise ValueError("Use a provider identifier.")
        return value

    @field_validator("LLM_FALLBACK_ORDER", mode="before")
    @classmethod
    def parse_fallback_order(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(name.strip().lower() for name in value.split(",") if name.strip())
        return value

    @field_validator("LLM_FALLBACK_ORDER")
    @classmethod
    def validate_fallback_order(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)) or any(
            not re.fullmatch(r"[a-z][a-z0-9_-]*", name) for name in value
        ):
            raise ValueError("Use unique provider identifiers separated by commas.")
        return value

    @field_validator("GROQ_MODEL", "OPENROUTER_MODEL")
    @classmethod
    def validate_optional_model(cls, value: str | None) -> str | None:
        if not value:
            return None
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?(?::free)?", value):
            raise ValueError("Use an explicit provider model ID.")
        return value

    @field_validator("OPENROUTER_MODEL_FALLBACK_ORDER", mode="before")
    @classmethod
    def parse_model_order(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(model.strip() for model in value.split(",") if model.strip())
        return value

    @field_validator("OPENROUTER_MODEL_FALLBACK_ORDER")
    @classmethod
    def validate_model_order(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > 2 or len(set(value)) != len(value) or any(
            not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:free", model)
            or model.startswith("openrouter/") for model in value
        ):
            raise ValueError("Use up to two distinct, explicit OpenRouter :free model IDs.")
        return value

    @field_validator("LLM_ALLOW_PAID_MODELS")
    @classmethod
    def prohibit_paid_routing(cls, value: bool) -> bool:
        if value:
            raise ValueError("Paid-model routing is disabled in this release.")
        return value

    @field_validator("GEMINI_MODEL")
    @classmethod
    def validate_model(cls, value: str | None) -> str | None:
        if value and not re.fullmatch(r"(?:models/)?gemini-[a-zA-Z0-9][a-zA-Z0-9_.-]*", value):
            raise ValueError("Use a Gemini model ID, optionally prefixed with models/.")
        return value

    @model_validator(mode="after")
    def require_gemini_settings(self) -> Self:
        scopes = {profile.scope for key, profile in self.LLM_QUOTA_PROFILES.items()
                  if key == "gemini" or key in GEMINI_PRIORITY}
        if len(scopes) > 1:
            raise ValueError("Gemini quota profiles must identify the same project scope.")
        if self.LLM_PROVIDER == "gemini" and not self.LLM_QUOTA_PROFILES:
            if not canonical_api_key(self.GEMINI_API_KEY):
                raise ValueError("Set GEMINI_API_KEY for Gemini.")
            if not self.GEMINI_MODEL:
                raise ValueError("Set GEMINI_MODEL for Gemini.")
        return self

    def credential_needles(self) -> tuple[str, ...]:
        """Keep raw and canonical forms for local filtering, never for display."""
        needles = {}
        for key in (self.GEMINI_API_KEY, self.GROQ_API_KEY, self.OPENROUTER_API_KEY):
            canonical = canonical_api_key(key)
            if key is not None and canonical:
                needles[key.get_secret_value()] = None
                needles[canonical] = None
        return tuple(needles)


def load_settings(path: Path | None = None) -> Settings:
    return _load_settings(ENV_FILE if path is None else path, ENV_FIELDS)


def load_stt_settings(path: Path | None = None) -> Settings:
    fields = tuple(
        field for field in ENV_FIELDS
        if field.startswith(("NEON_STT_", "NEON_AUDIO_", "NEON_VAD_"))
        or field in ("GROQ_API_KEY", "NEON_MIC_DEVICE", "NEON_VOICE_ENABLED")
    )
    return _load_settings(ENV_FILE if path is None else path, fields, LLM_PROVIDER="groq")


def _load_settings(path: Path, fields: tuple[str, ...], **defaults: str) -> Settings:
    try:
        with path.open(encoding="utf-8-sig") as stream:
            file_values = dotenv_values(stream=stream, interpolate=False)
    except FileNotFoundError:
        file_values = {}
    except (OSError, UnicodeError):
        raise ConfigurationError("Could not read the local .env file as UTF-8.") from None
    values = {
        **defaults,
        **{
            field: os.environ.get(field, file_values.get(field))
            for field in fields
            if field in os.environ or file_values.get(field) is not None
        },
    }
    try:
        return Settings.model_validate(values)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
    messages = [
        f"{error['loc'][0]} — {error['msg']}" if error["loc"] else error["msg"]
        for error in errors
    ]
    raise ConfigurationError(" ".join(messages))
