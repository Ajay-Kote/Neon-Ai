from unittest.mock import Mock

import pytest

from neon.desktop.input import controls as inputs
from neon.desktop.input.controls import InputTurn, Target, active_input
from neon.llm.base import LLMResponse, ToolCall
from neon.tools.execution import ToolExecutionCancelled
from support.desktop_input import CALC, EDITOR, action, agent_for, backend, editor_backend

def test_physical_monitors_and_negative_coordinates(backend):
    agent, model, _ = agent_for(
        action("get_screen_dimensions", "show my monitors"),
        action("move_cursor", "move to -100, 200", x=-100, y=200),
    )
    result = agent.respond("show my monitors and move to -100, 200")
    assert "200 × 200 at (-200, 100)" in result.user_text
    assert "(-100, 200)" in result.user_text
    assert backend.point == (-100, 200)
    model.generate.assert_called_once()


@pytest.mark.parametrize("x,y", [(-100, 90), (-200, 300), (300, 50), (0, 200)])
def test_invalid_boundary_or_monitor_gap(backend, x, y):
    prompt = f"Move to {x}, {y}"
    agent, _, _ = agent_for(action("move_cursor", prompt, x=x, y=y))
    result = agent.respond(prompt)
    assert "inside a connected monitor" in result.user_text
    assert backend.point == (-50, 150)


def test_unicode_typing_and_shortcuts_one_plan(backend):
    agent, model, audit = agent_for(
        action("type_text", "नमस्ते🙂 लिखो", text="नमस्ते🙂"),
        action("keyboard_shortcut", "sab select karo", shortcut="select_all"),
        action("keyboard_shortcut", "copy kar do", shortcut="copy"),
    )
    reply = agent.respond("नमस्ते🙂 लिखो, sab select karo, copy kar do")
    units = [event.key.scan for event in backend.sent if event.key.flags == 4]
    assert b"".join(unit.to_bytes(2, "little") for unit in units).decode("utf-16-le") == "नमस्ते🙂"
    assert [event.key.vk for event in backend.sent[-8:]] == [17, 65, 65, 17, 17, 67, 67, 17]
    assert reply.user_text.count("Application outcome unverified") == 3
    assert model.generate.call_count == 1
    assert [call.args[1] for call in audit.call_args_list] == ["started", "succeeded"] * 3


def test_clipboard_display_only_and_no_conversation_history(backend):
    agent, model, audit = agent_for(action("read_clipboard", "Show my clipboard"))
    reply = agent.respond("Show my clipboard")
    assert "Mera secret" in reply.user_text
    assert "\x1b" not in reply.user_text
    assert "secret" not in reply.spoken_presentation
    assert "secret" not in repr(agent.last_tool_results)
    assert "secret" not in repr(audit.call_args_list)
    model.generate.return_value = LLMResponse(text="Okay")
    agent.respond("Thanks")
    request = model.generate.call_args.args[0]
    assert "secret" not in request.model_dump_json()
    assert request.tool_exchanges == ()
    assert active_input.get() is None


def test_clipboard_write_clear_and_voice_read_blocked(backend):
    agent, _, _ = agent_for(action("set_clipboard", 'Put "नमस्ते" on the clipboard', text="नमस्ते"))
    agent.respond('Put "नमस्ते" on the clipboard')
    backend.write_clipboard.assert_called_once_with("नमस्ते")
    agent, _, _ = agent_for(action("clear_clipboard", "Clear my clipboard"))
    agent.respond("Clear my clipboard")
    assert backend.write_clipboard.call_args.args == (None,)
    agent, _, _ = agent_for(action("read_clipboard", "Show my clipboard"))
    agent.respond("Show my clipboard", voice_turn=True)
    backend.read_clipboard.assert_not_called()


def test_foreground_changes_during_generation(backend):
    agent, model, _ = agent_for(action("press_key", "Press Enter", key="enter"))
    planned = model.generate.return_value

    def generate(_):
        backend.focus = Target((401, 1, 2, 4.0, "Notepad"), "editor", 402)
        return planned

    model.generate.side_effect = generate
    assert "could not be verified" in agent.respond("Press Enter").user_text
    assert backend.sent == []


