"""Load local settings without leaking configuration inputs in errors."""

import os
import re
from pathlib import Path
from typing import Literal, Self, get_args

from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
STTLanguage = Literal["auto", "en", "hi", "hinglish"]
STT_LANGUAGES = get_args(STTLanguage)
ENV_FIELDS = (
    "GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL",
    "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "LLM_PROVIDER",
    "LLM_FALLBACK_ENABLED", "LLM_FALLBACK_ORDER", "LLM_ALLOW_PAID_MODELS",
    "GROQ_FREE_TIER_CONFIRMED", "LOG_LEVEL",
    "OPENROUTER_MODEL_FALLBACK_ENABLED", "OPENROUTER_MODEL_FALLBACK_ORDER", "NEON_RESPONSE_STYLE",
    "NEON_VOICE_ENABLED", "NEON_MIC_DEVICE", "NEON_AUDIO_SAMPLE_RATE",
    "NEON_AUDIO_RECORD_SECONDS", "NEON_AUDIO_MAX_RECORD_SECONDS",
    "NEON_STT_PROVIDER", "NEON_STT_MODEL", "NEON_STT_LANGUAGE",
    "NEON_STT_TIMEOUT_SECONDS", "NEON_STT_CLOUD_ENABLED",
)


class ConfigurationError(ValueError):
    """A configuration problem safe to display to the user."""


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
    LLM_PROVIDER: str = "gemini"
    LLM_FALLBACK_ENABLED: bool = False
    LLM_FALLBACK_ORDER: tuple[str, ...] = ("gemini", "groq", "openrouter")
    LLM_ALLOW_PAID_MODELS: bool = False
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    NEON_VOICE_ENABLED: bool = False
    NEON_MIC_DEVICE: Literal["default"] | int = "default"
    NEON_AUDIO_SAMPLE_RATE: int = Field(default=16000, ge=8000, le=48000)
    NEON_AUDIO_RECORD_SECONDS: float = Field(default=5, ge=0.1, le=60)
    NEON_AUDIO_MAX_RECORD_SECONDS: float = Field(default=30, ge=0.1, le=60)
    NEON_STT_PROVIDER: Literal["groq"] = "groq"
    NEON_STT_MODEL: Literal["whisper-large-v3-turbo", "whisper-large-v3"] = "whisper-large-v3-turbo"
    NEON_STT_LANGUAGE: STTLanguage = "auto"
    NEON_STT_TIMEOUT_SECONDS: float = Field(default=20, ge=1, le=60)
    NEON_STT_CLOUD_ENABLED: bool = False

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
        if self.LLM_PROVIDER == "gemini":
            if self.GEMINI_API_KEY is None or not self.GEMINI_API_KEY.get_secret_value().strip():
                raise ValueError("Set GEMINI_API_KEY for Gemini.")
            if not self.GEMINI_MODEL:
                raise ValueError("Set GEMINI_MODEL for Gemini.")
        return self


def load_settings(path: Path = ENV_FILE) -> Settings:
    try:
        with path.open(encoding="utf-8-sig") as stream:
            file_values = dotenv_values(stream=stream, interpolate=False)
    except FileNotFoundError:
        file_values = {}
    except (OSError, UnicodeError):
        raise ConfigurationError("Could not read the local .env file as UTF-8.") from None
    values = {
        field: os.environ.get(field, file_values.get(field))
        for field in ENV_FIELDS
        if field in os.environ or file_values.get(field) is not None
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
