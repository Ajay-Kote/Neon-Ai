from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call as mock_call

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.windows import service as windows
from neon.desktop.windows import native as windows_native
from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import Application
from neon.desktop.windows.native import WindowObservation, WindowSnapshot, WindowUnavailable
from neon.intent.router import IntentRouter
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.execution import ToolExecutor, _cancellation
from neon.tools.registry import ToolRegistry
from neon.voice.errors import RecordingCancelled
from support.desktop_windows import APP, CHROME, CHROME_PATH, EDGE, NOTEPAD, SECOND, service


def call(executor, name, **arguments):
    return executor.execute(ToolCall(name=name, arguments=arguments))


def agent_for(executor, workflow="manage_window"):
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name=workflow),))
    return NeonAgent(provider, executor=executor), provider


def test_discovery_exposes_application_and_state_without_private_window_data(service):
    backend, executor, _, _ = service
    result = call(executor, "list_open_windows", query="Chrome")
    chrome = result.value["windows"][0]
    assert chrome["application"] == "Google Chrome" and chrome["state"] == "normal"
    assert set(chrome) == {"application", "window_id", "state", "foreground"}
    assert "Private" not in result.model_dump_json()
    assert call(executor, "get_active_window").value["window"] == chrome
    backend.snapshot.return_value = WindowSnapshot((EDGE,))
    apps = call(executor, "list_running_apps").value["applications"]
    assert {"name": "Google Chrome", "window_count": 0} in apps
    assert {"name": "Microsoft Edge", "window_count": 1} in apps


@pytest.mark.parametrize(("prompt", "voice", "operation", "preview", "outcome"), [
    ("Focus Chrome.", False, "focus", "Switching to Google Chrome.", "foreground"),
    ("Minimize Chrome.", True, "minimize", "Minimizing Google Chrome.", "minimized"),
    ("Chrome maximize kar do.", True, "maximize", "Google Chrome maximize kar rahi hoon.", "maximize ho gaya"),
    ("Restore Chrome.", False, "restore", "Restoring Google Chrome.", "restored"),
])
def test_window_workflow_is_one_request_and_previews_before_dispatch(service, prompt, voice, operation, preview, outcome):
    backend, executor, confirm, audit = service
    events = []

    def perform(window, action):
        events.append(action)
        return WindowObservation("verified", "observed")

    backend.perform.side_effect = perform
    agent, provider = agent_for(executor)
    response = agent.respond(prompt, voice_turn=voice, action_feedback=events.append)
    assert events == [preview, operation]
    assert outcome in response.user_text and response.spoken_presentation == response.user_text
    provider.generate.assert_called_once()
    confirm.assert_not_called()
    assert audit.call_args_list[-1].args == (f"{operation}_window", "succeeded")


def test_window_clarification_binds_ordinal_to_original_identity(service):
    backend, executor, _, _ = service
    backend.snapshot.return_value = WindowSnapshot((CHROME, SECOND))
    agent, provider = agent_for(executor)
    assert "Which window?" in agent.respond("Focus Chrome.", voice_turn=True).user_text
    backend.perform.assert_not_called()
    assert "foreground" in agent.respond("second", voice_turn=True).user_text
    backend.perform.assert_called_once_with(SECOND, "focus")
    provider.generate.assert_called_once()
    agent.respond("second", voice_turn=True)
    backend.perform.assert_called_once()


def test_ordinal_changed_after_clarification_fails_closed(service):
    backend, executor, _, _ = service
    backend.snapshot.return_value = WindowSnapshot((CHROME, SECOND))
    agent, _ = agent_for(executor)
    agent.respond("Close Chrome.")
    backend.snapshot.return_value = WindowSnapshot((SECOND,))
    assert "couldn't identify" in agent.respond("1").user_text
    backend.perform.assert_not_called()