def test_focus_changes_mid_typing_and_blocks_remaining_actions(backend):
    agent, _, audit = agent_for(
        action("type_text", "Type abc", text="abc"),
        action("press_key", "then press Enter", key="enter"),
    )
    send = backend.send

    def switch(events):
        backend.focus = Target(EDITOR.identity, EDITOR.kind, 888)
        return send(events)

    backend.send = switch
    reply = agent.respond("Type abc then press Enter")
    assert "remaining input steps were skipped" in reply.user_text
    assert [event.key.scan for event in backend.sent] == [ord("a"), ord("a")]
    assert audit.call_args_list[-1].args == ("press_key", "denied")


def test_drag_cancellation_releases_mouse(backend):
    prompt = "Drag from -50, 150 to -60, 170"
    agent, _, _ = agent_for(action("drag_mouse", prompt, x=-50, y=150, end_x=-60, end_y=170))
    send = backend.send

    def cancel_after_down(events):
        if events[0].mouse.flags == 2:
            backend.emergency.side_effect = ToolExecutionCancelled
        return send(events)

    backend.send = cancel_after_down
    response = agent.respond(prompt, voice_turn=True)
    assert "Windows already received input" in response.user_text
    assert response.voice_outcome == "Dispatched or attempted, unverified"
    assert agent.last_tool_results[-1].status == "unverified"
    assert [event.mouse.flags for event in backend.sent] == [2, 4]


def test_partial_shortcut_releases_keys(backend):
    agent, _, _ = agent_for(action("keyboard_shortcut", "Copy it", shortcut="copy"))
    backend.send = Mock(side_effect=[2, 2])
    assert "accepted only part" in agent.respond("Copy it").user_text
    releases = backend.send.call_args.args[0]
    assert [(key.key.vk, key.key.flags) for key in releases] == [(67, 2), (17, 2)]


@pytest.mark.parametrize("mode", ["protected", "offline", "direct", "quoted", "negated"])
def test_protected_or_unauthorized_input(backend, mode):
    prompt = "Press Enter"
    agent, provider, _ = agent_for(action("press_key", prompt, key="enter"))
    if mode == "protected":
        backend.foreground = Mock(side_effect=inputs.blocked())
    elif mode == "offline":
        backend.available.return_value = False
    elif mode == "direct":
        provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="press_key", arguments={"key": "enter"}),))
    elif mode == "quoted":
        prompt = '"Press Enter"'
    else:
        prompt = "Never Press Enter"
    agent.respond(prompt)
    assert backend.sent == []


def test_shortcut_right_click_double_click_and_horizontal_scroll(backend):
    agent, _, _ = agent_for(
        action("click_mouse", "Right-click", button="right"),
        action("click_mouse", "double-click", button="double"),
        action("scroll_mouse", "scroll left", direction="left"),
    )
    agent.respond("Right-click, double-click, and scroll left")
    assert [event.mouse.flags for event in backend.sent] == [8, 16, 2, 4, 2, 4, 0x1000]
    assert backend.sent[-1].mouse.data == (2**32 - 120)


def test_calculator_expression(backend):
    backend.focus = CALC
    agent, _, _ = agent_for(action("enter_calculation", "Calculator mein 25 plus 30", application="calculator", expression="25+30"))
    agent.respond("Calculator mein 25 plus 30")
    assert [event.key.vk for event in backend.sent[::2]] == [50, 53, 107, 51, 48]


@pytest.mark.parametrize("matched", [True, False])
def test_open_then_type_pins_verified_launch(backend, monkeypatch, matched):
    agent, model, _ = agent_for(
        action("open_application", "Notepad kholo", query="Notepad"),
        action("type_text", "Hello likho", application="notepad", text="Hello"),
    )

    def launch(*args, **kwargs):
        inputs.note_launched_window(EDITOR.identity if matched else CALC.identity)

    monkeypatch.setattr(agent, "_open_application", launch)
    agent.respond("Notepad kholo aur Hello likho")
    assert bool(backend.sent) is matched
    model.generate.assert_called_once()


def test_context_can_supply_prior_user_text(backend):
    agent, model, _ = agent_for(action("type_text", "mera naam likho", text="Anika"))
    plan = model.generate.return_value
    model.generate.return_value = LLMResponse(text="Okay")
    agent.respond("My name is Anika")
    model.generate.return_value = plan
    agent.respond("mera naam likho")
    assert "".join(chr(event.key.scan) for event in backend.sent[::2]) == "Anika"

