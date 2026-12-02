"""Prepare desktop tool declarations and capability-specific requests for a turn."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from neon.core.agent_response import DIRECT_READING_FIELDS
from neon.core.prompts import DIRECT_READING_HINT, DIRECT_READING_HINT_STYLE, DIRECT_READING_STYLE, tool_instructions
from neon.desktop.filesystem.discovery import FILE_TOOLS
from neon.desktop.filesystem.workflow import FilePage, file_instruction
from neon.desktop.input.controls import INPUT_TOOLS, InputTurn, WritingClarification
from neon.desktop.intents import DesktopPlan, RestorePreviousIntent, _MUTATING
from neon.desktop.output.controls import BRIGHTNESS_TOOLS, VOLUME_TOOLS
from neon.desktop.windows.service import WindowRequest
from neon.intent.router import IntentRouter
from neon.intent.selection import MANAGE_WINDOW_DEPENDENCIES, OPEN_APPLICATION_DEPENDENCIES, select_tools
from neon.llm.base import LLMProvider, LLMRequest, LLMResponse, Message, ToolCall, ToolDefinition, ToolExchange
from neon.llm.provider_diagnostics import json_size
from neon.llm.request_budget import cancel_provider_request
from neon.llm.voice_budget import voice_budget
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolExecutor
from neon.tools.reading_intent import simple_turn_tools
from neon.utils.timing import measure, note


class OpenApplicationIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str | None = Field(default=None, min_length=1, max_length=100,
                              description="Exact application name in the current user's request, when needed for semantic interpretation.")


OPEN_APPLICATION = ToolDefinition(
    name="open_application",
    description="Resolve and open the app named in the current user's direct request. Supply query only as an exact name the user said. "
                "NEON performs exact discovery and authorization locally. Use this for application launches.",
    parameters=OpenApplicationIntent.model_json_schema(),
)


class ManageWindowIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["focus", "minimize", "maximize", "restore", "close", "desktop"] | None = None
    target: str | None = Field(default=None, min_length=1, max_length=100,
                               description="Exact application or window name in the current user's request.")


MANAGE_WINDOW = ToolDefinition(
    name="manage_window",
    description="Perform a directly requested window action or show the desktop. NEON resolves the target locally.",
    parameters=ManageWindowIntent.model_json_schema(),
)
RESTORE_PREVIOUS = ToolDefinition(
    name="restore_previous",
    description="On a direct contextual request, restore the single recent output level or restore the recent window to normal.",
    parameters=RestorePreviousIntent.model_json_schema(),
)
DESKTOP_PLAN = ToolDefinition(
    name="desktop_plan",
    description="An ordered plan of directly requested desktop actions and local file discovery steps. For each action supply its exposed tool "
                "name, arguments, and an exact span of the current user turn as evidence. Use open_application and "
                "manage_window for apps and windows. Resolve unambiguous pronouns to their named targets.",
    parameters=DesktopPlan.model_json_schema(),
)


@dataclass(frozen=True)
class PreparedTools:
    definitions: tuple[ToolDefinition, ...]
    instruction: str
    advertised: set[str]
    workload: Literal["conversation", "read_only", "desktop"] | None
    narrowed: bool
    allow_clock: bool
    open_available: bool
    windows_available: bool
    input_turn: InputTurn | None
    eligible: set[str]
    direct_reading: bool


def prepare_tools(
    executor: ToolExecutor | None, intent: IntentRouter | None, prompt: str, turn_id: str,
    required: tuple[str, ...], instruction: str, *, voice_turn: bool, streaming: bool,
    bounded_voice: bool, recover_tool_results: bool, detailed: bool, preserve_history: bool,
    contextual_output: str | None, contextual_window: str | None, restore_call: ToolCall | None,
    file_page: FilePage | None, file_clarification: tuple[float, ToolCall, str, str] | None,
    writing: WritingClarification | None, window_repeat: WindowRequest | None,
    routing_candidates: list[frozenset[str]] | None,
) -> PreparedTools:
    with measure("Tool schema construction"):
        tools = executor.registry.definitions() if executor and not streaming else ()
        available = {tool.name for tool in tools}
        open_available = OPEN_APPLICATION_DEPENDENCIES <= available
        if open_available:
            tools = (*tools, OPEN_APPLICATION)
        windows_available = MANAGE_WINDOW_DEPENDENCIES <= available
        if windows_available:
            tools = (*tools, MANAGE_WINDOW)
        if open_available or windows_available or available & _MUTATING:
            tools = (*tools, DESKTOP_PLAN)
        if restore_call is not None and restore_call.name in available:
            tools = (*tools, RESTORE_PREVIOUS)
        allow_clock = not voice_turn or "get_local_time" in required
        if not allow_clock:
            tools = tuple(tool for tool in tools if tool.name != "get_local_time")
    restricted = None
    if (tools and not voice_turn and not preserve_history
            and all(state is None for state in (file_page, file_clarification, writing, restore_call,
                                                 contextual_output, contextual_window, window_repeat))):
        names = simple_turn_tools(prompt)
        if names is not None:
            selected = tuple(tool for tool in tools if tool.name in names
                             and executor.registry.get(tool.name).permission is PermissionLevel.READ_ONLY)
            if len(selected) == len(names) and set(required) <= set(names):
                restricted = selected
    workload = None
    narrowed = restricted is not None
    if executor is not None and not streaming and intent is not None and intent.mode != "off":
        context_groups = set()
        pending_groups = set()
        if file_page is not None or file_clarification is not None:
            context_groups.update({"file_discovery", "file_management"})
        if file_clarification is not None:
            pending_groups.update(context_groups)
        if writing is not None:
            context_groups.add("writing")
            pending_groups.add("writing")
        if contextual_output is not None:
            context_groups.add("audio" if contextual_output == "volume" else "brightness")
        if contextual_window is not None:
            context_groups.add("windows")
        with measure("Intent router"):
            decision = intent.route(prompt, context_groups)
            candidate = select_tools(
                tools, executor.registry, decision, required=required, context=pending_groups,
                restore_name=restore_call.name if restore_call else None,
            )
        if not decision.uncertain:
            workload = ("conversation" if decision.reason == "conversation" else
                        "read_only" if decision.groups == {"system"} else "desktop")
        if restricted is None and intent.mode == "active" and not decision.uncertain:
            restricted = candidate
            narrowed = True
        measurements = {}
        if intent.measure_payload:
            measurements = {
                "full_declarations_bytes": json_size([tool.model_dump(mode="json") for tool in tools]),
                "proposed_declarations_bytes": json_size([tool.model_dump(mode="json") for tool in candidate]),
            }
        intent.record(decision, turn_id, len(tools), len(candidate),
                      len(restricted) if narrowed else len(tools),
                      **measurements)
        if routing_candidates is not None and intent.observer is not None:
            routing_candidates.append(frozenset(tool.name for tool in candidate))
    if restricted is not None:
        if not restricted:
            workload = "conversation"
        elif all((entry := executor.registry.get(tool.name)) and entry.permission is PermissionLevel.READ_ONLY
                 for tool in restricted):
            workload = "read_only"
        tools = restricted
        open_available = any(tool.name == "open_application" for tool in tools)
        windows_available = any(tool.name == "manage_window" for tool in tools)
    advertised = {tool.name for tool in tools}
    input_turn = InputTurn.capture() if advertised & INPUT_TOOLS else None
    with measure("Capability prompt construction"):
        instruction += tool_instructions(advertised)
        if (contextual_output == "volume" and advertised & VOLUME_TOOLS
                or contextual_output == "brightness" and advertised & BRIGHTNESS_TOOLS):
            instruction += f"\nThe previous verified output target was {contextual_output}."
        if RESTORE_PREVIOUS.name in advertised:
            instruction += "\nUse restore_previous only on a direct request to restore the single verified prior target."
        if window_repeat is not None and MANAGE_WINDOW.name in advertised:
            instruction += f"\nThe previous verified window action was {window_repeat.action}."
        if writing is not None and input_turn is not None:
            instruction += (
                "\nA prior writing request awaits content. For a reply supplying content or a brief, use one desktop_plan "
                "type_text step and give the complete reply as exact evidence. NEON retains the target. Handle unrelated turns normally."
            )
        if advertised & FILE_TOOLS:
            instruction += file_instruction(file_page)
            if file_clarification is not None:
                prior = file_clarification[1]
                missing = file_clarification[3]
                field = {"extension": "name (the extension alone)", "selection": "selection"}.get(missing, missing)
                if missing == "target":
                    instruction += (" A local opening request is awaiting the target. If supplied, use desktop_plan to search "
                                    "for that name and open a unique match with exact current-turn evidence.")
                else:
                    instruction += (f" A local {prior.name} request awaits {missing}. If supplied, use {prior.name} "
                                    f"in desktop_plan with {field} and exact current-turn evidence.")
        eligible = {
            tool.name for tool in tools if tool.name in DIRECT_READING_FIELDS
            and executor.registry.get(tool.name).permission is PermissionLevel.READ_ONLY
            and not tool.parameters.get("properties")
        } if executor and recover_tool_results and bounded_voice else set()
        direct_reading = voice_turn and bounded_voice and not detailed and bool(required) and advertised.issuperset(required)
        if direct_reading:
            instruction += DIRECT_READING_STYLE
        if eligible:
            instruction += DIRECT_READING_HINT_STYLE
            tools = tuple(tool.model_copy(update={"parameters": {
                **tool.parameters, "properties": {DIRECT_READING_HINT: {"type": "boolean",
                    "description": "True only when verified readings alone fully answer the request."}},
            }}) if tool.name in eligible else tool for tool in tools)
    return PreparedTools(
        definitions=tools, instruction=instruction, advertised=advertised, workload=workload,
        narrowed=narrowed, allow_clock=allow_clock, open_available=open_available,
        windows_available=windows_available, input_turn=input_turn, eligible=eligible, direct_reading=direct_reading,
    )


def build_model_request(
    prepared: PreparedTools, messages: tuple[Message, ...], exchanges: list[ToolExchange],
    turn_id: str, *, allow_calls: bool, compact_tool_results: bool,
) -> LLMRequest:
    with measure("Model request preparation"):
        return LLMRequest(
            messages=messages, system_instruction=prepared.instruction,
            tools=tuple(tool.model_copy(deep=True) for tool in prepared.definitions), workload_hint=prepared.workload,
            tool_exchanges=tuple(exchanges), allow_tool_calls=allow_calls, turn_id=turn_id,
            compact_tool_results=compact_tool_results,
        )


def generate_round(
    provider: LLMProvider, request: LLMRequest, round_index: int, *, bounded_voice: bool,
    text_stream: Callable[[str], None] | None, check_cancelled: Callable[[], None] | None,
) -> LLMResponse:
    stage = "Provider continuation" if request.tool_exchanges else "Provider initial response"
    with measure("Agent model round", f"Round {round_index + 1}"), measure(stage):
        budget = voice_budget.get() if bounded_voice else None
        if budget is not None:
            budget.check()
        cancellation = cancel_provider_request.set(check_cancelled)
        try:
            if text_stream is not None and callable(stream := getattr(provider, "generate_stream", None)):
                response = stream(request, text_stream)
            else:
                response = provider.generate(request)
        finally:
            cancel_provider_request.reset(cancellation)
        if check_cancelled is not None:
            check_cancelled()
        if budget is not None:
            budget.check()
    note("Model result", f"Round {round_index + 1}: {len(response.tool_calls)} tool calls")
    if response.usage is not None:
        usage = ", ".join(f"{key}={value}" for key, value in response.usage.model_dump(exclude_none=True).items())
        if usage:
            note("Provider token usage", usage)
    return response