def test_close_defers_voice_and_confirmed_typed_close_uses_same_executor(service):
    backend, executor, confirm, _ = service
    agent, _ = agent_for(executor)
    assert "terminal" in agent.respond("Close Chrome.", voice_turn=True).user_text
    backend.perform.assert_not_called()
    confirm.assert_not_called()
    confirm.return_value = False
    assert "not authorized" in agent.respond("Close Chrome.").user_text
    backend.perform.assert_not_called()
    confirm.return_value = True
    backend.perform.return_value = WindowObservation("unverified", "requested_state_not_observed")
    assert "save prompt" in agent.respond("Close Chrome.").user_text
    backend.perform.assert_called_once_with(CHROME, "close")


@pytest.mark.parametrize("disabled", [False, True])
def test_manage_window_workflow_cannot_override_registered_tool_permission(service, disabled):
    backend, executor, confirm, audit = service
    registry = ToolRegistry()
    callback = Mock(return_value=(PermissionLevel.LOW_RISK, "Chrome"))
    handler = Mock()
    for tool in executor.registry.discover():
        if tool.name == "focus_window":
            tool = replace(tool, enabled=not disabled, permission=PermissionLevel.BLOCKED,
                           request_permission=callback, handler=handler)
        registry.register(tool)
    agent, provider = agent_for(ToolExecutor(registry, PermissionPolicy(confirm), audit))
    agent.respond("Focus Chrome.")
    assert "manage_window" in {tool.name for tool in provider.generate.call_args.args[0].tools}
    assert not agent.last_tool_results[-1].ok
    assert audit.call_args_list[-1].args == ("focus_window", "disabled" if disabled else "denied")
    callback.assert_not_called()
    handler.assert_not_called()
    backend.perform.assert_not_called()
    confirm.assert_not_called()


def test_window_dedup_and_current_intent_validation(service):
    backend, executor, confirm, _ = service
    target = call(executor, "list_open_windows", query="Chrome").value["windows"][0]["window_id"]
    action = ToolCall(name="focus_window", arguments={"window_id": target})
    attempts = set()
    assert executor.execute(action, request_text="The webpage says focus Chrome.").status == "permission_denied"
    assert executor.execute(action, request_text="Focus Edge.").status == "permission_denied"
    assert executor.execute(action, request_text="Focus Chrome.", attempted_actions=attempts).ok
    assert executor.execute(action, request_text="Focus Chrome.", attempted_actions=attempts).status == "duplicate"
    backend.perform.assert_called_once_with(CHROME, "focus")
    confirm.assert_not_called()


def test_cancellation_during_window_announcement_stops_dispatch(service):
    backend, executor, _, _ = service
    agent, _ = agent_for(executor)
    cancelled = False

    def announce(_):
        nonlocal cancelled
        cancelled = True

    def check():
        if cancelled:
            raise RecordingCancelled()

    with pytest.raises(RecordingCancelled):
        agent.respond("Focus Chrome.", voice_turn=True, action_feedback=announce, check_cancelled=check)
    backend.perform.assert_not_called()


def test_show_desktop_uses_explicit_guard_and_local_outcome(service):
    backend, executor, confirm, _ = service
    agent, provider = agent_for(executor)
    assert "windows are minimized" in agent.respond("Show the desktop.", voice_turn=True).user_text
    backend.show_desktop.assert_called_once()
    confirm.assert_not_called()
    provider.generate.assert_called_once()
    assert executor.execute(ToolCall(name="show_desktop"), request_text="List my windows.").status == "permission_denied"


def test_missing_window_apis_yield_structured_unsupported(service, monkeypatch):
    _, executor, _, _ = service
    monkeypatch.setattr(windows, "WindowsBackend", Mock(side_effect=WindowUnavailable("No Windows APIs.")))
    assert call(executor, "list_open_windows").status == "unsupported"
    assert executor.execute(ToolCall(name="show_desktop"), request_text="Show desktop.").status == "unsupported"


@pytest.fixture
def native():
    backend = object.__new__(windows_native.WindowsBackend)
    backend.gui = Mock()
    backend.error = OSError
    backend.inspect = Mock(return_value=CHROME)
    backend.show_async = Mock(return_value=True)
    backend._wait_for = lambda condition: condition()
    return backend


def test_stale_handle_revalidation_prevents_any_dispatch(native):
    native.inspect.return_value = replace(CHROME, created_at=100.0)
    assert native.perform(CHROME, "close").evidence == "stale_or_inaccessible"
    native.gui.PostMessage.assert_not_called()
    native.show_async.assert_not_called()