def test_literal_text_cannot_authorize_another_keypress(backend):
    agent, _, _ = agent_for(
        action("type_text", 'Type "Press Enter"', text="Press Enter"),
        action("press_key", "Press Enter", key="enter"),
    )
    agent.respond('Type "Press Enter"')
    assert backend.sent == []


def test_unquoted_short_literal_does_not_mask_negation(backend):
    agent, _, _ = agent_for(action("type_text", "type t", text="t"))
    agent.respond("Do not type t")
    assert backend.sent == []


@pytest.mark.parametrize(("scenario", "eligible"), [
    ("normal", True), ("password_style", False), ("password_character", False),
    ("elevated", False), ("terminal", False), ("modal", False), ("unknown_control", False),
])
def test_native_foreground_security_uses_control_class_style_and_integrity(scenario, eligible):
    from pathlib import PureWindowsPath
    from types import SimpleNamespace

    from neon.desktop.input.native import NativeInput
    from neon.desktop.windows.native import Window
    from neon.tools.execution import ToolActionError

    native = NativeInput.__new__(NativeInput)
    executable = r"C:\Windows\System32\notepad.exe" if scenario != "terminal" else r"C:\Windows\System32\cmd.exe"
    window = Window(101, 1, 2, 3.0, "Notepad", executable, "normal", foreground=True)
    native.package_store = PureWindowsPath(r"C:\Program Files\WindowsApps")
    native.windows = SimpleNamespace(active=lambda: window, process=Mock())
    native.windows.process.GetWindowThreadProcessId.return_value = (2, 1)
    native.gui = Mock()
    native.gui.GetWindow.return_value = 103 if scenario == "modal" else 0
    native.gui.GetWindowLong.return_value = 0x24 if scenario == "password_style" else 0x04
    native.gui.GetClassName.return_value = "Button" if scenario == "unknown_control" else "Edit"
    native.gui.SendMessageTimeout.return_value = (1, int(scenario == "password_character"))
    native.gui.GetForegroundWindow.return_value = 101
    native.api = Mock()
    native.api.GetWindowsDirectory.return_value = r"C:\Windows"
    native._standard_integrity = Mock(return_value=scenario != "elevated")
    native._thread_info = Mock(return_value=SimpleNamespace(active=101, focus=102))
    if eligible:
        assert native.foreground() == EDITOR
    else:
        with pytest.raises(ToolActionError):
            native.foreground()

def test_natural_question_can_read_cursor(backend):
    agent, model, _ = agent_for(action("get_cursor_position", "Where is my cursor?"))
    assert "(-50, 150)" in agent.respond("Where is my cursor?").user_text
    model.generate.assert_called_once()

def test_launch_waits_for_editor_on_verified_window_only(backend, monkeypatch):
    agent, provider, _ = agent_for(
        action("open_application", "Open Notepad", query="Notepad"),
        action("type_text", "type Ajayi", application="notepad", text="Ajayi"),
    )
    blocked = inputs.blocked()
    backend.foreground = Mock(side_effect=[blocked, blocked, blocked, *([EDITOR] * 8)])
    monkeypatch.setattr(agent, "_open_application", lambda *args, **kwargs: inputs.note_launched_window(EDITOR.identity))
    reply = agent.respond("Open Notepad and type Ajayi")
    assert "input dispatched" in reply.user_text
    assert "".join(chr(event.key.scan) for event in backend.sent[::2]) == "Ajayi"
    provider.generate.assert_called_once()


def test_focus_then_type_binds_verified_focus_identity(backend, monkeypatch):
    agent, _, _ = agent_for(
        action("manage_window", "Bring Notepad forward", action="focus", target="Notepad"),
        action("type_text", "write hello", text="hello", application="notepad"),
    )
    monkeypatch.setattr(agent, "_manage_window", lambda *args, **kwargs: inputs.note_launched_window(EDITOR.identity))
    assert "input dispatched" in agent.respond("Bring Notepad forward and write hello").user_text
    assert backend.sent


