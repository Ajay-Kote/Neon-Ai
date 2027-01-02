"""Present local outcomes and recover verified readings."""

from neon.desktop.applications.feedback import format_application_launches
from neon.desktop.filesystem.workflow import format_file_outcomes
from neon.desktop.input.controls import INPUT_READS, INPUT_TOOLS
from neon.desktop.intents import _MUTATING
from neon.desktop.output.feedback import format_output_outcomes
from neon.desktop.screenshots import SCREENSHOT_TOOL
from neon.vision.observation import OBSERVE_SCREEN
from neon.desktop.windows.feedback import format_window_outcomes
from neon.llm.base import LLMResponse, Message, ToolResult
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolExecutor
from neon.tools.monitoring import MONITORING_TOOLS
from neon.tools.reading_intent import READING_TOOLS
from neon.tools.readings import format_readings, format_spoken_readings, reading_language

DIRECT_READING_FIELDS = {
    "get_battery_status": {"percent", "charging", "ac_connected"},
    "get_memory_usage": {"percent", "used_bytes", "total_bytes", "available_bytes"},
    "get_cpu_usage": {"percent", "logical_cores"},
    "get_local_time": {"local_time"},
}


def complete_reading(result: ToolResult) -> bool:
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


def action_outcome(result: ToolResult) -> str:
    data = result.value if isinstance(result.value, dict) else {}
    if not result.ok and data.get("changed"):
        return "Partially completed"
    if result.status == "unverified" or data.get("verification") == "input_dispatched" or data.get("status") == "accepted":
        return "Dispatched or attempted, unverified"
    if result.ok:
        return "Verified"
    return {
        "confirmation_required": "Typed confirmation required",
        "permission_denied": "Blocked",
        "unsupported": "Unsupported",
        "cancelled": "Cancelled",
    }.get(result.status, "Failed")


def action_results(results: tuple[ToolResult, ...]) -> tuple[ToolResult, ...]:
    return tuple(result for result in results if result.status != "duplicate"
                 and result.name in (_MUTATING | (INPUT_TOOLS - INPUT_READS - {"read_clipboard"}) | {SCREENSHOT_TOOL}))


def present_turn(
    response: LLMResponse, message: Message, current_results: list[ToolResult], readings: dict[str, ToolResult],
    *, voice_turn: bool, detailed: bool, window_clarification: bool, file_clarification: bool,
    writing_clarification: bool,
) -> tuple[LLMResponse, Message, Message]:
    text = message.text
    results = tuple(result for result in current_results if result.name not in READING_TOOLS)
    screenshot_result = any(result.name == SCREENSHOT_TOOL for result in results)
    presentation = format_readings((*readings.values(), *results), text, detailed=detailed)
    launches = format_application_launches(results, text)
    if window_clarification and any(
        result.name == "launch_application" and isinstance(result.value, dict)
        and result.value.get("verification") == "existing_windows_ambiguous" for result in results
    ):
        launches = None
    windows = format_window_outcomes(results, text)
    output = format_output_outcomes(results, text)
    files = format_file_outcomes(results, text)
    input_results = any(result.name in INPUT_TOOLS for result in results)
    if input_results:
        activation = launches or windows
        if activation is not None:
            response = response.model_copy(update={
                "presentation": "\n".join((activation, response.user_text)),
                "spoken_presentation": " ".join((activation, response.spoken_presentation or "")),
            })
    elif files is not None:
        displayed, spoken = files
        other = [part for part in (launches, windows, output, presentation) if part]
        mute_state = next((result.value["muted"] for result in reversed(results)
                           if result.ok and result.name in {"mute_audio", "unmute_audio"}
                           and isinstance(result.value, dict) and "muted" in result.value), False)
        response = response.model_copy(update={
            "presentation": "\n".join((displayed, *other)),
            "spoken_presentation": "" if mute_state else " ".join((spoken, *other)),
            "voice_outcome": "Partially completed" if any(result.ok for result in results)
            and any(not result.ok for result in results) else response.voice_outcome,
        })
    elif launches is not None or windows is not None or output is not None:
        mutations = tuple(result for result in results if result.name in _MUTATING and result.status != "duplicate")
        if len(mutations) > 1:
            observed = [
                format_application_launches((result,), text) or format_window_outcomes((result,), text)
                or format_output_outcomes((result,), text)
                for result in results
            ]
        else:
            observed = [launches, windows, output]
        combined = "\n".join(item for item in (*observed, presentation, response.presentation) if item)
        spoken = (" ".join(item for item in (*observed, presentation, response.spoken_presentation) if item)
                  if screenshot_result else combined)
        mute_state = next((result.value["muted"] for result in reversed(results)
                           if result.ok and result.name in {"mute_audio", "unmute_audio"}
                           and isinstance(result.value, dict) and "muted" in result.value), False)
        response = response.model_copy(update={
            "presentation": combined, "spoken_presentation": "" if mute_state else spoken,
            "voice_outcome": "Partially completed" if any(result.ok for result in mutations)
            and any(not result.ok for result in mutations) else response.voice_outcome,
        })
    elif (presentation is not None and response.voice_outcome is None
          and not any(result.name in MONITORING_TOOLS for result in results)):
        response = response.model_copy(update={"presentation": presentation})
        if voice_turn and not results:
            response = response.model_copy(update={"spoken_presentation": format_spoken_readings(
                tuple(readings.values()), text,
            )})
    history_user = (message if files is None and not file_clarification
                    else Message(role="user", text="[Local file request omitted.]"))
    history_reply = response.user_text if files is None else "[Local file results omitted.]"
    if any(result.name == OBSERVE_SCREEN for result in results):
        history_user = Message(role="user", text="[Local screen observation request omitted.]")
        history_reply = "[Local screen observation result omitted.]"
    if screenshot_result:
        history_reply = "[Local screenshot result omitted.]"
    if input_results or writing_clarification:
        history_user = Message(role="user", text="[Local input request omitted.]")
        history_reply = "[Local input result omitted.]"
    if voice_turn and response.voice_outcome is None:
        outcomes = {action_outcome(result) for result in action_results(results)}
        if outcomes:
            outcome = next(iter(outcomes)) if len(outcomes) == 1 else (
                "Partially completed" if "Verified" in outcomes else "Multiple action outcomes"
            )
            response = response.model_copy(update={"voice_outcome": outcome})
    return response, history_user, Message(role="assistant", text=history_reply, sensor_snapshot=bool(readings))


def recover_readings(
    executor: ToolExecutor | None, results: list[ToolResult], required: tuple[str, ...],
    marked_complete: bool, prompt: str, *, detailed: bool,
) -> LLMResponse | None:
    assert executor is not None
    verified = tuple(
        result for result in results if result.ok and result.name in READING_TOOLS
        and isinstance(result.value, dict)
        and (tool := executor.registry.get(result.name)) is not None
        and tool.permission is PermissionLevel.READ_ONLY
        and format_spoken_readings((result,), "") is not None
    )
    if not verified:
        return None
    complete = (
        marked_complete and len(verified) == len(results)
        and set(required) == {result.name for result in verified}
        and all(complete_reading(result) for result in verified)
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
    readings = format_readings(verified, prompt, detailed=detailed)
    spoken = format_spoken_readings(verified, prompt) or readings
    return LLMResponse(
        text=f"{heading}\n{readings}", spoken_presentation=f"{heading} {spoken}",
        voice_outcome="Recovered" if complete else "Partially completed",
    )