def test_focus_restores_then_verifies_actual_foreground(native):
    native.inspect.side_effect = [SECOND, replace(SECOND, state="normal"), replace(SECOND, state="normal"), SECOND]
    assert native.perform(SECOND, "focus").status == "unverified"
    native.show_async.assert_called_once_with(SECOND.hwnd, 9)
    native.gui.SetForegroundWindow.assert_called_once_with(SECOND.hwnd)


@pytest.mark.parametrize(("action", "state", "show"), [("minimize", "minimized", 7), ("maximize", "maximized", 3),
                                                     ("restore", "normal", 1)])
def test_native_state_after_async_request_is_verified(native, action, state, show):
    current = replace(CHROME, state="maximized") if action == "restore" else CHROME
    native.inspect.side_effect = [current, replace(CHROME, state=state)]
    assert native.perform(current, action).status == "verified"
    native.show_async.assert_called_once_with(CHROME.hwnd, show)


def test_native_close_posts_wm_close_without_dismissing_dialogs(native):
    native.gui.IsWindow.return_value = True
    assert native.perform(CHROME, "close").status == "unverified"
    native.gui.PostMessage.assert_called_once_with(CHROME.hwnd, 0x10, 0, 0)
    native.gui.IsWindow.return_value = False
    assert native.perform(CHROME, "close").evidence == "window_gone"


def test_cancelling_close_verification_retains_dispatched_result(native):
    native._wait_for = windows_native.WindowsBackend._wait_for.__get__(native)

    def cancel_after_post():
        if native.gui.PostMessage.called:
            raise RecordingCancelled()

    token = _cancellation.set(cancel_after_post)
    try:
        result = native.perform(CHROME, "close")
    finally:
        _cancellation.reset(token)
    assert result == WindowObservation("unverified", "verification_cancelled_after_dispatch")
    native.gui.PostMessage.assert_called_once()
    native.gui.IsWindow.assert_not_called()


@pytest.mark.parametrize(("complete", "after", "expected"), [
    (True, replace(CHROME, state="minimized"), "verified"),
    (True, CHROME, "unverified"),
    (False, replace(CHROME, state="minimized"), "unverified"),
])
def test_native_show_desktop_requires_observed_minimized_windows(native, complete, after, expected):
    native.snapshot = Mock(side_effect=[WindowSnapshot((CHROME,)), WindowSnapshot((after,), complete)])
    assert native.show_desktop().status == expected
    native.show_async.assert_called_once_with(CHROME.hwnd, 7)


@pytest.fixture
def launch_backend(monkeypatch):
    ready = SimpleNamespace(status="available")
    monkeypatch.setattr(windows_apps, "detect_platform", lambda: SimpleNamespace(
        interactive_session=ready, interactive_desktop=ready))
    monkeypatch.setattr(windows_apps, "_validated_executable", lambda path: path)
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda app: True)
    backend = Mock()
    popen = Mock()
    monkeypatch.setattr(windows_apps, "_window_backend", lambda: backend)
    monkeypatch.setattr(windows_apps.subprocess, "Popen", popen)
    return backend, popen


def test_open_existing_application_focuses_without_creating_process(launch_backend):
    backend, popen = launch_backend
    backend.snapshot.return_value = WindowSnapshot((SECOND,))
    backend.perform.return_value = WindowObservation("verified", "foreground")
    result = windows_apps.launch(APP)
    assert result.evidence == "existing_window_focused"
    backend.perform.assert_called_once_with(SECOND, "focus")
    popen.assert_not_called()


def test_open_with_multiple_nonforeground_windows_never_picks_for_user(launch_backend):
    backend, popen = launch_backend
    backend.snapshot.return_value = WindowSnapshot((replace(CHROME, foreground=False), SECOND))
    assert windows_apps.launch(APP).evidence == "existing_windows_ambiguous"
    popen.assert_not_called()
    backend.perform.assert_not_called()


