"""Bounded input tools and a per-turn foreground and clipboard boundary."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from time import monotonic, sleep
from typing import Literal
import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field

from neon.utils.timing import note
from neon.desktop.input.native import NativeInput, Target, blocked, keyboard, mouse
from neon.desktop.windows.native import WindowUnavailable
from neon.llm.base import ToolCall
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolExecutionCancelled, ToolUnsupported, check_tool_cancellation
from neon.tools.registry import ToolRegistry

KEYS = {
    "enter": 0x0D, "backspace": 0x08, "space": 0x20, "home": 0x24, "end": 0x23,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "delete": 0x2E,
    "add": 0x6B, "subtract": 0x6D, "multiply": 0x6A, "divide": 0x6F,
    "decimal": 0x6E, "equals": 0x0D,
    **{str(digit): 0x30 + digit for digit in range(10)},
}
CALCULATOR_KEYS = frozenset("0123456789") | {
    "add", "subtract", "multiply", "divide", "decimal", "enter", "equals", "backspace",
}
SHORTCUTS = {"select_all": 0x41, "copy": 0x43, "paste": 0x56}
POINTER_TOOLS = {"move_cursor", "click_mouse", "scroll_mouse", "drag_mouse"}
KEYBOARD_TOOLS = {"type_text", "press_key", "keyboard_shortcut", "enter_calculation"}
CLIPBOARD_TOOLS = {"read_clipboard", "set_clipboard", "clear_clipboard"}
TARGETED_TOOLS = POINTER_TOOLS | KEYBOARD_TOOLS
INPUT_READS = {"get_cursor_position", "get_screen_dimensions", "read_clipboard"}
INPUT_TOOLS = TARGETED_TOOLS | CLIPBOARD_TOOLS | INPUT_READS
MAX_CLIPBOARD_DISPLAY = 4000
EDITOR_READY_SECONDS = 1.0
WRITING_CLARIFICATION_SECONDS = 60


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetArguments(Empty):
    application: Literal["notepad", "calculator"] | None = Field(
        default=None, description="Specify the intended app when named or opened in the current plan."
    )


class Point(TargetArguments):
    x: int = Field(ge=-100000, le=100000)
    y: int = Field(ge=-100000, le=100000)


class Click(TargetArguments):
    button: Literal["left", "right", "double"] = "left"
    x: int | None = Field(default=None, ge=-100000, le=100000)
    y: int | None = Field(default=None, ge=-100000, le=100000)


class Scroll(TargetArguments):
    direction: Literal["up", "down", "left", "right"]
    steps: int = Field(default=1, ge=1, le=10)


class Drag(Point):
    end_x: int = Field(ge=-100000, le=100000)
    end_y: int = Field(ge=-100000, le=100000)


class TypeText(TargetArguments):
    text: str | None = Field(default=None, min_length=1, max_length=2400,
                             description="Exact text to insert, or omit it when the user's writing request needs clarification.")
    source: Literal["literal", "generated"] = "literal"
    brief: str | None = Field(default=None, min_length=1, max_length=180,
                              description="For generated writing, the exact topic or requested document from the user.")


class KeyPress(TargetArguments):
    key: Literal[
        "enter", "backspace", "space", "home", "end", "left", "up", "right", "down", "delete",
        "add", "subtract", "multiply", "divide", "decimal", "equals",
        "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    ]
    count: int = Field(default=1, ge=1, le=10)


class Calculation(TargetArguments):
    expression: str = Field(min_length=1, max_length=40, pattern=r"^[0-9.+*/=-]+$")


class Shortcut(TargetArguments):
    shortcut: Literal["select_all", "copy", "paste"]


class ClipboardText(Empty):
    text: str = Field(min_length=1, max_length=4000)


@dataclass
class InputTurn:
    backend: NativeInput | None
    initial: Target | None = None
    launched: tuple | None = None
    after_launch: bool = False
    clipboard_text: str | None = None

    @classmethod
    def capture(cls):
        try:
            backend = NativeInput()
        except (WindowUnavailable, ImportError, AttributeError, OSError):
            return cls(None)
        turn = cls(backend)
        try:
            if backend.available():
                turn.initial = backend.foreground()
        except (ToolActionError, OSError, *backend.probe_errors):
            pass
        return turn

    def bind_launch(self, identity):
        self.after_launch = True
        self.launched = identity
        self.initial = None

    def ready_target(self):
        backend = self.backend
        if not self.after_launch or self.initial is not None or self.launched is None:
            return backend.foreground()
        deadline = monotonic() + EDITOR_READY_SECONDS
        while True:
            _checkpoint(backend)
            if backend.foreground_handle() != self.launched[0]:
                raise blocked()
            try:
                candidate = backend.foreground()
            except (ToolActionError, *backend.probe_errors):
                if monotonic() >= deadline:
                    raise
                _wait(backend, 0.025)
            else:
                if candidate.identity != self.launched:
                    raise blocked()
                self.initial = candidate
                return candidate


@dataclass(frozen=True)
class WritingClarification:
    prefix: tuple[ToolCall, ...]
    evidence: str
    application: str | None
    target: Target | None
    expires_at: float


def writing_scope(call):
    evidence = call.intent_evidence or ""
    value = call.arguments.get("text")
    if isinstance(value, str) and call.arguments.get("source", "literal") == "literal":
        start = evidence.rfind(value)
        if start >= 0:
            evidence = evidence[:start] + " " + evidence[start + len(value):]
    return evidence


def names_notepad(call):
    return (call.name == "type_text" and call.arguments.get("application") == "notepad"
            and bool(re.search(r"(?<![A-Za-z])notepad(?![A-Za-z])", writing_scope(call), re.I)))


active_input: ContextVar[InputTurn | None] = ContextVar("active_input", default=None)


def note_launched_window(identity):
    if (turn := active_input.get()) is not None:
        turn.bind_launch(identity)


def _checkpoint(backend):
    check_tool_cancellation()
    backend.emergency()
    if not backend.available():
        raise ToolUnsupported("Input requires an active Windows desktop.")


def _target(turn, application):
    backend = turn.backend
    _checkpoint(backend)
    target = turn.ready_target()
    if application and target.kind != {"notepad": "editor", "calculator": "calculator"}[application]:
        note("Input target", "requested application mismatch", failed=True)
        raise blocked()
    if target != turn.initial:
        note("Input target", "foreground or focused control changed", failed=True)
        raise blocked()
    if not backend.modifiers_clear():
        note("Input target", "modifier key held", failed=True)
        raise blocked()
    return target


def _point(backend, turn, application, point):
    if not any(left <= point[0] < right and top <= point[1] < bottom
               for (left, top, right, bottom), _ in backend.monitors()):
        raise ToolActionError("Coordinates must be inside a connected monitor.", status="invalid_parameters")
    backend.verify_point_target(_target(turn, application), point)


def _key_pair(vk=0, scan=0, flags=0):
    return [keyboard(vk, scan, flags), keyboard(vk, scan, flags | 2)]


def _dispatch(backend, events, releases):
    accepted = None
    try:
        accepted = backend.send(events)
    finally:
        if accepted != len(events) and releases:
            backend.send(releases)
    if accepted != len(events):
        note("Keyboard or mouse dispatch", f"{accepted} of {len(events)} events accepted", failed=True)
        raise ToolActionError("Windows accepted only part of the input or rejected it.", status="failed",
                              details={"requested_events": len(events), "accepted_events": accepted})


def _wait(backend, seconds):
    deadline = monotonic() + seconds
    while (remaining := deadline - monotonic()) > 0:
        check_tool_cancellation()
        backend.emergency()
        sleep(min(remaining, 0.015))


@contextmanager
def _after_dispatch(dispatched=True):
    try:
        yield
    except ToolExecutionCancelled as exc:
        if not dispatched:
            raise
        raise ToolActionError(
            "Further input or verification was cancelled. Windows already received input. Check the application.",
            status="unverified", details={"reason": "cancelled_after_dispatch"},
        ) from exc


def cursor_position(backend):
    with backend.physical_pixels():
        x, y = backend.cursor()
    return {"x": x, "y": y, "units": "physical_pixels"}


def screen_dimensions(backend):
    with backend.physical_pixels():
        monitors = backend.monitors()
    if not monitors:
        raise ToolUnsupported("Windows did not report any connected monitors.")
    return {"monitors": [
        {"left": l, "top": t, "right": r, "bottom": b, "width": r - l, "height": b - t, "primary": primary}
        for (l, t, r, b), primary in monitors
    ], "units": "physical_pixels"}


def run_pointer(name, turn, application, arguments):
    backend = turn.backend
    if not backend.buttons_clear():
        raise blocked()
    with backend.physical_pixels():
        x, y = arguments.get("x"), arguments.get("y")
        if (x is None) != (y is None):
            raise ToolActionError("Supply both coordinates or neither.", status="invalid_parameters")
        point = (x, y) if x is not None else backend.cursor()
        _point(backend, turn, application, point)
        if name == "drag_mouse":
            end = arguments["end_x"], arguments["end_y"]
            path = [tuple(round(start + (finish - start) * fraction / 12)
                          for start, finish in zip(point, end)) for fraction in range(1, 13)]
            for step in path:
                _point(backend, turn, application, step)
        if x is not None:
            backend.move(point)
        if name == "move_cursor":
            return {"x": x, "y": y, "verification": "cursor_position"}
        if name == "drag_mouse":
            _point(backend, turn, application, point)
            try:
                _dispatch(backend, [mouse(2)], [])
                with _after_dispatch():
                    for step in path:
                        _point(backend, turn, application, step)
                        backend.move(step)
                        _wait(backend, 0.02)
                    _point(backend, turn, application, end)
            finally:
                _dispatch(backend, [mouse(4)], [mouse(4)])
        elif name == "scroll_mouse":
            direction, steps = arguments["direction"], arguments["steps"]
            flags = 0x800 if direction in {"up", "down"} else 0x1000
            amount = steps * (120 if direction in {"up", "right"} else -120)
            _point(backend, turn, application, backend.cursor())
            _dispatch(backend, [mouse(flags, amount)], [])
        else:
            button = arguments["button"]
            down, up = (8, 16) if button == "right" else (2, 4)
            for index in range(2 if button == "double" else 1):
                with _after_dispatch(index > 0 or x is not None):
                    if index:
                        _wait(backend, backend.double_click_delay())
                    _point(backend, turn, application, point)
                if backend.cursor() != point:
                    raise blocked()
                _dispatch(backend, [mouse(down), mouse(up)], [mouse(up)])
    return {"verification": "input_dispatched"}


def _line_endings(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _expected_edit(snapshot, text):
    if snapshot is None:
        return None
    original, start, end = snapshot
    units = original.encode("utf-16-le")
    if not 0 <= start <= end <= len(units) // 2:
        return None
    try:
        prefix = units[:start * 2].decode("utf-16-le")
        suffix = units[end * 2:].decode("utf-16-le")
    except UnicodeError:
        return None
    return _line_endings(prefix + text + suffix)


def _type_in_editor(turn, application, target, text):
    backend = turn.backend
    if target.kind != "editor" or not text or any(
        unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\r\t" for char in text
    ):
        raise blocked()
    details = {"characters": len(text), "utf16_units": len(text.encode("utf-16-le")) // 2}
    note("Writing payload", f"{details['characters']} characters, {details['utf16_units']} UTF-16 units")
    replace = getattr(backend, "replace_editor_selection", None)
    if replace is not None:
        note("Writing target", "verified Notepad edit control")
        try:
            snapshot = backend.read_editor(target)
        except (OSError, *backend.probe_errors):
            snapshot = None
        expected = _expected_edit(snapshot, text)
        _target(turn, application)
        details.update({"method": "editor_message", "message_count": 1, "keyboard_events": 0})
        try:
            accepted = replace(target, _line_endings(text).replace("\n", "\r\n"))
        except (OSError, *backend.probe_errors):
            accepted = False
        if not accepted:
            note("Writing dispatch", "editor message timeout or rejection", failed=True)
            raise ToolActionError(
                "Windows did not confirm the editor message. Check Notepad before trying again.",
                status="unverified", details={**details, "messages_accepted": None, "reason": "editor_message_unconfirmed"},
            )
        details["messages_accepted"] = 1
        note("Writing dispatch", "one editor message accepted; zero keyboard events")
        with _after_dispatch():
            try:
                _target(turn, application)
                after = backend.read_editor(target) if expected is not None else None
                _target(turn, application)
            except ToolActionError as exc:
                note("Writing verification", "foreground or editor changed", failed=True)
                raise ToolActionError(
                    "The editor changed after dispatch. Check Notepad for the inserted text.",
                    status="unverified", details={**details, "reason": "target_changed_after_dispatch"},
                ) from exc
            except (OSError, *backend.probe_errors):
                after = None
                _target(turn, application)
        if expected is not None and after is not None:
            if _line_endings(after[0]) != expected:
                note("Writing verification", "readback mismatch", failed=True)
                raise ToolActionError("Notepad readback did not match the requested insertion.",
                                      status="unverified", details={**details, "reason": "readback_mismatch"})
            note("Writing verification", "local readback matched")
            return {**details, "verification": "editor_readback"}
        note("Writing verification", "bounded readback unavailable")
        return {**details, "verification": "input_dispatched", "reason": "readback_unavailable"}

    # Backend compatibility for transports that implement only keyboard events.
    events_sent = 0
    for char in _line_endings(text):
        with _after_dispatch(events_sent > 0):
            _target(turn, application)
        if char in "\t\n":
            events = _key_pair(0x09 if char == "\t" else 0x0D)
        else:
            encoded = char.encode("utf-16-le")
            events = [event for offset in range(0, len(encoded), 2)
                      for event in _key_pair(scan=int.from_bytes(encoded[offset:offset + 2], "little"), flags=4)]
        try:
            _dispatch(backend, events, events[1::2])
        except ToolActionError as exc:
            raise ToolActionError(str(exc), status="failed", details={
                **details, **exc.details, "prior_keyboard_events": events_sent, "reason": "partial_keyboard_dispatch",
            }) from exc
        events_sent += len(events)
    note("Writing dispatch", f"{events_sent} keyboard events accepted")
    return {**details, "keyboard_events": events_sent, "verification": "input_dispatched"}


def run_keyboard(name, turn, application, arguments):
    backend = turn.backend
    if not backend.buttons_clear():
        raise blocked()
    target = _target(turn, application)
    if name == "type_text":
        return _type_in_editor(turn, application, target, arguments["text"])
    elif name == "enter_calculation":
        if target.kind != "calculator":
            raise blocked()
        operators = {"+": "add", "-": "subtract", "*": "multiply", "/": "divide", ".": "decimal", "=": "equals"}
        for index, char in enumerate(arguments["expression"]):
            with _after_dispatch(index > 0):
                _target(turn, application)
            events = _key_pair(KEYS[operators.get(char, char)], flags=1 if char == "/" else 0)
            _dispatch(backend, events, events[1:])
    elif name == "press_key":
        key = arguments["key"]
        if target.kind == "calculator" and key not in CALCULATOR_KEYS:
            raise blocked()
        if target.kind == "editor" and key in CALCULATOR_KEYS - frozenset("0123456789") - {"enter", "backspace"}:
            raise blocked()
        events = _key_pair(KEYS[key], flags=1 if key in {"left", "right", "up", "down", "home", "end", "delete", "divide"} else 0)
        for index in range(arguments["count"]):
            with _after_dispatch(index > 0):
                _target(turn, application)
            _dispatch(backend, events, events[1:])
    else:
        if target.kind != "editor":
            raise blocked()
        key = SHORTCUTS[arguments["shortcut"]]
        releases = [keyboard(key, flags=2), keyboard(0x11, flags=2)]
        _dispatch(backend, [keyboard(0x11), keyboard(key), *releases], releases)
    return {"verification": "input_dispatched"}


def run_input(name, **arguments):
    turn = active_input.get()
    if turn is None or turn.backend is None:
        raise ToolUnsupported("Windows input is unavailable for this turn.")
    backend = turn.backend
    _checkpoint(backend)
    if name == "get_cursor_position":
        return cursor_position(backend)
    if name == "get_screen_dimensions":
        return screen_dimensions(backend)
    if name == "read_clipboard":
        text = backend.read_clipboard()
        turn.clipboard_text = text[:MAX_CLIPBOARD_DISPLAY]
        return {"verification": "local_clipboard_read", "truncated": len(text) > MAX_CLIPBOARD_DISPLAY}
    if name in {"set_clipboard", "clear_clipboard"}:
        text = arguments.get("text")
        if text is not None and "\0" in text:
            raise ToolActionError("Clipboard text cannot contain a null character.", status="invalid_parameters")
        backend.write_clipboard(text)
        return {"verification": "local_clipboard_updated"}
    application = arguments.pop("application")
    if name in POINTER_TOOLS:
        return run_pointer(name, turn, application, arguments)
    return run_keyboard(name, turn, application, arguments)


def input_permission(arguments, text, semantic_intent):
    allowed = text.strip() and semantic_intent and isinstance(active_input.get(), InputTurn)
    level = PermissionLevel.LOW_RISK if allowed else PermissionLevel.BLOCKED
    return level, None


def register_input_tools(registry: ToolRegistry):
    for name, schema, description in (
        ("get_cursor_position", Empty, "Read the cursor position in physical pixels."),
        ("get_screen_dimensions", Empty, "Read connected monitor bounds, including negative coordinates."),
        ("move_cursor", Point, "Move the cursor to explicit coordinates in the active Notepad editor."),
        ("click_mouse", Click, "Left-click, right-click or double-click at the cursor or explicit coordinates in Notepad."),
        ("scroll_mouse", Scroll, "Scroll vertically or horizontally over the active Notepad editor."),
        ("drag_mouse", Drag, "Drag between explicit points within the active Notepad editor."),
        ("type_text", TypeText, "Insert literal or explicitly requested generated Unicode text into the verified Notepad editor."),
        ("enter_calculation", Calculation, "Enter the requested arithmetic into Calculator with digits, decimal points and + - * /. Include final = only when calculation of the result is requested."),
        ("press_key", KeyPress, "Press a supported editing key or Calculator digit/operator."),
        ("keyboard_shortcut", Shortcut, "Use the Notepad shortcut for select all, copy, or paste."),
        ("read_clipboard", Empty, "Show clipboard text locally for a direct typed request."),
        ("set_clipboard", ClipboardText, "Replace clipboard contents with the user's literal text."),
        ("clear_clipboard", Empty, "Empty the Windows clipboard."),
    ):
        groups = ({"clipboard"} if name in CLIPBOARD_TOOLS else
                  {"clipboard", "writing"} if name == "keyboard_shortcut" else
                  {"writing"} if name in KEYBOARD_TOOLS else {"mouse"})
        registry.tool(name, description, schema, category="input", permission=PermissionLevel.LOW_RISK,
                      capabilities=frozenset(groups),
                      request_permission=input_permission, requires_request_evidence=True)(partial(run_input, name))



def validate_input_plan(calls, messages, voice_turn, *, continuing_writing=False):
    user_text = messages[-1].text
    if any(call.name == "read_clipboard" for call in calls) and (voice_turn or len(calls) != 1):
        return False
    activations = [index for index, call in enumerate(calls)
                   if call.name in {"open_application", "manage_window"}]
    if activations and (activations != [0] or not any(call.name in TARGETED_TOOLS for call in calls)):
        return False
    if calls[0].name == "manage_window" and calls[0].arguments.get("action") != "focus":
        return False
    if sum(call.name in CLIPBOARD_TOOLS for call in calls) > 1:
        return False
    missing = [call for call in calls if call.name == "type_text" and call.arguments.get("text") is None]
    if missing and (len(missing) != 1 or calls[-1] != missing[0] or len(calls) != len(activations) + 1):
        return False
    # Check literal operands separately from an explicitly grounded writing brief.
    previous = tuple(message.text for message in messages[:-1] if message.role == "user")
    evidence_end = 0
    for call in calls:
        evidence = call.intent_evidence or ""
        args = call.arguments
        if not evidence.strip():
            return False
        start = user_text.find(evidence, evidence_end)
        if start < 0:
            return False
        evidence_end = start + len(evidence)
        if call.name in {"type_text", "set_clipboard"}:
            value = args.get("text")
            generated = call.name == "type_text" and args.get("source") == "generated"
            brief = args.get("brief")
            if call.name == "type_text" and args.get("application") == "calculator":
                return False
            if generated:
                activates_notepad = bool(activations and calls[0].arguments.get(
                    "query" if calls[0].name == "open_application" else "target", "",
                ).casefold() == "notepad")
                if (not value or not value.strip() or not brief or brief not in evidence
                        or brief.strip() == evidence.strip() and not continuing_writing
                        or not (names_notepad(call) or activates_notepad or continuing_writing)):
                    return False
            elif brief is not None:
                return False
            if value is not None:
                if not generated:
                    if evidence.strip().strip("\"'") == value.strip() and not (
                        continuing_writing and call.name == "type_text"
                    ):
                        return False
                    if value not in evidence and (call.name != "type_text" or not any(value in text for text in previous)):
                        return False
                if any(unicodedata.category(char) == "Cs" for char in value) or "\0" in value:
                    return False
                if call.name == "type_text" and any(
                    unicodedata.category(char) == "Cc" and char not in "\n\r\t" for char in value
                ):
                    return False
        if call.name in POINTER_TOOLS:
            values = [args[key] for key in ("x", "y", "end_x", "end_y") if args.get(key) is not None]
            stated = [int(value) for value in re.findall(r"(?<![\d.])[+-]?\d+(?![\d.])", evidence)]
            if values and stated != values:
                return False
        if call.name == "enter_calculation":
            expression = args["expression"]
            number = r"[0-9]+(?:\.[0-9]+)?"
            if not re.fullmatch(rf"{number}(?:[+*/-]{number})+=?", expression):
                return False
            stated = re.findall(r"\d+(?:\.\d+)?", evidence)
            supplied = re.findall(number, expression)
            if stated and stated != supplied:
                return False
        if call.name in TARGETED_TOOLS:
            scope = writing_scope(call) if call.name == "type_text" else evidence
            named = {name for name in ("notepad", "calculator")
                     if re.search(rf"(?<![A-Za-z]){name}(?![A-Za-z])", scope, re.IGNORECASE)}
            if named and named != {args.get("application")}:
                return False
    return True


def format_input_outcomes(results, clipboard_text):
    lines, spoken = [], []
    for result in results:
        if result.name not in INPUT_TOOLS:
            continue
        data = result.value if isinstance(result.value, dict) else {}
        if not result.ok:
            line = result.error or "Input operation stopped."
        elif result.name == "read_clipboard":
            text = "".join(char if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf"}
                           else ascii(char)[1:-1] for char in clipboard_text or "")
            lines.append(("Clipboard text" + (" (truncated)" if data["truncated"] else "") + "\n" + text)
                         if text else "The clipboard contains no text.")
            spoken.append("Clipboard results are available in the terminal.")
            continue
        elif result.name in {"get_cursor_position", "move_cursor"}:
            line = f"Cursor is at ({data['x']}, {data['y']}) in physical pixels."
        elif result.name == "get_screen_dimensions":
            line = "\n".join(f"{'Primary monitor' if monitor['primary'] else 'Monitor'} "
                             f"{monitor['width']} × {monitor['height']} at ({monitor['left']}, {monitor['top']})"
                             for monitor in data["monitors"])
        elif result.name == "type_text" and data.get("verification") == "editor_readback":
            line = f"Inserted {data['characters']} characters in Notepad and verified the text."
        elif result.name in CLIPBOARD_TOOLS:
            line = "Windows clipboard emptied." if result.name == "clear_clipboard" else "Windows clipboard updated."
        else:
            line = f"{result.name.replace('_', ' ').capitalize()} input dispatched. Application outcome unverified."
        lines.append(line)
        spoken.append(line)
    return "\n".join(lines), "\n".join(spoken)
