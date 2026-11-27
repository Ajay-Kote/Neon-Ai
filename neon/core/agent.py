"""In-memory conversation orchestration for NEON."""

from collections import deque
from datetime import datetime
from typing import Literal
from uuid import uuid4

from neon.core.prompts import DETAILED_STYLE, NEON_SYSTEM_PROMPT
from neon.llm.base import (
    FALLBACK_ERRORS, LLMProvider, LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolExchange, ToolResult,
)
from neon.tools.execution import ToolAuditContext, ToolAuditError, ToolExecutor
from neon.tools.reading_intent import READING_TOOLS, reading_intent
from neon.tools.readings import format_readings

MAX_TOOL_ROUNDS = 4
MAX_TOOL_CALLS = 8


class ToolSequenceError(ProviderError):
    """The turn stopped and its observed tool results remain in session memory."""

    def __init__(self, cause: ProviderError, results: tuple[ToolResult, ...]) -> None:
        super().__init__(
            f"{cause} This turn stopped after tool results were recorded. "
            "Check the reported outcomes before retrying.", cause.category,
            retry_attempts=cause.retry_attempts, retry_after=cause.retry_after,
        )
        self.results = results


class NeonAgent:
    def __init__(
        self, provider: LLMProvider, max_history_turns: int = 12, *, executor: ToolExecutor | None = None,
        response_style: Literal["concise", "detailed"] = "concise",
    ) -> None:
        if max_history_turns < 0:
            raise ValueError("History limit must be nonnegative.")
        self._provider = provider
        self._history: deque[Message] = deque(maxlen=2 * max_history_turns)
        self._snapshots: deque[tuple[datetime, tuple[ToolResult, ...]]] = deque(maxlen=max_history_turns)
        self._previous_readings: tuple[str, ...] = ()
        self._executor = executor
        self._detailed = response_style == "detailed"
        self._last_tool_results: tuple[ToolResult, ...] = ()

    @property
    def last_tool_results(self) -> tuple[ToolResult, ...]:
        return self._last_tool_results

    def clear(self) -> None:
        self._history.clear()
        self._snapshots.clear()
        self._previous_readings = ()
        self._last_tool_results = ()

    def respond(self, text: str) -> LLMResponse:
        if not text.strip():
            raise ValueError("Enter a message.")
        message = Message(role="user", text=text)
        required, historical = reading_intent(text, self._previous_readings)
        self._previous_readings = ()
        if historical:
            reply = self._historical_readings(required, text)
            self._history.extend((message, Message(role="assistant", text=reply, sensor_snapshot=True)))
            return LLMResponse(text=reply)

        history = tuple(self._history)
        if required:
            history = tuple(
                item.model_copy(update={"text": "(Historical system readings omitted.)"})
                if item.sensor_snapshot else item for item in history
            )
        current_results: list[ToolResult] = []
        try:
            response = self._generate((*history, message), current_results, uuid4().hex, required)
            if not response.text.strip():
                raise ProviderError("The provider returned no conversation text.")
        except ProviderError as exc:
            if current_results:
                raise ToolSequenceError(exc, tuple(current_results)) from None
            raise
        finally:
            if current_results:
                self._last_tool_results = tuple(current_results)
            readings = {result.name: result for result in current_results if result.name in READING_TOOLS}
            if readings:
                self._snapshots.append((datetime.now().astimezone(), tuple(readings.values())))
                if self._history.maxlen:
                    self._previous_readings = tuple(readings)
        results = tuple(result for result in current_results if result.name not in READING_TOOLS)
        presentation = format_readings((*readings.values(), *results), text, detailed=self._detailed)
        if presentation is not None:
            response = response.model_copy(update={"presentation": presentation})
        self._history.extend((message, Message(
            role="assistant", text=response.user_text, sensor_snapshot=bool(readings),
        )))
        return response

    def _historical_readings(self, names: tuple[str, ...], prompt: str) -> str:
        hindi = any("\u0900" <= char <= "\u097f" for char in prompt)
        heading = "पिछली सिस्टम रीडिंग" if hindi else "Historical system readings"
        still_needed = set(names)
        sections = []
        for recorded, snapshot in reversed(self._snapshots):
            matching = tuple(result for result in snapshot if result.name in still_needed)
            if matching:
                formatted = format_readings(matching, prompt, detailed=self._detailed)
                sections.append(f"{recorded.isoformat(sep=' ', timespec='seconds')}\n{formatted}")
                still_needed.difference_update(result.name for result in matching)
            if not still_needed:
                break
        if not sections:
            return f"{heading} · {'उपलब्ध नहीं' if hindi else 'unavailable'}"
        if still_needed and names != READING_TOOLS:
            formatted = format_readings(tuple(
                ToolResult(name=name, ok=True) for name in names if name in still_needed
            ), prompt, detailed=self._detailed)
            sections.append(formatted)
        return "\n".join((heading, *sections))

    def _generate(
        self, messages: tuple[Message, ...], current_results: list[ToolResult], turn_id: str,
        required: tuple[str, ...],
    ) -> LLMResponse:
        executor = self._executor
        tools = executor.registry.definitions() if executor else ()
        exchanges: list[ToolExchange] = []
        call_ids: set[str] = set()
        sampled: dict[str, ToolResult] = {}
        calls_remaining = MAX_TOOL_CALLS
        for round_index in range(MAX_TOOL_ROUNDS + 1):
            allow_calls = round_index < MAX_TOOL_ROUNDS and calls_remaining > 0
            request = LLMRequest(
                messages=messages,
                system_instruction=NEON_SYSTEM_PROMPT + (DETAILED_STYLE if self._detailed else ""),
                tools=tools,
                tool_exchanges=tuple(exchanges),
                allow_tool_calls=allow_calls,
                turn_id=turn_id,
            )
            try:
                response = self._provider.generate(request)
            except ProviderError as exc:
                # These are trusted local reads. A refusal or a failed continuation
                # still stops the turn without replaying any work.
                if not required or exchanges or exc.category not in (FALLBACK_ERRORS | {"unavailable"}):
                    raise
                self._fill_readings(
                    required, current_results, ToolAuditContext(turn_id, None, None, None, "freshness_check"),
                    calls_remaining,
                )
                return LLMResponse(text="Local system readings")
            if not response.tool_calls:
                context = ToolAuditContext(
                    turn_id, response.request_id, response.provider_name, response.model_name, "freshness_check",
                )
                missing = tuple(name for name in required if name not in sampled)
                self._fill_readings(missing, current_results, context, calls_remaining if allow_calls else 0)
                return response
            if not allow_calls or len(response.tool_calls) > calls_remaining:
                raise ProviderError("Tool call limit reached. Try a smaller request.")
            if executor is None:
                raise ProviderError("Tool execution is unavailable.")
            batch_ids = [call.id for call in response.tool_calls if call.id is not None]
            if len(set(batch_ids)) != len(batch_ids) or call_ids.intersection(batch_ids):
                raise ProviderError("The provider returned duplicate tool call IDs.")
            call_ids.update(batch_ids)
            results = []
            context = ToolAuditContext(turn_id, response.request_id, response.provider_name, response.model_name)
            for call in response.tool_calls:
                sensor = call.name in READING_TOOLS and not call.arguments
                if sensor and call.name in sampled:
                    result = sampled[call.name].model_copy(update={"id": call.id})
                else:
                    result = self._execute(call, context, current_results)
                    if sensor:
                        sampled[call.name] = result
                results.append(result)
            exchanges.append(ToolExchange(response=response, results=tuple(results)))
            calls_remaining -= len(results)
        raise ProviderError("Tool call limit reached. Try a smaller request.")

    def _fill_readings(
        self, names: tuple[str, ...], results: list[ToolResult], context: ToolAuditContext, budget: int,
    ) -> None:
        for index, name in enumerate(names):
            if self._executor is not None and index < budget:
                self._execute(ToolCall(name=name), context, results)
            else:
                results.append(ToolResult(name=name, ok=False, error="No fresh reading available."))

    def _execute(
        self, call: ToolCall, context: ToolAuditContext, current_results: list[ToolResult],
    ) -> ToolResult:
        assert self._executor is not None
        try:
            result = self._executor.execute(call, context=context)
        except ToolAuditError as exc:
            current_results.append(exc.result)
            raise
        current_results.append(result)
        return result