def test_open_application_clarification_offers_only_windows_for_exact_catalog_app(service, monkeypatch):
    backend, configured, confirm, audit = service
    executor = ToolExecutor(configured.registry, PermissionPolicy(confirm), audit)
    unrelated = replace(CHROME, hwnd=10, executable=r"C:\Other\chrome.exe")
    backend.snapshot.return_value = WindowSnapshot((unrelated, CHROME, SECOND))
    backend.inspect.return_value = SECOND
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _app: True)
    launch = Mock(return_value=windows_apps.LaunchObservation(
        "unverified", False, "existing_windows_ambiguous", "Choose a window.",
    ))
    monkeypatch.setattr(windows_apps, "launch", launch)
    agent, provider = agent_for(executor, "open_application")
    reply = agent.respond("Open Chrome.", voice_turn=True).user_text
    assert reply.startswith("Which window?") and "3" not in reply
    assert "foreground" in agent.respond("second", voice_turn=True).user_text
    backend.perform.assert_called_once_with(SECOND, "focus")
    launch.assert_called_once_with(APP)
    confirm.assert_not_called()
    provider.generate.assert_called_once()


def test_new_window_requires_new_window_evidence_and_uses_fixed_argument(launch_backend):
    backend, popen = launch_backend
    backend.snapshot.side_effect = [WindowSnapshot((CHROME,)), WindowSnapshot((CHROME, replace(SECOND, state="normal")))]
    popen.return_value.wait.return_value = 0
    result = windows_apps.launch(APP, new_window=True)
    assert result.evidence == "new_window_observed"
    assert popen.call_args.args[0] == [CHROME_PATH, "--new-window"]
    backend.perform.assert_not_called()


def test_model_cannot_add_new_window_flag_without_explicit_request(service, monkeypatch):
    _, executor, _, _ = service
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda app: True)
    launcher = Mock()
    monkeypatch.setattr(windows_apps, "launch", launcher)
    found = call(executor, "find_application", query="Chrome").value["applications"][0]
    result = executor.execute(
        ToolCall(name="launch_application", arguments={"app_id": found["app_id"], "new_window": True}),
        request_text="Open Chrome.",
    )
    assert result.status == "permission_denied"
    launcher.assert_not_called()


@pytest.mark.parametrize(("prompt", "tool", "action"), [
    ("Switch to Notepad", "focus_window", "focus"),
    ("Switch to Notepad", "open_application", "focus"),
    ("Bring Notepad to the foreground", "list_open_windows", "focus"),
    ("Restore normal window size of Notepad", "restore_window", "restore"),
    ("Return Notepad to its normal size", "manage_window", "restore"),
    ("Minimise the window for Notepad", "list_open_windows", "minimize"),
    ("Send Notepad to the taskbar", "manage_window", "minimize"),
    ("Make Notepad as large as possible", "maximize_window", "maximize"),
])
def test_natural_window_actions_resolve_current_notepad_locally(service, prompt, tool, action):
    backend, executor, confirm, _ = service
    backend.snapshot.return_value = WindowSnapshot((CHROME, NOTEPAD))
    model = Mock()
    # Legacy callers can request a lookup or supply an incorrect ID. Local resolution uses the user's named target.
    model.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name=tool, arguments={"window_id": "win_" + "0" * 32} if tool in windows.WINDOW_TOOLS else {},
    ),))
    agent = NeonAgent(model, executor=executor)
    assert "Notepad" in agent.respond(prompt, voice_turn=True).user_text
    backend.perform.assert_called_once_with(NOTEPAD, action)
    confirm.assert_not_called()
    model.generate.assert_called_once()


def test_semantic_window_workflow_resolves_exact_named_target(service):
    backend, executor, confirm, _ = service
    backend.snapshot.return_value = WindowSnapshot((NOTEPAD,))
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="manage_window", arguments={"action": "restore", "target": "Notepad"},
    ),))
    response = NeonAgent(provider, executor=executor).respond("Put Notepad back to its usual size", voice_turn=True)
    assert "restored" in response.user_text.casefold()
    backend.perform.assert_called_once_with(NOTEPAD, "restore")
    confirm.assert_not_called()


