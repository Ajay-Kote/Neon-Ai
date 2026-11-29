"""Models and interfaces shared by language model providers."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class LLMModel(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)


class Message(LLMModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, repr=False)
    sensor_snapshot: bool = Field(default=False, exclude=True)


class ToolDefinition(LLMModel):
    name: str
    description: str
    parameters: dict[str, Any]


class ToolCall(LLMModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict, repr=False)
    id: str | None = None


class ToolResult(LLMModel):
    name: str
    id: str | None = None
    ok: bool
    value: JsonValue = Field(default=None, repr=False)
    error: str | None = None


class TokenUsage(LLMModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class LLMResponse(LLMModel):
    text: str = Field(default="", repr=False)
    tool_calls: tuple[ToolCall, ...] = ()
    structured_data: JsonValue = Field(default=None, repr=False)
    usage: TokenUsage | None = None
    provider_name: str | None = None
    model_name: str | None = None
    retry_attempts: int = 0
    request_id: str | None = Field(default=None, exclude=True)
    presentation: str | None = Field(default=None, repr=False, exclude=True)
    spoken_presentation: str | None = Field(default=None, repr=False, exclude=True)
    voice_outcome: Literal["Recovered", "Partially completed"] | None = Field(default=None, exclude=True)
    provider_state: Any = Field(default=None, repr=False, exclude=True)

    @property
    def user_text(self) -> str:
        """Text for user-facing output surfaces."""
        return self.presentation or self.text


class ToolExchange(LLMModel):
    response: LLMResponse = Field(repr=False)
    results: tuple[ToolResult, ...] = Field(repr=False)


class LLMRequest(LLMModel):
    messages: tuple[Message, ...] = Field(min_length=1, repr=False)
    system_instruction: str | None = Field(default=None, repr=False)
    tools: tuple[ToolDefinition, ...] = ()
    response_schema: dict[str, Any] | None = None
    tool_exchanges: tuple[ToolExchange, ...] = Field(default=(), repr=False)
    allow_tool_calls: bool = True
    turn_id: str | None = Field(default=None, exclude=True)


ErrorCategory = Literal[
    "authentication", "rate_limit", "quota", "transient", "network",
    "model_unavailable", "configuration", "safety", "invalid_response", "request", "unavailable",
    "personal_rate_limit", "upstream_rate_limit", "daily_quota", "overload", "billing", "timeout", "invalid_request",
]

COOLDOWN_ERRORS = frozenset({
    "rate_limit", "quota", "transient", "network", "personal_rate_limit",
    "upstream_rate_limit", "daily_quota", "overload", "timeout",
})
FALLBACK_ERRORS = COOLDOWN_ERRORS | {"model_unavailable"}


class ProviderError(RuntimeError):
    """A provider failure with a user-safe message."""

    def __init__(
        self, message: str, category: ErrorCategory = "request", *, retry_attempts: int = 0,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.retry_attempts = retry_attempts
        self.retry_after = retry_after


class StreamInterrupted(ProviderError):
    """An already exposed response cannot be safely retried or replayed."""


class LLMProvider(ABC):
    model: str

    def validate_model(self) -> int | None:
        """Check model availability and return the retry count, when available."""

    def close(self) -> None:
        """Release provider resources, if any."""

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Generate a response or raise ProviderError."""

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        """Emit validated text deltas when supported and return the complete response."""
        return self.generate(request)