def test_readiness_does_not_wait_through_foreground_change(backend, monkeypatch):
    agent, _, audit = agent_for(
        action("open_application", "Open Notepad", query="Notepad"),
        action("type_text", "write hello", text="hello", application="notepad"),
        action("keyboard_shortcut", "copy it", shortcut="copy"),
    )
    backend.foreground = Mock(side_effect=[inputs.blocked(), inputs.blocked(), EDITOR])
    backend.foreground_handle = Mock(side_effect=[EDITOR.identity[0], CALC.identity[0]])
    monkeypatch.setattr(agent, "_open_application", lambda *args, **kwargs: inputs.note_launched_window(EDITOR.identity))
    result = agent.respond("Open Notepad and write hello, then copy it")
    assert "remaining input steps were skipped" in result.user_text
    assert backend.sent == []
    assert audit.call_args.args == ("keyboard_shortcut", "denied")


def test_modern_notepad_nested_package_executable_and_foreground_input_queue():
    from pathlib import PureWindowsPath
    from types import SimpleNamespace

    from neon.desktop.input.native import NativeInput
    from neon.desktop.windows.native import Window

    native = NativeInput.__new__(NativeInput)
    native.package_store = PureWindowsPath(r"C:\Program Files\WindowsApps")
    exe = native.package_store / r"Microsoft.WindowsNotepad_11.2501.1.0_x64__8wekyb3d8bbwe\Notepad\Notepad.exe"
    window = Window(101, 1, 2, 3.0, "Notepad", str(exe), "normal",
                    "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", True)
    native.windows = SimpleNamespace(active=lambda: window, process=Mock())
    native.windows.process.GetWindowThreadProcessId.return_value = (5, 1)
    native.api = Mock()
    native.api.GetWindowsDirectory.return_value = r"C:\Windows"
    native.gui = Mock()
    native.gui.GetWindow.return_value = 0
    native.gui.GetWindowLong.return_value = 4
    native.gui.GetClassName.return_value = "RichEditD2DPT"
    native.gui.SendMessageTimeout.return_value = (1, 0)
    native.gui.GetForegroundWindow.return_value = 101
    native._standard_integrity = Mock(return_value=True)
    native._thread_info = Mock(return_value=SimpleNamespace(active=101, focus=102))
    assert native.foreground() == EDITOR
    native._thread_info.assert_called_once_with(0)
    assert not native._notepad_package_path(exe.with_name("other.exe"))
    assert not native._notepad_package_path(PureWindowsPath(r"C:\Temp\Notepad\Notepad.exe"))

@pytest.mark.parametrize("activation", ["launch", "focus"])
@pytest.mark.parametrize("foreground_matches", [True, False])
def test_verified_activation_identity_flows_through_registered_tools(
    backend, monkeypatch, activation, foreground_matches,
):
    from types import SimpleNamespace

    from neon.desktop.windows import service as windows
    from neon.desktop.applications import catalog as applications
    from neon.desktop.applications.identity import Application
    from neon.desktop.applications import native as windows_apps
    from neon.desktop.windows.native import Window, WindowObservation, WindowSnapshot

    app = Application("Notepad", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
                                   "packaged", "Windows AppsFolder")
    window = Window(*EDITOR.identity, r"C:\Windows\System32\notepad.exe", "normal", app.target, True)
    activate = Mock(return_value=windows_apps.LaunchObservation(
        "verified", True, "new_window_observed", "Started.", window.identity,
    ))
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_apps, "discover", lambda: ([app], ()))
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _: True)
    monkeypatch.setattr(windows_apps, "launch", activate)
    window_backend = Mock()
    window_backend.snapshot.return_value = WindowSnapshot((window,))
    window_backend.perform.return_value = WindowObservation("verified", "foreground")
    ready = SimpleNamespace(status="available")
    monkeypatch.setattr(windows, "WindowsBackend", lambda: window_backend)
    monkeypatch.setattr(windows, "detect_platform", lambda: SimpleNamespace(
        interactive_session=ready, interactive_desktop=ready,
    ))
    if not foreground_matches:
        backend.focus = CALC
    verb = "Open" if activation == "launch" else "Focus"
    first = (action("open_application", "Open Notepad", query="Notepad") if activation == "launch"
             else action("manage_window", "Focus Notepad", action="focus", target="Notepad"))
    agent, provider, _ = agent_for(first, action("type_text", "type Ajayi", text="Ajayi", application="notepad"))
    reply = agent.respond(f"{verb} Notepad and type Ajayi")
    assert bool(backend.sent) is foreground_matches
    if not foreground_matches:
        assert reply.voice_outcome == "Partially completed"
        assert "foreground" in reply.user_text
    if activation == "launch":
        activate.assert_called_once_with(app, require_foreground=True)
    else:
        window_backend.perform.assert_called_once_with(window, "focus")
    provider.generate.assert_called_once()