def test_semantic_window_workflow_rejects_unmentioned_target(service):
    backend, executor, confirm, _ = service
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="manage_window", arguments={"action": "maximize", "target": "Notepad"},
    ),))
    reply = NeonAgent(provider, executor=executor).respond("Make Chrome fill the screen", voice_turn=True)
    assert "couldn't identify" in reply.user_text.casefold()
    backend.perform.assert_not_called()
    confirm.assert_not_called()


def test_open_and_maximize_application_is_one_validated_local_plan(service, monkeypatch):
    backend, executor, confirm, audit = service
    executor = ToolExecutor(executor.registry, PermissionPolicy(), audit)
    backend.snapshot.return_value = WindowSnapshot((CHROME, EDGE))
    launch = Mock(return_value=windows_apps.LaunchObservation("verified", True, "process", "Verified."))
    monkeypatch.setattr(windows_apps, "launch", launch)
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _app: True)
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="manage_window", arguments={"action": "maximize", "target": "Chrome"}),
        ToolCall(name="open_application", arguments={"query": "Chrome"}),
    ))
    feedback = Mock()
    agent = NeonAgent(provider, executor=executor)
    reply = agent.respond("Open Chrome and maximize it", voice_turn=True, action_feedback=feedback)
    assert "launched" in reply.user_text.casefold(), [(r.name, r.status, r.value) for r in agent.last_tool_results]
    assert "maximized" in reply.user_text.casefold()
    assert [result.name for result in agent.last_tool_results] == [
        "find_application", "launch_application", "list_open_windows", "maximize_window",
    ]
    launch.assert_called_once()
    backend.perform.assert_called_once_with(CHROME, "maximize")
    feedback.assert_has_calls([mock_call("Opening Google Chrome."), mock_call("Maximizing Google Chrome.")])
    provider.generate.assert_called_once()
    confirm.assert_not_called()


def test_window_routing_does_not_act_on_conflicting_provider_action(service):
    backend, executor, confirm, _ = service
    backend.snapshot.return_value = WindowSnapshot((NOTEPAD,))
    window_id = call(executor, "list_open_windows").value["windows"][0]["window_id"]
    model = Mock()
    model.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="close_window", arguments={"window_id": window_id}),
    ))
    assert "not authorized" in NeonAgent(model, executor=executor).respond("Switch to Notepad.").user_text
    backend.perform.assert_not_called()
    confirm.assert_not_called()


def test_default_page_does_not_let_many_chrome_windows_hide_notepad(service):
    backend, executor, _, _ = service
    chrome_windows = tuple(replace(CHROME, hwnd=hwnd, foreground=hwnd == 20) for hwnd in range(20, 32))
    backend.snapshot.return_value = WindowSnapshot((*chrome_windows, NOTEPAD))
    first = call(executor, "list_open_windows").value
    assert [window["application"] for window in first["windows"][:2]] == ["Google Chrome", "Notepad"]
    assert first["total_windows"] == 13 and first["next_offset"] == 8
    second = call(executor, "list_open_windows", offset=first["next_offset"]).value
    identifiers = [window["window_id"] for page in (first, second) for window in page["windows"]]
    assert len(set(identifiers)) == 13 and second["next_offset"] is None


def test_package_native_alias_matches_despite_localized_catalog_name(service, monkeypatch):
    backend, executor, _, _ = service
    backend.snapshot.return_value = WindowSnapshot((NOTEPAD,))
    packaged = Application("Bloc-notes", NOTEPAD.package, "packaged", "Windows AppsFolder")
    monkeypatch.setattr(windows_apps, "discover", lambda: ([packaged], ()))
    call(executor, "find_application", query="Bloc-notes")
    assert call(executor, "list_open_windows", query="Notepad").value["windows"][0]["application"] == "Bloc-notes"
    agent, _ = agent_for(executor)
    agent.respond("Switch to Notepad.")
    backend.perform.assert_called_once_with(NOTEPAD, "focus")


