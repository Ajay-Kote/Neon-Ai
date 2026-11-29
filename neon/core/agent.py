"""In-memory conversation orchestration for NEON."""

from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import uuid4

from neon.core.prompts import (
    CONCISE_VOICE_STYLE, DETAILED_STYLE, DIRECT_READING_HINT, DIRECT_READING_HINT_STYLE,
    DIRECT_READING_MARKER, DIRECT_READING_STYLE, NEON_SYSTEM_PROMPT, VOICE_STYLE,
)
from neon.llm.base import (
    FALLBACK_ERRORS, LLMProvider, LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolExchange, ToolResult,
)
from neon.tools.execution import ToolAuditContext, ToolAuditError, ToolExecutor
from neon.llm.voice_budget import voice_budget
from neon.security.permissions import PermissionLevel
from neon.tools.reading_intent import READING_TOOLS, reading_intent
from neon.tools.readings import format_readings, format_spoken_readings, reading_language
from neon.utils.timing import measure, note
from neon.voice.tts.language import query_language

MAX_TOOL_ROUNDS = 4
MAX_TOOL_CALLS = 8
DIRECT_READING_FIELDS = {
    "get_battery_status": {"percent", "charging", "ac_connected"},
    "get_memory_usage": {"percent", "used_bytes", "total_bytes", "available_bytes"},
    "get_cpu_usage": {"percent", "logical_cores"},
    "get_local_time": {"local_time"},
}