@pytest.mark.parametrize("text", [
    "I am your personal assistant.",
    "I yyyour .................. zzzz !!!",
    "नमस्ते दुनिया‍ 🙂 — १२३ / 12345",
    "public class Main {\n\tpublic static void main(String[] args) {\n\t\tSystem.out.println(\"Hello!\");\n\t}\n}",
    "a\r\nb\rc\t42",
])
def test_editor_insert_exact_unicode_repetitions_and_code(backend, text):
    document = editor_backend(backend, original="🙂old tail", start=2, end=5)
    request = f"Type {text}"
    agent, model, audit = agent_for(action("type_text", request, text=text))
    response = agent.respond(request)
    normalized = inputs._line_endings(text).replace("\n", "\r\n")
    assert document[0] == "🙂" + normalized + " tail"
    backend.replace_editor_selection.assert_called_once_with(EDITOR, normalized)
    assert backend.sent == []
    backend.write_clipboard.assert_not_called()
    backend.read_clipboard.assert_not_called()
    assert agent.last_tool_results[-1].value["characters"] == len(text)
    assert agent.last_tool_results[-1].value["keyboard_events"] == 0
    assert "verified the text" in response.user_text
    assert "old tail" not in repr(audit.call_args_list)
    model.generate.assert_called_once()


def test_generated_java_is_inserted_as_plain_text_in_one_plan(backend):
    document = editor_backend(backend)
    request = "Write a short Java program in Notepad."
    text = 'class Main {\n    public static void main(String[] args) {\n        System.out.println("Hi");\n    }\n}'
    agent, model, audit = agent_for(
        action("type_text", request, text=text, source="generated", brief="a short Java program", application="notepad"),
    )
    assert "verified the text" in agent.respond(request).user_text
    assert inputs._line_endings(document[0]) == text
    model.generate.assert_called_once()
    assert [entry.args[0] for entry in audit.call_args_list] == ["type_text", "type_text"]
    assert text not in repr(agent.last_tool_results)


def test_generated_writing_requires_grounded_brief(backend):
    editor_backend(backend)
    agent, _, _ = agent_for(action(
        "type_text", "Write about AI", text="Generated text", source="generated", brief="a resignation letter",
    ))
    agent.respond("Write about AI")
    backend.replace_editor_selection.assert_not_called()


def test_missing_content_waits_before_launch_then_uses_retained_target(backend, monkeypatch):
    document = editor_backend(backend)
    agent, model, _ = agent_for(
        action("open_application", "Open Notepad", query="Notepad"),
        action("type_text", "write", application="notepad"),
    )
    launch = Mock(side_effect=lambda *args, **kwargs: inputs.note_launched_window(EDITOR.identity))
    monkeypatch.setattr(agent, "_open_application", launch)
    assert "What would you like me to write?" in agent.respond("Open Notepad and write").user_text
    launch.assert_not_called()
    backend.replace_editor_selection.assert_not_called()
    model.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="desktop_plan", arguments={"actions": [action("type_text", "Hello again.", text="Hello again.")]},
    ),))
    assert "verified the text" in agent.respond("Hello again.").user_text
    assert document[0] == "Hello again."
    launch.assert_called_once()
    assert model.generate.call_count == 2


@pytest.mark.parametrize("expired", [False, True])
def test_pending_writing_cannot_authorize_bare_text_after_cancel_or_expiry(backend, monkeypatch, expired):
    from neon.core import agent as agent_module

    editor_backend(backend)
    agent, model, _ = agent_for(action("type_text", "Write"))
    agent.respond("Write")
    if expired:
        monkeypatch.setattr(agent_module, "monotonic", lambda: agent._writing_clarification.expires_at + 1
                            if agent._writing_clarification else float("inf"))
    else:
        assert "cancelled" in agent.respond("Cancel").user_text
    model.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="desktop_plan", arguments={"actions": [action("type_text", "Hello", text="Hello")]},
    ),))
    agent.respond("Hello")
    backend.replace_editor_selection.assert_not_called()