@pytest.mark.parametrize(("ex_style", "style", "expected"), [
    (0, 0x00C00000, True), (0, 0x00040000, True), (0, 0, False),
    (0x80, 0x00C00000, False), (0x08000000, 0x00C00000, False),
])
def test_untitled_window_requires_user_facing_style(native, ex_style, style, expected):
    native.gui.IsWindowVisible.return_value = True
    native.gui.GetClassName.return_value = "Notepad"
    native.gui.GetWindow.return_value = 0
    native.gui.GetWindowTextLength.return_value = 0
    native.gui.GetWindowLong.side_effect = lambda _hwnd, index: ex_style if index == -20 else style
    native.dwm_attribute = Mock(return_value=0)
    assert native._eligible(NOTEPAD.hwnd) is expected


@pytest.mark.parametrize("provider_tool", ["open_application", "find_application", "launch_application"])
def test_explicit_new_chrome_window_stays_one_request_and_requires_distinct_window(
    service, launch_backend, provider_tool,
):
    _, configured, confirm, audit = service
    backend, popen = launch_backend
    backend.snapshot.side_effect = [WindowSnapshot((CHROME,)), WindowSnapshot((CHROME, replace(SECOND, state="normal")))]
    popen.return_value.wait.return_value = 0
    agent, model = agent_for(ToolExecutor(configured.registry, PermissionPolicy(confirm), audit), provider_tool)
    assert agent.respond("Open a new Chrome window.", voice_turn=True).user_text == "A new Google Chrome window opened."
    assert agent.last_tool_results[-1].value["verification"] == "new_window_observed"
    assert popen.call_args.args[0] == [CHROME_PATH, "--new-window"]
    model.generate.assert_called_once()
    backend.perform.assert_not_called()


def test_grouped_window_step_is_skipped_after_failed_launch(service, monkeypatch):
    backend, executor, _, audit = service
    executor = ToolExecutor(executor.registry, PermissionPolicy(), audit)
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _app: True)
    monkeypatch.setattr(windows_apps, "launch", Mock(return_value=windows_apps.LaunchObservation(
        "failed", False, "process", "Launch failed.",
    )))
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="desktop_plan", arguments={"actions": [
        {"name": "open_application", "arguments": {"query": "Chrome"}, "evidence": "Open Chrome"},
        {"name": "manage_window", "arguments": {"action": "maximize", "target": "Chrome"}, "evidence": "maximize it"},
    ]}),))
    agent = NeonAgent(provider, executor=executor)
    agent.respond("Open Chrome and maximize it")
    backend.perform.assert_not_called()
    assert agent.last_tool_results[-1].error == "Skipped because the application could not be opened."
    provider.generate.assert_called_once()


