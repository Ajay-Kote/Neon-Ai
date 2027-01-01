"""In-memory conversation orchestration for NEON."""

from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import PureWindowsPath
import re
from time import monotonic
from typing import Literal
from uuid import uuid4

from neon.core.agent_request import (
    DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION, RESTORE_PREVIOUS, ManageWindowIntent, OpenApplicationIntent,
    build_model_request, generate_round, prepare_tools,
)
from neon.core.agent_response import (
    action_outcome, action_results, complete_reading, present_turn, recover_readings,
)
from neon.core.conversation_context import (
    DEFAULT_HISTORY_BYTES, DEFAULT_RECENT_TURNS, MAX_PREFERENCES, remember_preference, select_history,
)

from neon.core.prompts import (
    CONCISE_VOICE_STYLE, DETAILED_STYLE, DIRECT_READING_HINT,
    DIRECT_READING_MARKER, NEON_SYSTEM_PROMPT, VOICE_STYLE,
)
from neon.desktop.applications.feedback import (
    format_application_launches, format_application_opening, format_application_request_failure,
    format_application_resolution,
)
from neon.desktop.filesystem.workflow import FilePage, bind_file_target, validate_file_plan
from neon.desktop.filesystem.resolution import expand_named_folder_plan
from neon.desktop.filesystem.discovery import CREATES, FILE_CHANGES, FILE_OPENS, FILE_SEARCHES, FILE_TOOLS, RESULT_LIFETIME, folder_scope_authorized, location_authorized
from neon.desktop.output.controls import BRIGHTNESS_TOOLS, OUTPUT_TOOLS, OUTPUT_WRITES, VOLUME_TOOLS, requested_output
from neon.desktop.output.feedback import output_preview
from neon.desktop.power import POWER_WRITES, format_power_outcome
from neon.desktop.screenshots import (
    SCREENSHOT_TOOL, ScreenshotArguments, format_screenshot, screenshot_launch_target, screenshot_matches,
)
from neon.desktop.input.controls import (
    INPUT_READS, INPUT_TOOLS, WRITING_CLARIFICATION_SECONDS, InputTurn, WritingClarification,
    active_input, format_input_outcomes, names_notepad, validate_input_plan,
)
from neon.desktop.intents import RestorePreviousIntent, _MUTATING, domain_mentioned, unpack_plan, validate_plan
from neon.desktop.applications.catalog import (
    BROWSER_REQUESTS, CLARIFICATION_SECONDS, ApplicationChoice, ApplicationClarification,
    requested_application, requested_new_window, requested_terminal,
)
from neon.desktop.applications.identity import application_aliases, mentions, normalize_name
from neon.desktop.windows.feedback import format_window_observations, window_preview
from neon.desktop.windows.service import (
    WINDOW_PLAN_READS, WINDOW_TOOLS, WindowChoice, WindowClarification, WindowRequest, named_contextual_restore,
    repeated_window, requested_window,
)
from neon.intent.router import IntentRouter
from neon.llm.base import (
    FALLBACK_ERRORS, LLMProvider, LLMResponse, Message, ProviderError, ToolCall, ToolExchange,
    ToolResult,
)
from neon.tools.execution import ToolAuditContext, ToolAuditError, ToolExecutor
from neon.llm.voice_budget import VoiceDeadlineExceeded, voice_budget
from neon.security.permissions import PermissionLevel
from neon.tools.reading_intent import READING_TOOLS, reading_intent
from neon.tools.readings import format_readings, format_spoken_readings, reading_language
from neon.utils.timing import active_trace, measure, note
from neon.voice.tts.language import query_language
from neon.vision.observation import OBSERVE_SCREEN, format_observation, requested_observation

