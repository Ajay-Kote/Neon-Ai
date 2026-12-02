"""Metadata-only instrumentation for provider routing and Gemini HTTP attempts."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from time import perf_counter
from uuid import uuid4

import httpx

from neon.llm.base import LLMRequest, TokenUsage

Sink = Callable[[dict], None]
sink: ContextVar[Sink | None] = ContextVar("provider_diagnostic_sink", default=None)
request_id: ContextVar[str | None] = ContextVar("provider_diagnostic_request", default=None)
active_attempt: ContextVar["Attempt | None"] = ContextVar("provider_diagnostic_attempt", default=None)
generation_context: ContextVar[tuple[str | None, int]] = ContextVar("generation_context", default=(None, 0))


def emit(event: str, **fields) -> None:
    if (output := sink.get()) is not None:
        output({"event": event, "request_id": request_id.get(), **fields})


@contextmanager
def capture(output: Sink | None, identifier: str | None = None, *, request: LLMRequest | None = None) -> Iterator[None]:
    current_sink = output if output is not None else sink.get()
    observer = sink.set(current_sink)
    identity = request_id.set(identifier or request_id.get() or uuid4().hex)
    context = generation_context.set(
        (request.turn_id, len(request.tool_exchanges)) if request is not None else generation_context.get()
    )
    try:
        yield
    finally:
        generation_context.reset(context)
        request_id.reset(identity)
        sink.reset(observer)


def json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def request_sizes(request: LLMRequest) -> dict:
    return {
        "system_prompt_bytes": len((request.system_instruction or "").encode("utf-8")),
        "history_bytes": sum(len(message.text.encode("utf-8")) for message in request.messages[:-1]),
        "history_messages": len(request.messages) - 1,
        "user_message_bytes": len(request.messages[-1].text.encode("utf-8")),
        "tool_count": len(request.tools),
        "schema_bytes": sum(json_size(tool.parameters) for tool in request.tools),
        "tool_declarations_bytes": json_size([tool.model_dump(mode="json") for tool in request.tools]) if request.tools else 0,
        "continuation_rounds": len(request.tool_exchanges),
    }


@dataclass
class Attempt:
    started: float = field(default_factory=perf_counter)
    fields: dict = field(default_factory=lambda: {
        "http_requests_built": 0, "http_requests_sent": 0, "http_status": None, "http_sent": False,
    })

    def trace(self, event: str, _details: dict) -> None:
        # The transport may call this with request/response headers. Never
        # inspect or serialize the details, which can contain credentials.
        if event.endswith(".send_request_body.complete"):
            self.fields["http_sent"] = True
            self.fields["http_requests_sent"] += 1

    def transport_error(self, exc: Exception) -> None:
        if self.fields["http_sent"] is not True and isinstance(
            exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout),
        ):
            self.fields["http_sent"] = False

    def request(self, request) -> None:
        self.fields["http_requests_built"] += 1
        self.fields.setdefault("request_started_at", datetime.now(timezone.utc).isoformat())
        self.fields["http_sent"] = None
        timeout = request.extensions.get("timeout", {})
        self.fields["http_timeout_seconds"] = {
            key: timeout[key] for key in ("connect", "read", "write", "pool")
            if key in timeout
        }
        server_timeout = request.headers.get("X-Server-Timeout")
        self.fields["server_timeout_seconds"] = int(server_timeout) if server_timeout and server_timeout.isdecimal() else None
        request.extensions["trace"] = self.trace
        try:
            self.fields["payload_bytes"] = len(request.content)
        except httpx.RequestNotRead:
            # A streaming request body may not expose content without consuming it.
            self.fields["payload_bytes"] = None

    def response(self, response) -> None:
        self.fields.setdefault("first_response_headers_ms", round((perf_counter() - self.started) * 1000, 2))
        self.fields["http_status"] = response.status_code
        if self.fields["http_sent"] is not True:
            self.fields["http_requests_sent"] += 1
        self.fields["http_sent"] = True


def observe_transport_error(exc: Exception) -> None:
    if (attempt := active_attempt.get()) is not None:
        attempt.transport_error(exc)


def observe_token_usage(usage: TokenUsage | None) -> None:
    if usage is not None and (attempt := active_attempt.get()) is not None:
        # Stream events are cumulative snapshots. Each reported field replaces
        # its earlier value in the same attempt.
        attempt.fields.setdefault("token_usage", {}).update(usage.model_dump(exclude_none=True))


def observe_error_details(**details) -> None:
    if (attempt := active_attempt.get()) is not None:
        attempt.fields.update(details)


def observe_first_text() -> None:
    if (attempt := active_attempt.get()) is not None:
        attempt.fields.setdefault("first_text_ms", round((perf_counter() - attempt.started) * 1000, 2))


def on_request(request) -> None:
    if (attempt := active_attempt.get()) is not None:
        attempt.request(request)


def on_response(response) -> None:
    if (attempt := active_attempt.get()) is not None:
        attempt.response(response)


@contextmanager
def observe_attempt(provider: str, model: str | None, operation: str, number: int, timeout_seconds: float):
    attempt = Attempt()
    token = active_attempt.set(attempt if sink.get() is not None else None)
    try:
        yield attempt.fields
    finally:
        active_attempt.reset(token)
        turn_id, continuation = generation_context.get()
        emit("http_attempt", provider=provider, model=model, operation=operation, attempt=number,
             turn_id=turn_id, continuation_rounds=continuation, configured_timeout_seconds=timeout_seconds,
             duration_ms=round((perf_counter() - attempt.started) * 1000, 2),
             **attempt.fields)