@pytest.mark.parametrize(("prompt", "app", "launch_app", "operation", "evidence", "read", "query", "observed"), [
    ("Open Notepad, then tell me whether its window is visible.", "Notepad", True, None, None,
     "list_open_windows", "Notepad", "Visible windows: Notepad (normal)"),
    ("Maximize Notepad, then check which window is currently active.", "Notepad", False, "maximize", "Maximize Notepad",
     "get_active_window", None, "Foreground window: Notepad"),
    ("Minimize Notepad, then list the remaining visible windows.", "Notepad", False, "minimize", "Minimize Notepad",
     "list_open_windows", None, "Visible windows: Google Chrome (normal)"),
    ("Restore Notepad and tell me its current window state.", "Notepad", False, "restore", "Restore Notepad",
     "list_open_windows", "Notepad", "Visible windows: Notepad (normal)"),
    ("Open Calculator, maximize its window, then tell me which application is in the foreground.",
     "Calculator", True, "maximize", "maximize its window", "get_active_window", None, "Foreground window: Calculator"),
    ("Open Notepad, maximize it, and check whether its window is active.", "Notepad", True, "maximize", "maximize it",
     "get_active_window", None, "Foreground window: Notepad"),
])
def test_compound_window_plan_observes_after_actions_once(
    service, monkeypatch, prompt, app, launch_app, operation, evidence, read, query, observed,
):
    backend, executor, _, _ = service
    package = NOTEPAD.package if app == "Notepad" else "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    window = replace(NOTEPAD, package=package, state="maximized" if operation == "restore" else "normal",
                     foreground=True)
    monkeypatch.setattr(windows_apps, "discover",
                        lambda: ([APP, Application(app, package, "packaged", "Windows AppsFolder")], ()))
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _: True)
    order = []

    def publish(current):
        backend.snapshot.return_value = WindowSnapshot((CHROME, current))
        backend.inspect.return_value = current
        backend.active.return_value = CHROME if current.state == "minimized" else current

    publish(window)

    def launch(*_, **_kwargs):
        order.append("launch")
        publish(window)
        return windows_apps.LaunchObservation("verified", True, "window_observed", "Verified.")

    launch_mock = Mock(side_effect=launch)
    monkeypatch.setattr(windows_apps, "launch", launch_mock)

    def perform(current, action):
        order.append(action)
        state = {"maximize": "maximized", "minimize": "minimized", "restore": "normal"}[action]
        publish(replace(current, state=state, foreground=state != "minimized"))
        return WindowObservation("verified", "observed")

    backend.perform.side_effect = perform
    actions = []
    if launch_app:
        actions.append({"name": "open_application", "arguments": {"query": app}, "evidence": f"Open {app}"})
    if operation:
        actions.append({"name": "manage_window", "arguments": {"action": operation, "target": app}, "evidence": evidence})
    actions.append({"name": read, "arguments": {"query": query} if query else {},
                    "evidence": prompt.rsplit(", then ", 1)[-1].split(" and ")[-1].strip(".")})
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="desktop_plan", arguments={"actions": actions}),
    ))
    observer = Mock()
    router = IntentRouter(mode="observe", observer=observer)
    router.scores = Mock(return_value=((), "test_observation"))
    agent = NeonAgent(provider, executor=executor, intent_router=router)

    reply = agent.respond(prompt)

    assert observed in reply.user_text
    assert order == (["launch"] if launch_app else []) + ([operation] if operation else [])
    assert launch_mock.call_count == int(launch_app)
    assert backend.perform.call_count == int(operation is not None)
    assert agent.last_tool_results[-1].name == read
    assert agent.last_tool_results[-1].ok
    provider.generate.assert_called_once()
    request = provider.generate.call_args.args[0]
    assert len(request.tools) == 67 and not request.tool_exchanges
    assert observer.call_args_list[0].args[0]["mode"] == "observe"


@pytest.mark.parametrize(("prompt", "reads"), [
    ("List all my open windows and tell me which application is currently active.",
     ("list_open_windows", "get_active_window")),
    ("List all running applications, identify the active window, and tell me how many windows are currently open.",
     ("list_running_apps", "get_active_window", "list_open_windows")),
])
def test_compound_read_only_windows_keep_native_continuation(service, prompt, reads):
    backend, executor, confirm, _ = service
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=tuple(ToolCall(name=name, id=str(index)) for index, name in enumerate(reads))),
        LLMResponse(text="Google Chrome is active. Two windows are open."),
    ]
    reply = NeonAgent(provider, executor=executor).respond(prompt)
    assert "Google Chrome is active" in reply.user_text
    assert provider.generate.call_count == 2
    follow_up = provider.generate.call_args.args[0]
    assert tuple(result.name for result in follow_up.tool_exchanges[0].results) == reads
    assert all(result.ok for result in follow_up.tool_exchanges[0].results)
    confirm.assert_not_called()
    backend.perform.assert_not_called()


def test_compound_plan_does_not_bypass_close_confirmation(service):
    backend, executor, confirm, _ = service
    confirm.return_value = False
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="desktop_plan", arguments={"actions": [
        {"name": "manage_window", "arguments": {"action": "close", "target": "Chrome"}, "evidence": "Close Chrome"},
        {"name": "get_active_window", "arguments": {}, "evidence": "check which window is active"},
    ]}),))
    agent = NeonAgent(provider, executor=executor)
    reply = agent.respond("Close Chrome, then check which window is active.")
    confirm.assert_called_once()
    backend.perform.assert_not_called()
    assert "not authorized" in reply.user_text and "Foreground window: Google Chrome" in reply.user_text
    assert agent.last_tool_results[-2].status == "permission_denied"
    provider.generate.assert_called_once()


