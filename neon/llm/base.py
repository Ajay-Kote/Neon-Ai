"""Models and interfaces shared by language model providers."""

from contextvars import ContextVar
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from neon.llm.tool_payloads import compact_desktop_capabilities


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
    intent_evidence: str | None = Field(default=None, exclude=True, repr=False)


class ToolResult(LLMModel):
    name: str
    id: str | None = None
    ok: bool
    value: JsonValue = Field(default=None, repr=False)
    error: str | None = None
    status: Literal[
        "success", "failed", "unsupported", "permission_denied", "confirmation_required",
        "cancelled", "invalid_parameters", "duplicate", "unverified",
    ] | None = None
    duration_ms: float | None = None

    def provider_payload(self, *, compact: bool = False) -> dict[str, JsonValue]:
        if self.ok:
            value = compact_desktop_capabilities(self.value) if compact and self.name == "get_desktop_capabilities" else self.value
            return {"output": value}
        if self.status in ("unsupported", "unverified") or self.value is not None:
            return {"status": self.status, "error": self.error, "details": self.value}
        if compact and self.status is not None:
            return {"status": self.status, "error": self.error}
        return {"error": self.error}


class TokenUsage(LLMModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_input_tokens: int | None = None
    thinking_tokens: int | None = None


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
    voice_outcome: Literal[
        "Verified", "Dispatched or attempted, unverified", "Partially completed", "Failed",
        "Unsupported", "Blocked", "Cancelled", "Provider unavailable", "Typed confirmation required",
        "Multiple action outcomes", "Recovered",
    ] | None = Field(default=None, exclude=True)
    provider_state: Any = Field(default=None, repr=False, exclude=True)

    @property
    def user_text(self) -> str:
        """Text for user-facing output surfaces."""
        return self.presentation or self.text


class ToolExchange(LLMModel):
    response: LLMResponse = Field(repr=False)
    results: tuple[ToolResult, ...] = Field(repr=False)

    def is_paired(self) -> bool:
        calls = self.response.tool_calls
        return bool(calls) and len(calls) == len(self.results) and all(
            (call.name, call.id) == (result.name, result.id)
            for call, result in zip(calls, self.results)
        )


class LLMRequest(LLMModel):
    workload_hint: Literal["conversation", "read_only", "desktop"] | None = Field(default=None, exclude=True)

    @property
    def workload(self) -> str:
        return self.workload_hint or ("desktop" if self.tools or self.tool_exchanges else "conversation")

    messages: tuple[Message, ...] = Field(min_length=1, repr=False)
    system_instruction: str | None = Field(default=None, repr=False)
    tools: tuple[ToolDefinition, ...] = ()
    response_schema: dict[str, Any] | None = None
    tool_exchanges: tuple[ToolExchange, ...] = Field(default=(), repr=False)
    allow_tool_calls: bool = True
    turn_id: str | None = Field(default=None, exclude=True)
    compact_tool_results: bool = Field(default=False, exclude=True)
    output_token_limit: int | None = Field(default=None, ge=1, le=8192)


ErrorCategory = Literal[
    "authentication", "rate_limit", "quota", "transient", "network",
    "model_unavailable", "configuration", "safety", "invalid_response", "request", "unavailable",
    "personal_rate_limit", "upstream_rate_limit", "daily_quota", "overload", "billing", "timeout", "invalid_request",
    "unsupported_capability", "request_size",
]

COOLDOWN_ERRORS = frozenset({
    "rate_limit", "quota", "transient", "network", "personal_rate_limit",
    "upstream_rate_limit", "daily_quota", "overload", "timeout",
})
FALLBACK_ERRORS = COOLDOWN_ERRORS | {"model_unavailable", "unsupported_capability"}
prefer_provider_fallback: ContextVar[bool] = ContextVar("prefer_provider_fallback", default=False)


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
    accounts_generation_attempts = False

    def validate_model(self) -> int | None:
        """Check model availability and return the retry count, when available."""

    def close(self) -> None:
        """Release provider resources, if any."""

    def release_turn(self, turn_id: str) -> None:
        """Release any unused continuation capacity after a turn ends."""

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Generate a response or raise ProviderError."""

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        """Emit validated text deltas when supported and return the complete response."""
        return self.generate(request)