def test_existing_notepad_is_focused_without_an_application_launch(backend, monkeypatch):
    document = editor_backend(backend)
    backend.focus = CALC
    request = "In a notepad, write, I am your personal assistant"
    text = "I am your personal assistant"
    agent, model, _ = agent_for(action("type_text", request, text=text, application="notepad"))

    def focus(*args, **kwargs):
        backend.focus = EDITOR
        inputs.note_launched_window(EDITOR.identity)

    focus = Mock(side_effect=focus)
    launch = Mock()
    monkeypatch.setattr(agent, "_manage_window", focus)
    monkeypatch.setattr(agent, "_open_application", launch)
    assert "verified the text" in agent.respond(request).user_text
    assert document[0] == text
    assert focus.call_args.args[0] == "focus Notepad"
    launch.assert_not_called()
    model.generate.assert_called_once()


@pytest.mark.parametrize("failure", ["timeout", "corrupt", "foreground_changed"])
def test_uncertain_edit_never_replays_or_runs_dependent_shortcut(backend, failure):
    editor_backend(backend)
    text = "private typed sentence"

    def replace(target, value):
        if failure == "timeout":
            return False
        if failure == "foreground_changed":
            backend.focus = CALC
        return True

    backend.replace_editor_selection.side_effect = replace
    agent, _, audit = agent_for(
        action("type_text", f"Type {text}", text=text),
        action("keyboard_shortcut", "copy it", shortcut="copy"),
    )
    response = agent.respond(f"Type {text} and copy it")
    assert "remaining input steps were skipped" in response.user_text
    assert agent.last_tool_results[0].status == "unverified"
    assert text not in response.user_text
    assert text not in repr(audit.call_args_list)
    backend.replace_editor_selection.assert_called_once()
    assert backend.sent == []


def test_editor_reports_dispatch_unverified_when_bounded_readback_unavailable(backend):
    editor_backend(backend)
    backend.read_editor.side_effect = None
    backend.read_editor.return_value = None
    agent, _, _ = agent_for(action("type_text", "Type hello", text="hello"))
    assert "Application outcome unverified" in agent.respond("Type hello").user_text
    backend.replace_editor_selection.assert_called_once()

def test_generated_writing_in_chat_does_not_dispatch_to_foreground_editor(backend):
    editor_backend(backend)
    agent, _, _ = agent_for(action(
        "type_text", "Write a Java program", text="class Main {}", source="generated", brief="a Java program",
    ))
    agent.respond("Write a Java program")
    backend.replace_editor_selection.assert_not_called()


def test_raw_keyboard_partial_unicode_pair_reports_counts_and_releases(backend):
    backend.send = Mock(side_effect=[1, 1])
    text = "Private"
    agent, _, _ = agent_for(action("type_text", "Type Private", text=text))
    reply = agent.respond("Type Private")
    assert "accepted only part" in reply.user_text
    details = agent.last_tool_results[0].value
    assert details["accepted_events"] == 1
    assert details["requested_events"] == 2
    assert details["characters"] == len(text)
    release = backend.send.call_args.args[0]
    assert [(event.key.scan, event.key.flags) for event in release] == [(ord("P"), 6)]


def test_writing_diagnostics_keep_clipboard_and_document_text_private(backend):
    from neon.utils.timing import Trace, active_trace

    editor_backend(backend, original="hidden old note")
    agent, _, _ = agent_for(action("type_text", "Type secret payload", text="secret payload"))
    trace = Trace()
    token = active_trace.set(trace)
    try:
        agent.respond("Type secret payload")
    finally:
        active_trace.reset(token)
    rendered = repr(trace.events)
    assert "zero keyboard events" in rendered
    assert "readback matched" in rendered
    assert "secret payload" not in rendered and "hidden old note" not in rendered

def test_literal_mask_does_not_hide_a_leading_negation(backend):
    editor_backend(backend)
    agent, _, _ = agent_for(action("type_text", "Never type", text="Never"))
    agent.respond("Never type")
    backend.replace_editor_selection.assert_not_called()


def test_editor_changes_after_snapshot_before_dispatch(backend):
    editor_backend(backend)

    def read(target):
        backend.focus = CALC
        return "", 0, 0

    backend.read_editor.side_effect = read
    agent, _, _ = agent_for(action("type_text", "Type hello", text="hello"))
    assert "could not be verified" in agent.respond("Type hello").user_text
    backend.replace_editor_selection.assert_not_called()