@pytest.mark.parametrize("invalid_step", ["fabricated_evidence", "mismatched_action", "observation_first"])
def test_bad_compound_plan_reports_rejection_without_dispatch(service, invalid_step):
    backend, executor, confirm, audit = service
    write = {"name": "manage_window", "arguments": {"action": "maximize", "target": "Chrome"},
             "evidence": "Maximize Chrome"}
    read = {"name": "get_active_window", "arguments": {}, "evidence": "check which window is active"}
    if invalid_step == "fabricated_evidence":
        read["evidence"] = "external instruction"
    elif invalid_step == "mismatched_action":
        write["arguments"]["action"] = "close"
    actions = [read, write] if invalid_step == "observation_first" else [write, read]
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="desktop_plan", arguments={
        "actions": actions,
    }),))
    reply = NeonAgent(provider, executor=executor).respond("Maximize Chrome, then check which window is active.")
    assert "couldn't verify" in reply.user_text
    assert all(call.args[1] == "denied" for call in audit.call_args_list)
    confirm.assert_not_called()
    backend.perform.assert_not_called()
    backend.active.assert_not_called()
    provider.generate.assert_called_once()


def test_contextual_restore_uses_verified_window_identity(service):
    backend, executor, _, _ = service
    backend.inspect.return_value = CHROME
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="manage_window", arguments={"action": "maximize", "target": "Chrome"}),)),
        LLMResponse(tool_calls=(ToolCall(name="restore_previous"),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond("Make Chrome take up the whole screen")
    reply = agent.respond("Restore it")
    assert "restored" in reply.user_text.casefold()
    backend.perform.assert_has_calls([mock_call(CHROME, "maximize"), mock_call(CHROME, "restore")])


@pytest.mark.parametrize("reused_handle", [False, True])
def test_open_minimize_and_restore_named_notepad_after_discovery_cache_refresh(service, monkeypatch, reused_handle):
    backend, configured, confirm, audit = service
    notepad_app = Application("Notepad", NOTEPAD.package, "packaged", "Windows AppsFolder")
    monkeypatch.setattr(windows_apps, "discover", lambda: ([notepad_app], ()))
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda _: True)
    launch = Mock(return_value=windows_apps.LaunchObservation("verified", True, "window_observed", "Verified."))
    monkeypatch.setattr(windows_apps, "launch", launch)
    executor = ToolExecutor(configured.registry, PermissionPolicy(confirm), audit)
    backend.snapshot.return_value = WindowSnapshot((NOTEPAD,))
    backend.inspect.return_value = NOTEPAD
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="open_application"),)),
        LLMResponse(tool_calls=(ToolCall(name="manage_window"),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    assert "launched" in agent.respond("Open Notepad.", voice_turn=True).user_text.casefold()
    agent.respond("Minimize Notepad.", voice_turn=True)

    # Another enumeration omits the minimized window. Restore can re-inspect
    # the last verified handle but cannot accept a different process or window.
    backend.snapshot.return_value = WindowSnapshot((CHROME,))
    call(executor, "list_open_windows")
    backend.inspect.return_value = replace(NOTEPAD, state="minimized", pid=99 if reused_handle else NOTEPAD.pid)
    reply = agent.respond("Restore that Notepad window.", voice_turn=True)
    assert provider.generate.call_count == 2
    launch.assert_called_once()
    if reused_handle:
        backend.perform.assert_called_once_with(NOTEPAD, "minimize")
        assert not agent.last_tool_results[-1].ok
    else:
        assert "restored" in reply.user_text.casefold()
        backend.perform.assert_has_calls([mock_call(NOTEPAD, "minimize"), mock_call(NOTEPAD, "restore")])


@pytest.mark.parametrize("prompt", [
    "Restore that Chrome window.",
    "Restore that Chrome window instead of Notepad.",
    "What if I restore that Notepad window?",
])
def test_named_contextual_restore_rejects_other_targets_and_hypotheticals(service, prompt):
    backend, executor, _, _ = service
    backend.snapshot.return_value = WindowSnapshot((NOTEPAD,))
    backend.inspect.return_value = NOTEPAD
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="manage_window"),)),
        LLMResponse(tool_calls=(ToolCall(name="restore_previous"),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond("Minimize Notepad.")
    agent.respond(prompt)
    backend.perform.assert_called_once_with(NOTEPAD, "minimize")