MAX_TOOL_ROUNDS = 4
MAX_TOOL_CALLS = 8
ACTION_CONTEXT_SECONDS = 45.0
_CANCEL_PENDING = {
    "cancel", "never mind", "no", "cancel that operation", "cancel the operation",
    "रद्द करो", "नहीं", "वह कार्रवाई रद्द करो", "rehne do", "operation cancel karo",
}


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
        response_style: Literal["concise", "detailed"] = "concise", intent_router: IntentRouter | None = None,
        max_history_bytes: int = DEFAULT_HISTORY_BYTES, recent_history_turns: int = DEFAULT_RECENT_TURNS,
        compact_tool_results: bool = True,
    ) -> None:
        if max_history_turns < 0:
            raise ValueError("History limit must be nonnegative.")
        if max_history_bytes < 0 or recent_history_turns < 0:
            raise ValueError("History budget and recent turns must be nonnegative.")
        self._provider = provider
        self._history: deque[Message] = deque(maxlen=2 * max_history_turns)
        self._preferences: deque[tuple[Message, Message]] = deque(maxlen=MAX_PREFERENCES)
        self._max_history_bytes = max_history_bytes
        self._recent_history_turns = recent_history_turns
        self._compact_tool_results = compact_tool_results
        self._snapshots: deque[tuple[datetime, tuple[ToolResult, ...]]] = deque(maxlen=max_history_turns)
        self._previous_readings: tuple[str, ...] = ()
        self._executor = executor
        self._intent_router = intent_router
        self._detailed = response_style == "detailed"
        self._last_tool_results: tuple[ToolResult, ...] = ()
        self._application_clarification: ApplicationClarification | WindowClarification | None = None
        self._action_context: tuple[str, float, ToolCall | None, str | None] | None = None
        self._writing_clarification: WritingClarification | None = None
        self._file_page: FilePage | None = None
        self._file_clarification: tuple[float, ToolCall, str, str] | None = None

    @property
    def last_tool_results(self) -> tuple[ToolResult, ...]:
        return self._last_tool_results

    def clear(self) -> None:
        self._history.clear()
        self._preferences.clear()
        self._snapshots.clear()
        self._previous_readings = ()
        self._last_tool_results = ()
        self.cancel_application_clarification()
        self._action_context = None

    def cancel_application_clarification(self) -> None:
        self._application_clarification = None
        self._file_page = None
        self._file_clarification = None
        self._writing_clarification = None

    def _remember_turn(self, user: Message, assistant: Message) -> None:
        turn = user, assistant
        self._history.extend(turn)
        if self._history.maxlen and self._max_history_bytes:
            remember_preference(self._preferences, turn)

    def respond(self, text: str, *, voice_turn: bool = False, concise_voice: bool = True,
                recover_tool_results: bool = False, text_stream: Callable[[str], None] | None = None,
                check_cancelled: Callable[[], None] | None = None,
                action_feedback: Callable[[str], None] | None = None) -> LLMResponse:
        pending, self._application_clarification = self._application_clarification, None
        writing, self._writing_clarification = self._writing_clarification, None
        if writing is not None and (text_stream is not None or monotonic() >= writing.expires_at):
            writing = None
        file_page, self._file_page = self._file_page, None
        if file_page is not None and monotonic() >= file_page.expires_at:
            file_page = None
        file_clarification, self._file_clarification = self._file_clarification, None
        if file_clarification is not None and monotonic() >= file_clarification[0]:
            file_clarification = None
        action_context, self._action_context = self._action_context, None
        if action_context is not None and monotonic() >= action_context[1]:
            action_context = None
        restore_call = action_context[2] if action_context is not None else None
        contextual_output = action_context[0] if action_context is not None and action_context[0] in {"volume", "brightness"} else None
        contextual_window = action_context[0] if restore_call is not None and restore_call.name == "restore_window" else None
        window_repeat = repeated_window(text, action_context[3]) if contextual_window is not None else None
        if check_cancelled is not None:
            check_cancelled()
        if not text.strip():
            raise ValueError("Enter a message.")
        message = Message(role="user", text=text)
        pending = pending if pending is not None and monotonic() < pending.expires_at and text_stream is None else None
        choice = pending.select(text) if pending is not None else None
        if (writing is not None or pending is not None or file_page is not None or file_clarification is not None
                ) and normalize_name(text) in _CANCEL_PENDING:
            reply = reading_language(text)("Launch cancelled." if pending else
                                           "Writing cancelled." if writing else "File request cancelled.", "ऐप खोलना रद्द हुआ।", "App kholna cancel ho gaya.")
            self._remember_turn(message, Message(role="assistant", text=reply))
            return LLMResponse(text=reply)
        required, historical = reading_intent(text, self._previous_readings) if text_stream is None else ((), False)
        self._previous_readings = ()
        if historical:
            reply = self._historical_readings(required, text)
            self._remember_turn(message, Message(role="assistant", text=reply, sensor_snapshot=True))
            return LLMResponse(text=reply)

        history = tuple(self._history)
        if required:
            history = tuple(
                item.model_copy(update={"text": "(Historical system readings omitted.)"})
                if item.sensor_snapshot else item for item in history
            )
        current_results: list[ToolResult] = []
        routing_candidates: list[frozenset[str]] = []
        budget = voice_budget.get() if voice_turn else None
        turn_id = uuid4().hex
        if (trace := active_trace.get()) is not None:
            trace.turn_id = turn_id
        try:
            with measure("System prompt construction"):
                instruction = NEON_SYSTEM_PROMPT + (DETAILED_STYLE if self._detailed else "")
                if voice_turn:
                    instruction += VOICE_STYLE
                    language = {"en": "English", "hi": "Hindi in Devanagari", "hinglish": "Hinglish in Roman script"}.get(query_language(text))
                    if language is not None:
                        instruction += f"\nAnswer the current turn in {language}."
                    if concise_voice:
                        instruction += CONCISE_VOICE_STYLE
                    if text_stream is not None:
                        instruction += (
                            "\nThis turn has no tools. Do not claim current readings or actions. "
                            "Use plain prose and begin with a short, complete sentence."
                        )
            if isinstance(choice, WindowChoice):
                reply = self._manage_window(
                    choice.request_text, text, ToolAuditContext(turn_id, None, None, None, "application_clarification"),
                    current_results, set(), check_cancelled=check_cancelled, voice_turn=voice_turn,
                    action_feedback=action_feedback, expected_id=choice.window_id,
                )
                response = LLMResponse(text=reply)
            elif isinstance(choice, ApplicationChoice):
                reply = self._open_application(
                    choice.request(), text, ToolAuditContext(turn_id, None, None, None, "application_clarification"),
                    current_results, set(), check_cancelled=check_cancelled, voice_turn=voice_turn,
                    action_feedback=action_feedback, expected_id=choice.app_id,
                )
                response = LLMResponse(text=reply)
            elif (text_stream is None and self._executor is not None
                  and (observation := requested_observation(text)) is not None
                  and (tool := self._executor.registry.get(OBSERVE_SCREEN)) is not None
                  and tool.enabled and tool.permission is not PermissionLevel.BLOCKED):
                result = self._execute(
                    ToolCall(name=OBSERVE_SCREEN, arguments=observation.model_dump(mode="json")),
                    ToolAuditContext(turn_id, None, None, None, "local_observation"),
                    current_results, attempted_actions=set(), check_cancelled=check_cancelled,
                    request_text=text, voice_turn=voice_turn,
                )
                displayed, spoken = format_observation(result, text)
                response = LLMResponse(text=spoken, presentation=displayed, spoken_presentation=spoken)
            else:
                response = self._generate(
                    (*history, message), current_results, turn_id, required, instruction,
                    bounded_voice=budget is not None, recover_tool_results=voice_turn and recover_tool_results,
                    text_stream=text_stream, voice_turn=voice_turn,
                    check_cancelled=check_cancelled, action_feedback=action_feedback,
                    contextual_output=contextual_output, contextual_window=contextual_window, restore_call=restore_call,
                    file_page=file_page, file_clarification=file_clarification, writing=writing,
                    routing_candidates=routing_candidates,
                    preserve_history=pending is not None,
                    window_repeat=window_repeat,
                )
            if check_cancelled is not None:
                try:
                    check_cancelled()
                except Exception:
                    self.cancel_application_clarification()
                    raise
            if not response.text.strip():
                raise ProviderError("The provider returned no conversation text.")
        except ProviderError as exc:
            if exc.category in (FALLBACK_ERRORS | {"unavailable"}) and not any(
                result.name in _MUTATING or result.name in INPUT_TOOLS for result in current_results
            ):
                self._application_clarification = self._application_clarification or pending
                self._writing_clarification = self._writing_clarification or writing
                self._action_context = self._action_context or action_context
                self._file_page = self._file_page or file_page
                self._file_clarification = self._file_clarification or file_clarification
            if current_results:
                raise ToolSequenceError(exc, tuple(current_results)) from None
            raise
        finally:
            if isinstance(self._provider, LLMProvider):
                self._provider.release_turn(turn_id)
            if routing_candidates and current_results and self._intent_router is not None and self._executor is not None:
                self._intent_router.record_usage(
                    turn_id, routing_candidates[0], current_results, self._executor.registry,
                )
            readings = self._record_turn_results(current_results)
        response, history_user, history_reply = present_turn(
            response, message, current_results, readings, voice_turn=voice_turn, detailed=self._detailed,
            window_clarification=isinstance(self._application_clarification, WindowClarification),
            file_clarification=self._file_clarification is not None,
            writing_clarification=self._writing_clarification is not None,
        )
        self._remember_turn(history_user, history_reply)
        return response

    def _record_turn_results(self, current_results: list[ToolResult]) -> dict[str, ToolResult]:
        if current_results:
            self._last_tool_results = tuple(
                result.model_copy(update={"value": {k: v for k, v in result.value.items() if k != "ocr_text"}})
                if result.name == OBSERVE_SCREEN and isinstance(result.value, dict) else result
                for result in current_results
            )
        completed_outputs = [result for result in current_results
                             if result.ok and result.name in {"set_volume", "adjust_volume", "set_brightness", "adjust_brightness"}]
        mutations = [result for result in current_results if result.name in _MUTATING]
        if len(mutations) == 1 and completed_outputs:
            latest = completed_outputs[0]
            domain = "brightness" if "brightness" in latest.name else "volume"
            data = latest.value if isinstance(latest.value, dict) else {}
            previous = data.get("previous_percent")
            display = data.get("display", {})
            target = ({"monitor": display["display_id"]} if domain == "brightness" and "display_id" in display
                      else {"expected_endpoint": data["endpoint_id"]} if domain == "volume" and "endpoint_id" in data
                      else None)
            restore = (ToolCall(name=f"set_{domain}", arguments={"percent": previous, **target})
                       if type(previous) is int and target is not None else None)
            self._action_context = domain, monotonic() + ACTION_CONTEXT_SECONDS, restore, None
        elif len(mutations) == 1 and mutations[0].ok and mutations[0].name in {"maximize_window", "minimize_window"}:
            data = mutations[0].value
            if isinstance(data, dict) and isinstance(data.get("window_id"), str):
                self._action_context = (
                    data["application"]["name"], monotonic() + ACTION_CONTEXT_SECONDS,
                    ToolCall(name="restore_window", arguments={"window_id": data["window_id"]}),
                    WINDOW_TOOLS[mutations[0].name],
                )
        readings = {result.name: result for result in current_results if result.name in READING_TOOLS}
        if readings:
            self._snapshots.append((datetime.now().astimezone(), tuple(readings.values())))
            if self._history.maxlen:
                self._previous_readings = tuple(readings)
        return readings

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
        action_feedback: Callable[[str], None] | None = None,
        contextual_output: str | None = None, contextual_window: str | None = None, restore_call: ToolCall | None = None,
        file_page: FilePage | None = None,
        file_clarification: tuple[float, ToolCall, str, str] | None = None,
        writing: WritingClarification | None = None,
        routing_candidates: list[frozenset[str]] | None = None,
        preserve_history: bool = False,
        window_repeat: WindowRequest | None = None,
    ) -> LLMResponse:
        executor = self._executor
        prepared = prepare_tools(
            executor, self._intent_router, messages[-1].text, turn_id, required, instruction,
            voice_turn=voice_turn, streaming=text_stream is not None, bounded_voice=bounded_voice,
            recover_tool_results=recover_tool_results, detailed=self._detailed, preserve_history=preserve_history,
            contextual_output=contextual_output, contextual_window=contextual_window, restore_call=restore_call,
            file_page=file_page, file_clarification=file_clarification, writing=writing, window_repeat=window_repeat,
            routing_candidates=routing_candidates,
        )
        tools = prepared.definitions
        advertised = prepared.advertised
        input_turn = prepared.input_turn
        eligible = prepared.eligible
        exchanges: list[ToolExchange] = []
        call_ids: set[str] = set()
        sampled: dict[str, ToolResult] = {}
        attempted_actions: set[tuple[str, str]] = set()
        calls_remaining = MAX_TOOL_CALLS
        marked_complete = False
        user_text = messages[-1].text
        open_request = requested_application(user_text) if prepared.open_available else None
        window_request = requested_window(user_text) if prepared.windows_available else None
        output_request = requested_output(user_text)

        def announce_output(action: str):
            if action_feedback is None or voice_turn and action == "unmute_audio":
                return None
            return lambda _: action_feedback(output_preview(action, user_text))

        def announce(name: str) -> None:
            if action_feedback is not None:
                action_feedback(format_application_opening(name, messages[-1].text))

        if (executor is not None and RESTORE_PREVIOUS.name in advertised and restore_call is not None
                and contextual_window is not None and named_contextual_restore(user_text, contextual_window)):
            plan = validate_plan(
                user_text, (ToolCall(name=RESTORE_PREVIOUS.name),), executor.registry,
                {RESTORE_PREVIOUS.name: RestorePreviousIntent}, contextual_window=contextual_window,
            )
            if plan is not None:
                self._execute(
                    restore_call, ToolAuditContext(turn_id, None, None, None, "contextual_restore"),
                    current_results, attempted_actions=attempted_actions, check_cancelled=check_cancelled,
                    request_text=f"restore window {restore_call.arguments['window_id']}", voice_turn=voice_turn,
                    semantic_intent=True,
                )
                return LLMResponse(text="Restore outcome")

        if open_request is not None and open_request[0] in BROWSER_REQUESTS:
            reply = self._open_application(
                user_text, user_text, ToolAuditContext(turn_id, None, None, None, "application_clarification"),
                current_results, attempted_actions, check_cancelled=check_cancelled, voice_turn=voice_turn,
                action_feedback=action_feedback,
            )
            return LLMResponse(text=reply)

        with measure("Conversation context"):
            provider_history = select_history(
                messages[:-1], messages[-1], max_bytes=self._max_history_bytes,
                recent_turns=self._recent_history_turns, preferences=tuple(self._preferences),
                preserve=preserve_history or any(state is not None for state in (
                    writing, file_page, file_clarification, contextual_output, contextual_window, restore_call,
                )),
            )
            provider_messages = (*provider_history, messages[-1])
        for round_index in range(MAX_TOOL_ROUNDS + 1):
            if check_cancelled is not None:
                check_cancelled()
            allow_calls = (text_stream is None and round_index < MAX_TOOL_ROUNDS and calls_remaining > 0
                           and (not prepared.narrowed or bool(tools)))
            request = build_model_request(
                prepared, provider_messages, exchanges, turn_id, allow_calls=allow_calls,
                compact_tool_results=self._compact_tool_results,
            )
            try:
                response = generate_round(
                    self._provider, request, round_index, bounded_voice=bounded_voice,
                    text_stream=text_stream, check_cancelled=check_cancelled,
                )
            except ProviderError as exc:
                if check_cancelled is not None:
                    check_cancelled()
                if not current_results and exc.category in (FALLBACK_ERRORS | {"unavailable"}):
                    self._file_page = file_page
                    self._file_clarification = file_clarification
                if (open_request is not None and not any(r.name == "launch_application" for r in current_results)
                        and not (file_page is not None and open_request[0] in {"it", "that", "this", "this one", "that one"})):
                    return LLMResponse(
                        text=format_application_request_failure(
                            user_text, timeout=exc.category == "timeout", deadline=isinstance(exc, VoiceDeadlineExceeded),
                        ),
                        voice_outcome=("Provider unavailable" if exc.category in FALLBACK_ERRORS | {"unavailable"}
                                       else "Failed") if voice_turn else None,
                    )
                if recover_tool_results and exchanges and exc.category != "safety":
                    recovered = recover_readings(
                        self._executor, current_results, required, marked_complete, user_text, detailed=self._detailed,
                    )
                    if recovered is not None:
                        note("Tool recovery", recovered.voice_outcome or "", failed=False)
                        return recovered
                # These are trusted local reads. A refusal or a failed continuation
                # still stops the turn without replaying any work.
                if bounded_voice or not required or exchanges or exc.category not in (FALLBACK_ERRORS | {"unavailable"}):
                    if (not current_results and advertised & (FILE_TOOLS | INPUT_TOOLS)
                            and exc.category in {"overload", "timeout", "unavailable"}
                            and not isinstance(exc, VoiceDeadlineExceeded)):
                        raise ProviderError(
                            f"{exc} No desktop actions ran.", exc.category,
                            retry_attempts=exc.retry_attempts, retry_after=exc.retry_after,
                        ) from None
                    raise
                self._fill_readings(
                    required, current_results, ToolAuditContext(turn_id, None, None, None, "freshness_check"),
                    calls_remaining,
                )
                return LLMResponse(text="Local system readings")
            if not response.tool_calls:
                if output_request is not None:
                    reply = reading_language(user_text)(
                        "No output setting changed.", "कोई आउटपुट सेटिंग नहीं बदली।", "Koi output setting nahi badli.",
                    )
                    return response.model_copy(update={"text": reply})
                if window_request is not None:
                    reply = reading_language(user_text)(
                        "No window action ran. Try naming the app and action again.",
                        "विंडो पर कोई कार्रवाई नहीं हुई। ऐप और कार्रवाई फिर से बताइए।",
                        "Window par koi action nahi hua. App aur action dobara batayein.",
                    )
                    return response.model_copy(update={"text": reply})
                if open_request is not None:
                    discovery = next((result for result in reversed(current_results)
                                      if result.name == "find_application"), None)
                    data = discovery.value if discovery is not None and isinstance(discovery.value, dict) else {}
                    if discovery is not None and (not discovery.ok or data.get("match_status") != "found"
                                                  or data.get("match_quality") != "exact"):
                        reply = self._clarify_application(discovery, user_text)
                    else:
                        reply = reading_language(user_text)(
                            "No application was launched.", "कोई ऐप नहीं खोला गया।", "Koi app nahi khola gaya.",
                        )
                    return response.model_copy(update={"text": reply})
                if bounded_voice and response.text.strip() == DIRECT_READING_MARKER:
                    raise ProviderError("The provider did not return a usable answer. Try rephrasing.", "invalid_response")
                context = ToolAuditContext(
                    turn_id, response.request_id, response.provider_name, response.model_name, "freshness_check",
                )
                missing = tuple(name for name in required if name not in sampled)
                self._fill_readings(missing, current_results, context, calls_remaining if allow_calls else 0)
                self._file_page = file_page
                return response
            if prepared.narrowed and any(call.name not in advertised for call in response.tool_calls):
                if executor is not None:
                    executor.audit_rejected_plan(response.tool_calls, context=ToolAuditContext(
                        turn_id, response.request_id, response.provider_name, response.model_name,
                    ))
                return LLMResponse(text="The requested tools were outside this turn's selection. Please restate the request.")
            if not allow_calls or len(response.tool_calls) > calls_remaining:
                raise ProviderError("Tool call limit reached. Try a smaller request.")
            if not prepared.allow_clock and any(call.name == "get_local_time" for call in response.tool_calls):
                note("Voice tool request blocked", "Local clock was not requested", failed=True)
                raise ProviderError("The response tried to check the local clock without a time request. Try rephrasing.")
            if executor is None:
                raise ProviderError("Tool execution is unavailable.")
            batch_ids = [call.id for call in response.tool_calls if call.id is not None]
            if len(set(batch_ids)) != len(batch_ids) or call_ids.intersection(batch_ids):
                raise ProviderError("The provider returned duplicate tool call IDs.")
            call_ids.update(batch_ids)
            context = ToolAuditContext(turn_id, response.request_id, response.provider_name, response.model_name)
            structured = any(call.name == DESKTOP_PLAN.name for call in response.tool_calls)
            expanded = ()
            if structured:
                expanded = unpack_plan(response.tool_calls[0], user_text) if len(response.tool_calls) == 1 else ()
                if expanded and prepared.narrowed and any(call.name not in advertised for call in expanded):
                    executor.audit_rejected_plan(expanded, context=context)
                    return LLMResponse(text="The plan included a tool outside this turn's selection. Please restate the request.")
                if expanded:
                    response = response.model_copy(update={"tool_calls": expanded, "provider_state": None})
            if len(response.tool_calls) == 1 and open_request is not None:
                call = response.tool_calls[0]
                if (call.name in {OPEN_APPLICATION.name, "find_application"}
                        and open_request[0] in {"it", "that", "this", "this one", "that one"}
                        and call.arguments.get("query", open_request[0]) == open_request[0]):
                    response = response.model_copy(update={
                        "tool_calls": (call.model_copy(update={"name": "open_file", "arguments": {}}),),
                        "provider_state": None,
                    })
            normalized_calls = []
            for call in response.tool_calls:
                args = call.arguments
                scope = args.get("location")
                if (call.name in {"search_files", "search_folders", "get_recent_files"}
                        and isinstance(scope, str) and scope.casefold() != "drives"
                        and not location_authorized(scope, user_text, single=False)):
                    canonical = scope.casefold()
                    if location_authorized(canonical, user_text, single=False):
                        call = call.model_copy(update={"arguments": {**args, "location": canonical}})
                    elif "scope_folder" not in args and folder_scope_authorized(scope, user_text):
                        call = call.model_copy(update={
                            "arguments": {**args, "location": "personal", "scope_folder": scope},
                        })
                if (call.name in {"open_folder", "list_directory"} and isinstance(scope, str)
                        and scope != scope.casefold()
                        and scope.casefold() in {"desktop", "downloads", "documents", "pictures", "videos", "music", "drives"}
                        and location_authorized(scope.casefold(), user_text, single=True,
                                                allow_drives=call.name == "list_directory")):
                    call = call.model_copy(update={"arguments": {**args, "location": scope.casefold()}})
                normalized_calls.append(call)
            normalized_calls = tuple(normalized_calls)
            if round_index == 0:
                resolved = expand_named_folder_plan(normalized_calls, user_text, advertised)
                if len(resolved) <= calls_remaining:
                    normalized_calls = resolved
            response = response.model_copy(update={"tool_calls": normalized_calls})
            tool_names = {call.name for call in response.tool_calls}
            if file_clarification is not None and monotonic() >= file_clarification[0]:
                file_clarification = None
            authorization_text = user_text
            if window_repeat is not None and round_index == 0 and len(response.tool_calls) == 1:
                call = response.tool_calls[0]
                target = call.arguments.get("target")
                if (call.name == MANAGE_WINDOW.name and call.arguments.get("action") == window_repeat.action
                        and isinstance(target, str) and normalize_name(target) == window_repeat.target):
                    ordinal = f" window {window_repeat.ordinal}" if window_repeat.ordinal is not None else ""
                    authorization_text = f"{window_repeat.action} {window_repeat.target}{ordinal}"
            completing_open = bool(
                round_index == 0 and structured and file_clarification is not None
                and (file_clarification[3] == "target" and tool_names <= FILE_SEARCHES | FILE_OPENS
                     or file_clarification[3] == "selection" and file_page is not None and tool_names <= FILE_OPENS)
            )
            if round_index == 0 and len(response.tool_calls) == 1 and tool_names <= CREATES:
                call = response.tool_calls[0]
                args = call.arguments
                destination = args.get("folder_name") or args.get("location") not in (None, "personal")
                if structured and file_clarification is not None:
                    _, prior, prior_text, missing = file_clarification
                    if call.name == prior.name and missing in {"name", "destination", "extension"}:
                        merged = None
                        if missing == "extension" and set(args) == {"name"} and isinstance(args["name"], str):
                            suffix = args["name"].removeprefix(".")
                            if (re.fullmatch(r"[a-zA-Z0-9]{1,12}", suffix)
                                    and re.search(r"(?<!\w)" + re.escape(suffix) + r"(?!\w)", user_text, re.I)):
                                merged = {**prior.arguments, "name": f"{prior.arguments['name']}.{suffix}"}
                        elif all(prior.arguments[key] == args[key] for key in args.keys() & prior.arguments.keys()):
                            merged = {**prior.arguments, **args}
                        if merged is not None:
                            authorization_text = f"{prior_text}\n{user_text}"
                            if missing == "extension":
                                authorization_text += f"\n{merged['name']}"
                            call = call.model_copy(update={"arguments": merged, "intent_evidence": prior.intent_evidence or prior_text})
                            args = call.arguments
                            destination = args.get("folder_name") or args.get("location") not in (None, "personal")
                            response = response.model_copy(update={"tool_calls": (call,)})
                name = args.get("name")
                extension_missing = (structured and call.name == "create_file" and isinstance(name, str)
                                     and not PureWindowsPath(name).suffix
                                     and not any(f"{quote}{name}{quote}" in user_text for quote in ('"', "'", '`')))
                missing = "name" if not name else "destination" if not destination else "extension" if extension_missing else None
                if missing is not None:
                    probe_args = dict(args)
                    probe_text = authorization_text
                    if not name:
                        probe_args["name"] = "neon-clarification.txt"
                        probe_text += " neon-clarification.txt"
                    if not destination:
                        probe_args["location"] = "desktop"
                        probe_text += " desktop"
                    check = call.model_copy(update={"arguments": probe_args})
                    if (validate_plan(authorization_text, (check,), executor.registry)
                            and validate_file_plan((check,), probe_text, file_page)):
                        self._file_page = file_page
                        expires = file_clarification[0] if authorization_text != user_text else monotonic() + RESULT_LIFETIME
                        supplied = {key: value for key, value in args.items() if value is not None}
                        if not destination and supplied.get("location") == "personal":
                            supplied.pop("location")
                        self._file_clarification = (
                            expires, call.model_copy(update={"arguments": supplied}), authorization_text, missing,
                        )
                        executor.audit_rejected_plan((call,), context=context)
                        question = {
                            "name": "What should I name the folder?" if call.name == "create_folder" else "What filename should I use?",
                            "destination": "Where should I create it?",
                            "extension": "What file extension should I use?",
                        }[missing]
                        return LLMResponse(text=question)
            plan = validate_plan(authorization_text, response.tool_calls, executor.registry, {
                OPEN_APPLICATION.name: OpenApplicationIntent, MANAGE_WINDOW.name: ManageWindowIntent,
                RESTORE_PREVIOUS.name: RestorePreviousIntent,
            }, contextual_output=contextual_output, contextual_window=contextual_window)
            if OBSERVE_SCREEN in tool_names:
                # Never feed observation metadata or pixels back to a model.
                # A direct single-call observation is all that Phase 4A allows.
                calls = response.tool_calls
                if round_index != 0 or structured or len(calls) != 1 or OBSERVE_SCREEN not in advertised:
                    executor.audit_rejected_plan(calls, context=context)
                    result = ToolResult(name=OBSERVE_SCREEN, ok=False, status="permission_denied")
                else:
                    result = self._execute(
                        calls[0], context, current_results, attempted_actions=attempted_actions,
                        check_cancelled=check_cancelled, request_text=user_text, voice_turn=voice_turn,
                    )
                    if result.status == "cancelled" and check_cancelled is not None:
                        check_cancelled()
                displayed, spoken = format_observation(result, user_text)
                return LLMResponse(text=spoken, presentation=displayed, spoken_presentation=spoken)
            if SCREENSHOT_TOOL in tool_names:
                calls = response.tool_calls
                app = screenshot_launch_target(user_text)
                single = len(calls) == 1 and app is None and (not structured or plan is not None)
                compound = (
                    app is not None and structured and plan is not None
                    and tuple(call.name for call in calls) == (OPEN_APPLICATION.name, SCREENSHOT_TOOL)
                    and normalize_name(calls[0].arguments.get("query") or "") == normalize_name(app)
                    and screenshot_matches(ScreenshotArguments.model_validate(calls[1].arguments, strict=True), user_text)
                )
                if (round_index != 0 or not tool_names <= advertised or not (single or compound)):
                    executor.audit_rejected_plan(calls, context=context)
                    displayed, spoken = format_screenshot(
                        ToolResult(name=SCREENSHOT_TOOL, ok=False, status="permission_denied"), user_text,
                    )
                    return LLMResponse(text=displayed, spoken_presentation=spoken)
                turn = InputTurn(None) if compound else None
                token = active_input.set(turn)
                try:
                    if compound:
                        launch_reply = self._open_application(
                            calls[0].intent_evidence, user_text, context, current_results, attempted_actions,
                            check_cancelled=check_cancelled, voice_turn=voice_turn, action_feedback=action_feedback,
                            semantic_intent=True, query=app,
                        )
                        if turn.launched is None:
                            executor.audit_rejected_plan((calls[-1],), context=context)
                            return LLMResponse(text=launch_reply)
                    result = self._execute(
                        calls[-1], context, current_results, attempted_actions=attempted_actions,
                        check_cancelled=check_cancelled, request_text=user_text, voice_turn=voice_turn,
                        semantic_intent=compound,
                    )
                    if result.status == "cancelled" and check_cancelled is not None:
                        check_cancelled()
                finally:
                    active_input.reset(token)
                displayed, spoken = format_screenshot(result, user_text)
                return LLMResponse(text=spoken, presentation=displayed, spoken_presentation=spoken)
            if tool_names & INPUT_TOOLS:
                calls = response.tool_calls
                continuing = bool(writing is not None and monotonic() < writing.expires_at and len(calls) == 1
                                  and calls[0].name == "type_text" and calls[0].arguments.get("text") is not None
                                  and (calls[0].intent_evidence or "").strip() == user_text.strip()
                                  and calls[0].arguments.get("application") in (None, writing.application))
                input_messages = messages
                if continuing:
                    call = calls[0]
                    arguments = {**call.arguments, "application": writing.application}
                    calls = (*writing.prefix, call.model_copy(update={"arguments": arguments}))
                    authorization_text = f"{writing.evidence}\n{user_text}"
                    input_messages = (*messages[:-1], Message(role="user", text=authorization_text))
                    plan = validate_plan(authorization_text, calls, executor.registry, {
                        OPEN_APPLICATION.name: OpenApplicationIntent, MANAGE_WINDOW.name: ManageWindowIntent,
                    })
                if (not structured or plan is None or input_turn is None or round_index != 0
                        or not {call.name for call in calls} <= advertised
                        or not validate_input_plan(calls, input_messages, voice_turn, continuing_writing=continuing)):
                    executor.audit_rejected_plan(response.tool_calls, context=context)
                    return response.model_copy(update={
                        "text": "I couldn't verify a direct, supported input request.",
                        "tool_calls": (), "provider_state": None,
                    })
                last = calls[-1]
                if last.name == "type_text" and last.arguments.get("text") is None:
                    prefix = calls[:-1]
                    if not prefix and names_notepad(last):
                        prefix = (ToolCall(name=MANAGE_WINDOW.name, arguments={"action": "focus", "target": "Notepad"},
                                           intent_evidence=last.intent_evidence),)
                    self._writing_clarification = WritingClarification(
                        prefix, user_text, last.arguments.get("application"), input_turn.initial,
                        monotonic() + WRITING_CLARIFICATION_SECONDS,
                    )
                    return LLMResponse(text=reading_language(user_text)(
                        "What would you like me to write?", "??? ???? ??????", "Main kya likhun?",
                    ))
                if continuing and not writing.prefix:
                    input_turn.initial = writing.target
                outcome = self._run_input_plan(
                    calls, input_turn, authorization_text, context, current_results,
                    attempted_actions, check_cancelled, voice_turn, action_feedback,
                )
                return outcome.model_copy(update={
                    "provider_name": response.provider_name, "model_name": response.model_name,
                    "request_id": response.request_id, "usage": response.usage,
                })
            file_calls = bool(tool_names & FILE_TOOLS)
            if file_calls and plan is not None and not validate_file_plan(
                plan.calls, authorization_text, file_page, completing_open=completing_open,
            ):
                plan = None
            semantic_intent = bool(plan and any(call.name in _MUTATING for call in plan.calls))
            workflow_calls = {OPEN_APPLICATION.name, MANAGE_WINDOW.name}
            legacy_open = (open_request is not None and tool_names == {OPEN_APPLICATION.name}
                           and all(not call.arguments for call in response.tool_calls))
            locally_routed = not structured and (legacy_open or len(response.tool_calls) == 1 and (
                (open_request is not None and tool_names <= {"find_application", "launch_application", OPEN_APPLICATION.name})
                or (window_request is not None and tool_names <= workflow_calls)
                or (output_request is not None and tool_names <= OUTPUT_TOOLS)
            ))
            legacy_continuation = not structured and open_request is not None and tool_names == {"launch_application"}
            if ((structured or file_calls or tool_names & _MUTATING) and not locally_routed
                    and (plan is None or not tool_names <= advertised or round_index > 0 and not legacy_continuation)):
                note("Desktop intent plan", "rejected before dispatch", failed=True)
                executor.audit_rejected_plan(response.tool_calls, context=context)
                if structured and not expanded:
                    self._file_page = file_page
                    return response.model_copy(update={
                        "text": "I couldn't verify the desktop plan, so I skipped its steps. Try stating each step explicitly.",
                        "tool_calls": (), "provider_state": None,
                    })
                if file_calls:
                    self._file_page = file_page
                    return LLMResponse(text="Please specify the file or folder name and the action you want me to take.")
                return response.model_copy(update={
                    "text": reading_language(user_text)(
                        ("I couldn't identify the requested window action and target."
                         if tool_names == {MANAGE_WINDOW.name}
                         else "I couldn't verify that as a direct action request. Please state the action plainly."),
                        "इसे सीधे action अनुरोध के रूप में सत्यापित नहीं कर सकी। कृपया साफ़ तौर पर बताइए।",
                        "Isse direct action request verify nahi kar saki. Action seedhe batayein.",
                    ), "tool_calls": (), "provider_state": None,
                })
            if tool_names == {RESTORE_PREVIOUS.name} and plan is not None and restore_call is not None:
                request_text = user_text
                if contextual_window is not None:
                    request_text = f"restore window {restore_call.arguments['window_id']}"
                self._execute(
                    restore_call, context, current_results, attempted_actions=attempted_actions,
                    check_cancelled=check_cancelled, request_text=request_text, voice_turn=voice_turn, semantic_intent=True,
                )
                return response.model_copy(update={"text": "Restore outcome", "tool_calls": (), "provider_state": None})
            if output_request is not None and not structured and len(response.tool_calls) == 1:
                domain = BRIGHTNESS_TOOLS if output_request.tool in BRIGHTNESS_TOOLS else VOLUME_TOOLS
                compatible = (domain - OUTPUT_WRITES) | {output_request.tool}
                if tool_names <= compatible and output_request.tool in {tool.name for tool in tools}:
                    self._execute(
                        ToolCall(name=output_request.tool, arguments=output_request.arguments),
                        context, current_results, attempted_actions=attempted_actions,
                        check_cancelled=check_cancelled, request_text=user_text, voice_turn=voice_turn,
                        on_authorized=announce_output(output_request.tool),
                    )
                    return response.model_copy(update={"text": "Output control outcome", "tool_calls": (), "provider_state": None})
            workflow_names = {OPEN_APPLICATION.name, MANAGE_WINDOW.name}
            multi_supported = tool_names <= workflow_names | OUTPUT_TOOLS | FILE_TOOLS | WINDOW_PLAN_READS
            if multi_supported and (file_calls or semantic_intent and len(response.tool_calls) > 1):
                return self._run_desktop_plan(
                    executor, response, context, current_results, attempted_actions, user_text, authorization_text,
                    file_page=file_page, file_calls=file_calls, check_cancelled=check_cancelled, voice_turn=voice_turn,
                    semantic_intent=semantic_intent, action_feedback=action_feedback, announce_output=announce_output,
                )
            window_workflow = next((call for call in response.tool_calls if call.name == MANAGE_WINDOW.name), None)
            compatible_window_tools = {"list_open_windows", "list_running_apps", "get_active_window"}
            if window_request is not None:
                compatible_window_tools.add("show_desktop" if window_request.action == "desktop" else
                                            f"{window_request.action}_window")
                if window_request.action == "focus":
                    compatible_window_tools.update(("open_application", "launch_application"))
            local_window = window_request is not None and tool_names <= compatible_window_tools
            if prepared.windows_available and (window_workflow is not None or local_window):
                workflow_args = window_workflow.arguments if window_workflow is not None else {}
                window_text, semantic_window = user_text, False
                if workflow_args:
                    action, target = workflow_args.get("action"), workflow_args.get("target")
                    if semantic_intent and action == "desktop":
                        window_text, semantic_window = "show desktop", True
                    elif semantic_intent and isinstance(action, str) and isinstance(target, str) and mentions(user_text, target):
                        window_text = authorization_text if window_repeat is not None else f"{action} {target}"
                        semantic_window = True
                    else:
                        window_text = ""
                if workflow_args and not window_text:
                    reply = reading_language(user_text)("I couldn't identify the requested window action and target.",
                                                        "विंडो की कार्रवाई सीधे बताइए।",
                                                        "Window action seedhe batayein.")
                else:
                    reply = self._manage_window(
                        window_text, user_text, context, current_results, attempted_actions,
                        check_cancelled=check_cancelled, voice_turn=voice_turn, action_feedback=action_feedback,
                        semantic_intent=semantic_window,
                    )
                return response.model_copy(update={"text": reply, "tool_calls": (), "provider_state": None})
            workflow = next((call for call in response.tool_calls if call.name == OPEN_APPLICATION.name), None)
            local_new_window = (open_request is not None and requested_new_window(user_text)
                                and tool_names <= {"find_application", "launch_application"})
            if prepared.open_available and (workflow is not None or local_new_window):
                query = (workflow.arguments.get("query") if workflow is not None
                         and isinstance(workflow.arguments, dict) else None)
                if open_request is None and (not semantic_intent or not isinstance(query, str)):
                    rejected = ToolResult(
                        name="launch_application", ok=False, status="permission_denied",
                        value={"reason": "request_mismatch"},
                    )
                    reply = format_application_launches((rejected,), user_text)
                else:
                    reply = self._open_application(
                        user_text, user_text, context, current_results, attempted_actions,
                        check_cancelled=check_cancelled, voice_turn=voice_turn, action_feedback=action_feedback,
                        semantic_intent=semantic_intent, query=query,
                    )
                note("Tool continuation", "skipped · local application workflow")
                return response.model_copy(update={"text": reply, "tool_calls": (), "provider_state": None})
            if (semantic_intent and len(response.tool_calls) == 1 and contextual_output and restore_call
                    and tool_names == {f"adjust_{contextual_output}"} and not domain_mentioned(contextual_output, user_text)):
                followup = response.tool_calls[0]
                target = {key: value for key, value in restore_call.arguments.items() if key != "percent"}
                response = response.model_copy(update={"tool_calls": (followup.model_copy(
                    update={"arguments": {**followup.arguments, **target}},
                ),)})
            results, native_complete = self._execute_native_batch(
                response.tool_calls, context, current_results, attempted_actions, sampled,
                user_text=user_text, eligible=eligible, check_cancelled=check_cancelled, voice_turn=voice_turn,
                semantic_intent=semantic_intent, action_feedback=action_feedback,
                announce=announce, announce_output=announce_output,
            )
            if any(result.name == "launch_application" or result.name in WINDOW_TOOLS for result in results):
                note("Tool continuation", "skipped · local application outcome")
                return response.model_copy(update={"text": "Application launch outcome", "tool_calls": (), "provider_state": None})
            if any(result.name in POWER_WRITES for result in results):
                return LLMResponse(text=format_power_outcome(results[-1], user_text))
            if any(result.name in OUTPUT_WRITES for result in results) or all(result.name in OUTPUT_TOOLS for result in results):
                return response.model_copy(update={"text": "Output control outcome", "tool_calls": (), "provider_state": None})
            if voice_turn and any(result.status == "confirmation_required" for result in results):
                return LLMResponse(
                    text=reading_language(user_text)(
                        "Type the action request in the terminal and confirm it there.",
                        "कार्रवाई का अनुरोध टर्मिनल में टाइप करें और वहीं पुष्टि करें।",
                        "Action request terminal mein type karke wahin confirm karein.",
                    ),
                    voice_outcome="Typed confirmation required",
                )
            explicit_complete = native_complete if native_complete is not None else response.text.strip() == DIRECT_READING_MARKER
            covered = bool(required) and set(sampled) == set(required) and len(results) == len(required)
            marked_complete = explicit_complete and covered
            if (
                round_index == 0 and not self._detailed and marked_complete
                and (prepared.direct_reading or bool(eligible))
                and all(
                    (entry := executor.registry.get(result.name)) is not None
                    and entry.permission is PermissionLevel.READ_ONLY and complete_reading(result)
                    for result in results
                )
                and format_spoken_readings(tuple(results), messages[-1].text) is not None
            ):
                note("Tool continuation", "skipped · complete verified readings")
                return response.model_copy(update={"text": "Current system readings", "tool_calls": (), "provider_state": None})
            if recover_tool_results:
                note("Tool continuation gate",
                     f"completion signal={explicit_complete}; reading coverage={covered}; "
                     f"complete values={all(complete_reading(result) for result in results)}")
            exchanges.append(ToolExchange(response=response, results=tuple(results)))
            calls_remaining -= len(results)
        raise ProviderError("Tool call limit reached. Try a smaller request.")

    def _clarify_application(self, found: ToolResult, prompt: str) -> str:
        if found.ok and isinstance(data := found.value, dict):
            is_choice = data.get("match_status") == "category" or (
                data.get("match_status") == "ambiguous" and data.get("match_quality") == "exact"
            )
            candidates = data.get("applications", [])[:3] if is_choice else data.get("suggestions", [])
            if candidates:
                self._application_clarification = ApplicationClarification(
                    tuple(ApplicationChoice(app["app_id"], app["name"], app["kind"], app["source"],
                                            requested_new_window(prompt))
                          for app in candidates),
                    accepts_yes=not is_choice and len(candidates) == 1, expires_at=monotonic() + CLARIFICATION_SECONDS,
                )
        return format_application_resolution(found, prompt)

    def _manage_window(
        self, request_text: str, prompt: str, context: ToolAuditContext, current_results: list[ToolResult],
        attempted_actions: set[tuple[str, str]], *, check_cancelled: Callable[[], None] | None,
        voice_turn: bool, action_feedback: Callable[[str], None] | None, expected_id: str | None = None,
        application_id: str | None = None, semantic_intent: bool = False,
    ) -> str:
        choose = reading_language(prompt)
        request = requested_window(request_text)
        if request is None:
            return choose("Ask me directly for the window action.", "विंडो की कार्रवाई सीधे बताइए।",
                          "Window action seedhe batayein.")
        if request.action == "desktop":
            call = ToolCall(name="show_desktop")
        else:
            with measure("Window discovery"):
                found = self._execute(
                    ToolCall(name="list_open_windows", arguments={
                        "query": None if application_id else request.target, "limit": 12, "application_id": application_id,
                    }),
                    context, current_results, check_cancelled=check_cancelled,
                )
            if check_cancelled is not None:
                check_cancelled()
            if found.status == "unsupported":
                return choose("Windows window discovery is unavailable here.", "यहाँ विंडो खोज उपलब्ध नहीं है।",
                              "Yahan window discovery available nahi hai.")
            data = found.value if isinstance(found.value, dict) else {}
            windows = data.get("windows", [])
            if request.ordinal is not None:
                windows = windows[request.ordinal - 1:request.ordinal]
            if (len(windows) > 1 or application_id and windows) and expected_id is None:
                choices = tuple(WindowChoice(
                    window["window_id"], f"{request.action} window {window['window_id']}" if application_id else
                    f"{request.action} {request.target} window {index}",
                ) for index, window in enumerate(windows[:4], 1))
                self._application_clarification = WindowClarification(choices, monotonic() + CLARIFICATION_SECONDS)
                states = {"normal": choose("normal", "सामान्य", "normal"),
                          "minimized": choose("minimized", "छोटी", "minimized"),
                          "maximized": choose("maximized", "बड़ी", "maximized")}
                foreground = choose("foreground", "सामने", "saamne")
                labels = ", ".join(
                    f"{index} {foreground if window['foreground'] else states[window['state']]}"
                    for index, window in enumerate(windows[:4], 1)
                )
                return choose(f"Which window? {labels}.", f"कौन सी विंडो? {labels}।", f"Kaunsi window? {labels}.")
            if (len(windows) != 1 or data.get("more_windows") and request.ordinal is None
                    or expected_id is not None and windows[0]["window_id"] != expected_id):
                return choose("I couldn't identify the requested window. Find it again.",
                              "सटीक विंडो नहीं मिली। फिर से खोजें।", "Exact window nahi mili. Dobara dhoondhein.")
            call = ToolCall(name=f"{request.action}_window", arguments={"window_id": windows[0]["window_id"]})
        self._execute(
            call, context, current_results, attempted_actions=attempted_actions, check_cancelled=check_cancelled,
            request_text=request_text, voice_turn=voice_turn,
            semantic_intent=semantic_intent,
            on_authorized=(lambda name: action_feedback(window_preview(request.action, name, prompt)))
            if action_feedback is not None else None,
        )
        return "Window action outcome"

    def _open_application(
        self, request: str, prompt: str, context: ToolAuditContext, current_results: list[ToolResult],
        attempted_actions: set[tuple[str, str]], *, check_cancelled: Callable[[], None] | None,
        voice_turn: bool, action_feedback: Callable[[str], None] | None, expected_id: str | None = None,
        semantic_intent: bool = False, query: str | None = None,
    ) -> str:
        parsed = requested_application(request)
        if parsed is not None:
            requested_name, kind, source = parsed
            if query is not None and normalize_name(query) not in application_aliases(requested_name):
                parsed = None
            elif query is None or parsed is not None:
                query = requested_name
        if parsed is None:
            normalized_query = normalize_name(query or "")
            if (not semantic_intent or not normalized_query or requested_terminal(normalized_query)
                    or not mentions(request, query or "")):
                rejected = ToolResult(
                    name="launch_application", ok=False, status="permission_denied",
                    value={"reason": "request_mismatch"},
                )
                return format_application_launches((rejected,), prompt)
            kind = source = None
        with measure("Application discovery"):
            found = self._execute(
                ToolCall(name="find_application", arguments={"query": query, "kind": kind, "source": source}),
                context, current_results, check_cancelled=check_cancelled,
            )
        if check_cancelled is not None:
            check_cancelled()
        data = found.value
        app_id = (data["applications"][0]["app_id"] if found.ok and isinstance(data, dict)
                  and data.get("match_status") == "found" and data.get("match_quality") == "exact" else None)
        if expected_id is not None and app_id != expected_id:
            return reading_language(prompt)(
                "That app match changed. Ask me to open it again.",
                "ऐप का मिलान बदल गया। फिर से खोलने के लिए कहें।",
                "App match badal gaya. Dobara kholne ke liye bolein.",
            )
        if app_id is None:
            return self._clarify_application(found, prompt)
        new_window = requested_new_window(request)
        permission_text = f"open {query}" if semantic_intent and parsed is None and not new_window else request
        result = self._execute(
            ToolCall(name="launch_application", arguments={"app_id": app_id, "new_window": new_window}),
            context, current_results,
            attempted_actions=attempted_actions, check_cancelled=check_cancelled, request_text=permission_text,
            voice_turn=voice_turn, semantic_intent=semantic_intent,
            on_authorized=(lambda name: action_feedback(format_application_opening(name, prompt)))
            if action_feedback is not None else None,
        )
        if (isinstance(result.value, dict) and result.value.get("verification") == "existing_windows_ambiguous"
                and self._executor is not None and self._executor.registry.get("list_open_windows") is not None):
            app_name = result.value["application"]["name"]
            return self._manage_window(
                f"focus {normalize_name(app_name)}", prompt, context, current_results, attempted_actions,
                check_cancelled=check_cancelled, voice_turn=voice_turn, action_feedback=action_feedback,
                application_id=app_id,
            )
        return "Application launch outcome"

    def _fill_readings(
        self, names: tuple[str, ...], results: list[ToolResult], context: ToolAuditContext, budget: int,
    ) -> None:
        for index, name in enumerate(names):
            if self._executor is not None and index < budget:
                self._execute(ToolCall(name=name), context, results)
            else:
                results.append(ToolResult(name=name, ok=False, error="No fresh reading available."))

    def _run_desktop_plan(
        self, executor: ToolExecutor, response: LLMResponse, context: ToolAuditContext, current_results: list[ToolResult],
        attempted_actions: set[tuple[str, str]], user_text: str, authorization_text: str,
        *, file_page: FilePage | None, file_calls: bool, check_cancelled: Callable[[], None] | None,
        voice_turn: bool, semantic_intent: bool, action_feedback: Callable[[str], None] | None,
        announce_output: Callable[[str], Callable[[str], None] | None],
    ) -> LLMResponse:
        def announce_file(_name: str) -> None:
            action_feedback(reading_language(user_text)(
                "Starting the local file operation.",
                "स्थानीय फ़ाइल कार्रवाई शुरू कर रही हूँ।",
                "Local file operation shuru kar rahi hoon.",
            ))

        ordered_calls = list(response.tool_calls)
        app_calls = [call for call in ordered_calls if call.name == OPEN_APPLICATION.name]
        window_calls = [call for call in ordered_calls if call.name == MANAGE_WINDOW.name]
        for app_call in app_calls:
            app_query = app_call.arguments.get("query") if isinstance(app_call.arguments, dict) else None
            app_names = application_aliases(app_query or "")
            for window_call in window_calls:
                target = window_call.arguments.get("target") if isinstance(window_call.arguments, dict) else None
                if (target is not None and normalize_name(target) in app_names
                        and ordered_calls.index(app_call) > ordered_calls.index(window_call)):
                    ordered_calls.remove(app_call)
                    ordered_calls.insert(ordered_calls.index(window_call), app_call)
        failed_launches: set[str] = set()
        window_observations = []
        contextual_file_page = True
        for index, call in enumerate(ordered_calls):
            if check_cancelled is not None:
                check_cancelled()
            if call.name in FILE_TOOLS:
                bound = bind_file_target(call, file_page, contextual=contextual_file_page, text=user_text)
                scope_text = (file_page.request_text
                              if file_page is not None and call.arguments.get("next_page") else authorization_text)
                if bound is None:
                    executor.audit_rejected_plan((call,), context=context)
                    error = "Which file or folder should I use?" if file_page is None or not file_page.count else None
                    result = ToolResult(name=call.name, id=call.id, ok=False, status="invalid_parameters", error=error)
                    current_results.append(result)
                    if call.name in FILE_OPENS:
                        if file_page is not None and file_page.items:
                            self._file_clarification = (file_page.expires_at, call, user_text, "selection")
                        else:
                            self._file_clarification = (monotonic() + RESULT_LIFETIME, call, user_text, "target")
                else:
                    result = self._execute(
                        bound, context, current_results, attempted_actions=attempted_actions,
                        check_cancelled=check_cancelled, request_text=scope_text, voice_turn=voice_turn,
                        semantic_intent=semantic_intent,
                        on_authorized=announce_file if voice_turn and action_feedback
                        and call.name in FILE_CHANGES | FILE_OPENS else None,
                    )
                if result.status == "cancelled" and check_cancelled is not None:
                    check_cancelled()
                if call.name in FILE_SEARCHES or call.name in FILE_CHANGES and result.ok:
                    file_page = FilePage.from_result(result, bound, scope_text) if bound is not None else None
                    contextual_file_page = False
                if call.name in FILE_CHANGES and not result.ok and result.status != "duplicate":
                    if bound is not None and (verified_page := FilePage.from_result(result, bound, scope_text)) is not None:
                        file_page = verified_page
                    if index + 1 < len(ordered_calls):
                        skipped = ordered_calls[index + 1:]
                        executor.audit_rejected_plan(tuple(skipped), context=context)
                        current_results.append(ToolResult(
                            name=call.name, ok=False, error="The remaining plan steps were skipped.",
                        ))
                    break
                if call.name not in FILE_SEARCHES | FILE_CHANGES and (bound is not None and file_page is not None and bound.arguments.get("item_id")
                      and (result.ok or result.status == "unverified")):
                    file_page = replace(file_page, selected_id=bound.arguments["item_id"])
            elif call.name == OPEN_APPLICATION.name:
                query = call.arguments.get("query") if isinstance(call.arguments, dict) else None
                start = len(current_results)
                reply = self._open_application(
                    user_text, user_text, context, current_results, attempted_actions,
                    check_cancelled=check_cancelled, voice_turn=voice_turn,
                    action_feedback=action_feedback, semantic_intent=True, query=query,
                )
                if not any(result.ok and result.name == "launch_application" for result in current_results[start:]):
                    failed_launches.update(application_aliases(query))
                    if not any(result.name == "launch_application" for result in current_results[start:]):
                        current_results.append(ToolResult(name="launch_application", ok=False, error=reply))
            elif call.name == MANAGE_WINDOW.name:
                action, target = call.arguments["action"], call.arguments.get("target") or ""
                name = "show_desktop" if action == "desktop" else f"{action}_window"
                if normalize_name(target) in failed_launches:
                    current_results.append(ToolResult(
                        name=name, ok=False, error="Skipped because the application could not be opened.",
                    ))
                    continue
                start = len(current_results)
                reply = self._manage_window(
                    "show desktop" if action == "desktop" else f"{action} {target}",
                    user_text, context, current_results, attempted_actions,
                    check_cancelled=check_cancelled, voice_turn=voice_turn,
                    action_feedback=action_feedback, semantic_intent=True,
                )
                if not any(result.name == name for result in current_results[start:]):
                    current_results.append(ToolResult(name=name, ok=False, error=reply))
            else:
                result = self._execute(
                    call, context, current_results, attempted_actions=attempted_actions,
                    check_cancelled=check_cancelled, request_text=user_text, voice_turn=voice_turn,
                    semantic_intent=True,
                    on_authorized=announce_output(call.name) if call.name in OUTPUT_WRITES else None,
                )
                if call.name in WINDOW_PLAN_READS:
                    window_observations.append(result)
        if file_calls:
            self._file_page = file_page
        note("Tool continuation", "skipped · validated local action plan")
        return response.model_copy(update={
            "text": "Desktop action plan outcome", "tool_calls": (), "provider_state": None,
            "presentation": format_window_observations(window_observations, user_text),
        })

    def _run_input_plan(
        self, calls, turn, user_text, context, results, attempted_actions,
        check_cancelled, voice_turn, action_feedback,
    ) -> LLMResponse:
        if (calls[0].name == "type_text" and names_notepad(calls[0])
                and (turn.initial is None or turn.initial.kind != "editor")):
            focus = ToolCall(name=MANAGE_WINDOW.name, arguments={"action": "focus", "target": "Notepad"})
            calls = (focus, *calls)
        token = active_input.set(turn)
        skipped = False
        start = len(results)
        launch_issue = ""
        try:
            for index, call in enumerate(calls):
                if call.name in {OPEN_APPLICATION.name, MANAGE_WINDOW.name}:
                    if call.name == OPEN_APPLICATION.name:
                        reply = self._open_application(
                            user_text, user_text, context, results, attempted_actions,
                            check_cancelled=check_cancelled, voice_turn=voice_turn,
                            action_feedback=action_feedback, semantic_intent=True, query=call.arguments["query"],
                        )
                    else:
                        reply = self._manage_window(
                            f"focus {call.arguments['target']}", user_text, context, results, attempted_actions,
                            check_cancelled=check_cancelled, voice_turn=voice_turn,
                            action_feedback=action_feedback, semantic_intent=True,
                        )
                    ok = turn.after_launch and turn.launched is not None
                    if not ok:
                        launch_issue = (
                            "Input stopped because the application's foreground window could not be verified."
                            if any(r.name in {"focus_window", "launch_application"} for r in results[start:]) else reply
                        )
                else:
                    result = self._execute(
                        call, context, results, attempted_actions=attempted_actions,
                        check_cancelled=check_cancelled, request_text=user_text, voice_turn=voice_turn,
                        semantic_intent=True,
                        on_authorized=(lambda _: action_feedback(reading_language(user_text)(
                            "Sending input to Windows.", "Windows को इनपुट भेज रही हूँ।",
                            "Windows ko input bhej rahi hoon.",
                        ))) if voice_turn and action_feedback and call.name not in INPUT_READS | {"read_clipboard"} else None,
                    )
                    ok = result.ok
                if not ok:
                    pending = calls[index + 1:]
                    if pending:
                        self._executor.audit_rejected_plan(pending, context=context)
                        skipped = True
                    break
            displayed, spoken = format_input_outcomes(results[start:], turn.clipboard_text)
            if launch_issue:
                displayed = spoken = launch_issue
            if skipped:
                line = "The remaining input steps were skipped."
                displayed = "\n".join(filter(None, (displayed, line)))
                spoken = " ".join(filter(None, (spoken, line)))
            if not any(result.name in INPUT_TOOLS for result in results[start:]):
                results.append(ToolResult(name=calls[-1].name, ok=False, error=displayed))
            return LLMResponse(
                text="Local input result.", presentation=displayed, spoken_presentation=spoken,
                voice_outcome="Partially completed" if any(r.ok for r in results[start:]) and
                (skipped or any(not r.ok for r in results[start:])) else None,
            )
        finally:
            turn.clipboard_text = None
            active_input.reset(token)

    def _execute_native_batch(
        self, calls: tuple[ToolCall, ...], context: ToolAuditContext,
        current_results: list[ToolResult], attempted_actions: set[tuple[str, str]], sampled: dict[str, ToolResult],
        *, user_text: str, eligible: set[str], check_cancelled: Callable[[], None] | None, voice_turn: bool,
        semantic_intent: bool, action_feedback: Callable[[str], None] | None, announce: Callable[[str], None],
        announce_output: Callable[[str], Callable[[str], None] | None],
    ) -> tuple[list[ToolResult], bool | None]:
        results = []
        native_marks = []
        native_hint_supplied = False
        for call in calls:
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
                preview = announce if call.name == "launch_application" else None
                if (action := WINDOW_TOOLS.get(call.name)) is not None and action_feedback is not None:
                    preview = lambda name: action_feedback(window_preview(action, name, user_text))
                if call.name in OUTPUT_WRITES:
                    preview = announce_output(call.name)
                result = self._execute(call, context, current_results, attempted_actions=attempted_actions,
                                       check_cancelled=check_cancelled, request_text=user_text,
                                       voice_turn=voice_turn, on_authorized=preview if action_feedback else None,
                                       semantic_intent=semantic_intent)
                if sensor:
                    sampled[call.name] = result
            results.append(result)
            if result.status == "cancelled" and check_cancelled is not None:
                check_cancelled()
        return results, all(native_marks) if native_hint_supplied else None

    def _execute(
        self, call: ToolCall, context: ToolAuditContext, current_results: list[ToolResult],
        *, attempted_actions: set[tuple[str, str]] | None = None,
        check_cancelled: Callable[[], None] | None = None,
        request_text: str | None = None, voice_turn: bool = False,
        on_authorized: Callable[[str], None] | None = None,
        semantic_intent: bool = False,
    ) -> ToolResult:
        assert self._executor is not None
        try:
            result = self._executor.execute(call, context=context, attempted_actions=attempted_actions,
                                            check_cancelled=check_cancelled, request_text=request_text,
                                            voice_turn=voice_turn, on_authorized=on_authorized,
                                            semantic_intent=semantic_intent)
        except ToolAuditError as exc:
            current_results.append(exc.result)
            raise
        current_results.append(result)
        return result