def _complete_reading(result: ToolResult) -> bool:
    fields = DIRECT_READING_FIELDS.get(result.name)
    if not result.ok or fields is None or not isinstance(result.value, dict):
        return False
    for key in fields:
        value = result.value.get(key)
        if key == "local_time":
            valid = format_spoken_readings((result,), "") is not None
        elif key in ("charging", "ac_connected"):
            valid = type(value) is bool
        elif key == "percent":
            valid = type(value) in (int, float) and 0 <= value <= 100
        else:
            valid = type(value) is int and value >= (1 if key == "logical_cores" else 0)
        if not valid:
            return False
    return True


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

    def respond(self, text: str, *, voice_turn: bool = False, concise_voice: bool = True,
                recover_tool_results: bool = False, text_stream: Callable[[str], None] | None = None,
                check_cancelled: Callable[[], None] | None = None) -> LLMResponse:
        if check_cancelled is not None:
            check_cancelled()
        if not text.strip():
            raise ValueError("Enter a message.")
        message = Message(role="user", text=text)
        required, historical = reading_intent(text, self._previous_readings) if text_stream is None else ((), False)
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
        budget = voice_budget.get() if voice_turn else None
        try:
            instruction = NEON_SYSTEM_PROMPT + (DETAILED_STYLE if self._detailed else "")
            if voice_turn:
                instruction += VOICE_STYLE
                language = {"en": "English", "hi": "Hindi in Devanagari", "hinglish": "Hinglish in Roman script"}.get(query_language(text))
                if language is not None:
                    instruction += f"\nAnswer the current turn in {language}."
                if concise_voice:
                    instruction += CONCISE_VOICE_STYLE
                if budget is not None and required and not self._detailed:
                    instruction += DIRECT_READING_STYLE
                if recover_tool_results and budget is not None:
                    instruction += DIRECT_READING_HINT_STYLE
                if text_stream is not None:
                    instruction += (
                        "\nThis turn has no tools. Do not claim current readings or actions. "
                        "Use plain prose and begin with a short, complete sentence."
                    )
            response = self._generate(
                (*history, message), current_results, uuid4().hex, required, instruction,
                bounded_voice=budget is not None, recover_tool_results=voice_turn and recover_tool_results,
                text_stream=text_stream, voice_turn=voice_turn,
                check_cancelled=check_cancelled,
            )
            if check_cancelled is not None:
                check_cancelled()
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
        if presentation is not None and response.voice_outcome is None:
            response = response.model_copy(update={"presentation": presentation})
            if voice_turn and not results:
                response = response.model_copy(update={"spoken_presentation": format_spoken_readings(
                    tuple(readings.values()), text,
                )})
        self._history.extend((message, Message(
            role="assistant", text=response.user_text, sensor_snapshot=bool(readings),
        )))
        return response

    def _historical_readings(self, names: tuple[str, ...], prompt: str) -> str:
        choose = reading_language(prompt)
        heading = choose("Historical system readings", "पिछली सिस्टम रीडिंग", "Pichhli system readings")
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
            return f"{heading} · {choose('unavailable', 'उपलब्ध नहीं', 'available nahi')}"
        if still_needed and names != READING_TOOLS:
            formatted = format_readings(tuple(
                ToolResult(name=name, ok=True) for name in names if name in still_needed
            ), prompt, detailed=self._detailed)
            sections.append(formatted)
        return "\n".join((heading, *sections))

    def _generate(
        self, messages: tuple[Message, ...], current_results: list[ToolResult], turn_id: str,
        required: tuple[str, ...], instruction: str, *, bounded_voice: bool = False,
        recover_tool_results: bool = False,
        text_stream: Callable[[str], None] | None = None,
        voice_turn: bool = False,
        check_cancelled: Callable[[], None] | None = None,
    ) -> LLMResponse:
        executor = self._executor
        tools = executor.registry.definitions() if executor and text_stream is None else ()
        allow_clock = not voice_turn or "get_local_time" in required
        if not allow_clock:
            tools = tuple(tool for tool in tools if tool.name != "get_local_time")
        eligible = {
            tool.name for tool in tools if tool.name in DIRECT_READING_FIELDS
            and executor.registry.get(tool.name).permission is PermissionLevel.READ_ONLY
            and not tool.parameters.get("properties")
        } if executor and recover_tool_results and bounded_voice else set()
        if eligible:
            tools = tuple(tool.model_copy(update={"parameters": {
                **tool.parameters, "properties": {DIRECT_READING_HINT: {"type": "boolean",
                    "description": "True only when verified readings alone fully answer the request."}},
            }}) if tool.name in eligible else tool for tool in tools)
        exchanges: list[ToolExchange] = []
        call_ids: set[str] = set()
        sampled: dict[str, ToolResult] = {}
        attempted_actions: set[tuple[str, str]] = set()
        calls_remaining = MAX_TOOL_CALLS
        marked_complete = False
        for round_index in range(MAX_TOOL_ROUNDS + 1):
            if check_cancelled is not None:
                check_cancelled()
            allow_calls = text_stream is None and round_index < MAX_TOOL_ROUNDS and calls_remaining > 0
            with measure("Model request preparation"):
                request = LLMRequest(
                    messages=messages, system_instruction=instruction, tools=tools,
                    tool_exchanges=tuple(exchanges), allow_tool_calls=allow_calls, turn_id=turn_id,
                )
            try:
                with measure("Agent model round", f"Round {round_index + 1}"):
                    budget = voice_budget.get() if bounded_voice else None
                    if budget is not None:
                        budget.check()
                    if text_stream is not None and callable(stream := getattr(self._provider, "generate_stream", None)):
                        response = stream(request, text_stream)
                    else:
                        response = self._provider.generate(request)
                    if check_cancelled is not None:
                        check_cancelled()
                    if budget is not None:
                        budget.check()
                note("Model result", f"Round {round_index + 1}: {len(response.tool_calls)} tool calls")
                if response.usage is not None:
                    usage = ", ".join(f"{key}={value}" for key, value in response.usage.model_dump(exclude_none=True).items())
                    if usage:
                        note("Provider token usage", usage)
            except ProviderError as exc:
                if check_cancelled is not None:
                    check_cancelled()
                if recover_tool_results and exchanges and exc.category != "safety":
                    recovered = self._recover_readings(current_results, required, marked_complete, messages[-1].text)
                    if recovered is not None:
                        note("Tool recovery", recovered.voice_outcome or "", failed=False)
                        return recovered
                # These are trusted local reads. A refusal or a failed continuation
                # still stops the turn without replaying any work.
                if bounded_voice or not required or exchanges or exc.category not in (FALLBACK_ERRORS | {"unavailable"}):
                    raise
                self._fill_readings(
                    required, current_results, ToolAuditContext(turn_id, None, None, None, "freshness_check"),
                    calls_remaining,
                )
                return LLMResponse(text="Local system readings")
            if not response.tool_calls:
                if bounded_voice and response.text.strip() == DIRECT_READING_MARKER:
                    raise ProviderError("The provider did not return a usable answer. Try rephrasing.", "invalid_response")
                context = ToolAuditContext(
                    turn_id, response.request_id, response.provider_name, response.model_name, "freshness_check",
                )
                missing = tuple(name for name in required if name not in sampled)
                self._fill_readings(missing, current_results, context, calls_remaining if allow_calls else 0)
                return response
            if not allow_calls or len(response.tool_calls) > calls_remaining:
                raise ProviderError("Tool call limit reached. Try a smaller request.")
            if not allow_clock and any(call.name == "get_local_time" for call in response.tool_calls):
                note("Voice tool request blocked", "Local clock was not requested", failed=True)
                raise ProviderError("The response tried to check the local clock without a time request. Try rephrasing.")
            if executor is None:
                raise ProviderError("Tool execution is unavailable.")
            batch_ids = [call.id for call in response.tool_calls if call.id is not None]
            if len(set(batch_ids)) != len(batch_ids) or call_ids.intersection(batch_ids):
                raise ProviderError("The provider returned duplicate tool call IDs.")
            call_ids.update(batch_ids)
            results = []
            context = ToolAuditContext(turn_id, response.request_id, response.provider_name, response.model_name)
            native_marks = []
            native_hint_supplied = False
            for call in response.tool_calls:
                if check_cancelled is not None:
                    check_cancelled()
                hint = call.arguments.get(DIRECT_READING_HINT)
                native_hint_supplied |= call.name in eligible and DIRECT_READING_HINT in call.arguments
                native_marks.append(call.name in eligible and hint is True)
                if call.name in eligible and type(hint) is bool:
                    call = call.model_copy(update={"arguments": {
                        key: value for key, value in call.arguments.items() if key != DIRECT_READING_HINT
                    }})
                sensor = call.name in READING_TOOLS and not call.arguments
                if sensor and call.name in sampled:
                    result = sampled[call.name].model_copy(update={"id": call.id})
                else:
                    result = self._execute(call, context, current_results, attempted_actions=attempted_actions)
                    if sensor:
                        sampled[call.name] = result
                results.append(result)
            explicit_complete = all(native_marks) if native_hint_supplied else response.text.strip() == DIRECT_READING_MARKER
            covered = bool(required) and set(sampled) == set(required) and len(results) == len(required)
            marked_complete = explicit_complete and covered
            if (
                round_index == 0 and not self._detailed and marked_complete
                and (DIRECT_READING_STYLE in instruction or bool(eligible))
                and all(
                    (entry := executor.registry.get(result.name)) is not None
                    and entry.permission is PermissionLevel.READ_ONLY and _complete_reading(result)
                    for result in results
                )
                and format_spoken_readings(tuple(results), messages[-1].text) is not None
            ):
                note("Tool continuation", "skipped · complete verified readings")
                return response.model_copy(update={"text": "Current system readings", "tool_calls": (), "provider_state": None})
            if recover_tool_results:
                note("Tool continuation gate",
                     f"completion signal={explicit_complete}; reading coverage={covered}; "
                     f"complete values={all(_complete_reading(result) for result in results)}")
            exchanges.append(ToolExchange(response=response, results=tuple(results)))
            calls_remaining -= len(results)
        raise ProviderError("Tool call limit reached. Try a smaller request.")

    def _recover_readings(self, results, required, marked_complete, prompt) -> LLMResponse | None:
        assert self._executor is not None
        verified = tuple(
            result for result in results if result.ok and result.name in READING_TOOLS
            and isinstance(result.value, dict)
            and (tool := self._executor.registry.get(result.name)) is not None
            and tool.permission is PermissionLevel.READ_ONLY
            and format_spoken_readings((result,), "") is not None
        )
        if not verified:
            return None
        complete = (
            marked_complete and len(verified) == len(results)
            and set(required) == {result.name for result in verified}
            and all(_complete_reading(result) for result in verified)
        )
        choose = reading_language(prompt)
        heading = choose("Recovered answer from verified readings.", "सत्यापित रीडिंग से जवाब मिला।",
                         "Verified readings se jawab mila.") if complete else choose(
            "Partial answer. I can report the verified readings, but I couldn't finish the rest.",
            "आंशिक जवाब। सत्यापित रीडिंग दे सकती हूँ, लेकिन बाकी जवाब पूरा नहीं हुआ।",
            "Yeh partial jawab hai. Verified readings de sakti hoon, lekin baaki jawab poora nahi hua.",
        )
        if any(result.name not in READING_TOOLS for result in results):
            heading += choose(" Other tools may already have run. Check their outcomes before retrying.",
                              " अन्य टूल चल चुके हो सकते हैं। दोबारा कोशिश करने से पहले उनके नतीजे देखें।",
                              " Baaki tools chal chuke ho sakte hain. Dobara koshish se pehle unke results dekhein.")
        readings = format_readings(verified, prompt, detailed=self._detailed)
        spoken = format_spoken_readings(verified, prompt) or readings
        return LLMResponse(
            text=f"{heading}\n{readings}", spoken_presentation=f"{heading} {spoken}",
            voice_outcome="Recovered" if complete else "Partially completed",
        )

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
        *, attempted_actions: set[tuple[str, str]] | None = None,
    ) -> ToolResult:
        assert self._executor is not None
        try:
            result = self._executor.execute(call, context=context, attempted_actions=attempted_actions)
        except ToolAuditError as exc:
            current_results.append(exc.result)
            raise
        current_results.append(result)
        return result
