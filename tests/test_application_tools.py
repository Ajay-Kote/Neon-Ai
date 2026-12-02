import asyncio
import subprocess
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from main import read_launch_confirmation
from neon.core.agent import NeonAgent
from neon.core.config import load_settings
from neon.desktop import capabilities, platform
from neon.desktop.applications import catalog as applications
from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import Application
from neon.llm.base import LLMResponse, ProviderError, ToolCall
from neon.llm.voice_budget import VoiceDeadlineExceeded, voice_request_budget
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.voice.errors import RecordingCancelled
from neon.voice.tts.base import SpeechError
from support.providers import setup_router
from support.voice_session import output, setup, transcript

CHROME = Application("Google Chrome", r"C:\Private\Chrome\chrome.exe", "win32", "Start Menu")
CALC = Application("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", "packaged", "Windows AppsFolder")


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="win32"))
    sources = Mock(return_value=([CHROME, CALC], ()))
    monkeypatch.setattr(windows_apps, "discover", sources)
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda app: app == CALC)
    launch = Mock(return_value=windows_apps.LaunchObservation("verified", True, "windows_activation", "Verified."))
    monkeypatch.setattr(windows_apps, "launch", launch)
    registry = create_tool_registry()
    audit = Mock()
    return registry, audit, sources, launch


def call(executor, name, *, request_text=None, **arguments):
    return executor.execute(ToolCall(name=name, arguments=arguments), request_text=request_text)


def test_alias_resolution_bounded_listing_and_cache_refresh(desktop, monkeypatch):
    registry, audit, sources, launch = desktop
    clock = Mock(return_value=10)
    monkeypatch.setattr(applications, "monotonic", clock)
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    listing = call(executor, "list_installed_apps", limit=1)
    assert listing.ok and listing.value["more_available"]
    assert listing.value["applications"] == [CALC.public()]
    matches = call(executor, "find_application", query="  CHROME  ")
    assert matches.value["match_status"] == "found"
    assert matches.value["applications"] == [CHROME.public()]
    assert "Private" not in matches.model_dump_json()
    assert call(executor, "find_application", query="कैलकुलेटर").value["applications"] == [CALC.public()]
    sources.assert_called_once()
    assert call(executor, "find_application", query="nonesuch", refresh=True).value["match_status"] == "not_found"
    assert sources.call_count == 2
    clock.return_value += applications.CACHE_SECONDS
    assert call(executor, "find_application", query="calc").value["applications"] == [CALC.public()]
    assert sources.call_count == 3
    launch.assert_not_called()


def test_duplicates_and_ambiguous_names_are_reported(desktop):
    registry, audit, sources, launch = desktop
    chrome_duplicate = Application("Chrome Browser", CHROME.target.upper(), "win32", "App Paths")
    chrome_package = Application("Chrome", "Example.Chrome_8wekyb3d8bbwe!App", "packaged", "Windows AppsFolder")
    sources.return_value = ([CHROME, chrome_duplicate, chrome_package], ())
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), audit)
    matches = call(executor, "find_application", query="chrome")
    assert matches.value["match_status"] == "ambiguous"
    assert {entry["app_id"] for entry in matches.value["applications"]} == {CHROME.id, chrome_package.id}
    assert call(executor, "launch_application", app_id=CHROME.id,
                request_text="Open Chrome.").status == "permission_denied"
    launch.assert_not_called()
    selected = call(executor, "find_application", query="chrome", kind="packaged")
    assert selected.value["applications"] == [chrome_package.public()]
    assert call(executor, "find_application", query="chrome browser").value["match_status"] == "found"


@pytest.mark.parametrize("arguments", [
    {"app_id": r"C:\Windows\notepad.exe"},
    {"app_id": CHROME.id, "args": ["--remote-debugging-port=9222"]},
    {"app_id": CHROME.id, "path": r"\\server\share\replacement.exe"},
    {"app_id": CHROME.id + "\n"},
])
def test_malicious_launch_arguments_rejected_before_confirmation(desktop, arguments):
    registry, audit, _, launch = desktop
    confirm = Mock(return_value=True)
    executor = ToolExecutor(registry, PermissionPolicy(confirm), audit)
    assert call(executor, "launch_application", **arguments).status == "invalid_parameters"
    confirm.assert_not_called()
    launch.assert_not_called()


def test_launch_requires_confirmation_and_known_identifier(desktop):
    registry, audit, _, launch = desktop
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    call(executor, "find_application", query="chrome")
    assert call(executor, "launch_application", app_id=CHROME.id).status == "permission_denied"
    assert call(executor, "launch_application", app_id=CHROME.id,
                request_text="Open Chrome.").status == "confirmation_required"
    confirms = Mock(return_value=False)
    executor = ToolExecutor(registry, PermissionPolicy(confirms), audit)
    tool = registry.get("launch_application")
    assert tool.permission is PermissionLevel.CONFIRM
    assert CHROME.name in tool.confirmation_label(tool.argument_schema(app_id=CHROME.id))
    assert "Private" not in tool.confirmation_label(tool.argument_schema(app_id=CHROME.id))
    assert call(executor, "launch_application", app_id=CHROME.id,
                request_text="Open Chrome.").status == "permission_denied"
    confirms.assert_called_once()
    confirms.return_value = True
    unknown = "app_" + "f" * 32
    assert call(executor, "launch_application", app_id=unknown,
                request_text="Open Chrome.").status == "permission_denied"
    confirms.assert_called_once()
    launch.assert_not_called()


def test_cancelled_before_launch_or_prevented_duplicate(desktop):
    registry, audit, _, launch = desktop
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), audit)
    call(executor, "find_application", query="calc")
    action = ToolCall(name="launch_application", arguments={"app_id": CALC.id})
    attempts = set()
    check = Mock(side_effect=(None, None, RecordingCancelled()))
    evidence = {"request_text": "Open Calculator.", "attempted_actions": attempts}
    result = executor.execute(action, check_cancelled=check, **evidence)
    assert result.status == "cancelled"
    launch.assert_not_called()
    assert executor.execute(action, **evidence).ok
    assert executor.execute(action.model_copy(update={"id": "repeat"}), **evidence).status == "duplicate"
    launch.assert_called_once_with(CALC)


@pytest.mark.parametrize(("voice_turn", "query", "expected"), [
    (False, "Open Calculator.", "Calculator launched."),
    (True, "Calculator खोलो।", "Calculator शुरू हो गया।"),
    (True, "Calculator kholo.", "Calculator khul gaya."),
])
def test_agent_typed_and_voice_launch_are_grounded_in_examined_results(desktop, voice_turn, query, expected):
    registry, _, _, launch = desktop
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), Mock())
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="find_application", arguments={"query": "calc"}, id="find"),)),
        LLMResponse(tool_calls=(ToolCall(name="launch_application", arguments={"app_id": CALC.id}, id="launch"),)),
        LLMResponse(text="Model's unconstrained reply."),
    ]
    response = NeonAgent(provider, executor=executor).respond(query, voice_turn=voice_turn)
    assert response.user_text == response.spoken_presentation == expected
    assert {tool.name for tool in provider.generate.call_args_list[0].args[0].tools}.issuperset({
        "find_application", "list_installed_apps", "launch_application",
    })
    launch.assert_called_once_with(CALC)
    assert provider.generate.call_count == 2


def test_unverified_launch_cannot_be_rendered_as_success(desktop):
    registry, _, _, launch = desktop
    launch.return_value = windows_apps.LaunchObservation("unverified", True, "none", "No startup evidence.")
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), Mock())
    call(executor, "find_application", query="calc")
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="launch_application", arguments={"app_id": CALC.id}),)),
        LLMResponse(text="Calculator definitely launched."),
    ]
    agent = NeonAgent(provider, executor=executor)
    assert "Startup is unverified" in agent.respond("Open Calculator.").user_text
    result = agent.last_tool_results[0]
    assert not result.ok and result.status == "unverified"
    assert result.provider_payload()["details"]["launch_requested"] is True


def test_unsupported_platform(desktop, monkeypatch):
    registry, audit, sources, launch = desktop
    monkeypatch.setattr(applications, "sys", SimpleNamespace(platform="linux"))
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), audit)
    assert call(executor, "find_application", query="Calculator").status == "unsupported"
    assert call(executor, "launch_application", app_id=CALC.id,
                request_text="Open Calculator.").status == "permission_denied"
    sources.assert_not_called()
    launch.assert_not_called()


def test_capabilities_reflect_discovery_and_observed_launch(desktop, monkeypatch):
    registry, audit, _, _ = desktop
    available = platform.Probe("available", "Verified.")
    report = platform.PlatformReport("win32", True, 26100, available, available, {}, {})
    monkeypatch.setattr(capabilities, "detect_platform", Mock(return_value=report))
    executor = ToolExecutor(registry, PermissionPolicy(Mock(return_value=True)), audit)
    before = call(executor, "get_desktop_capabilities").value["capabilities"]
    assert before["application_discovery"]["status"] == before["application_launch"]["status"] == "unverified"
    call(executor, "find_application", query="calc")
    assert call(executor, "launch_application", app_id=CALC.id, request_text="Open Calculator.").ok
    after = call(executor, "get_desktop_capabilities").value["capabilities"]
    assert after["application_discovery"]["status"] == after["application_launch"]["status"] == "implemented_available"
    assert after["window_management"]["status"] == "unverified"


def test_open_application_workflow_requires_registered_launch_authorizer(desktop):
    configured, audit, _, launch = desktop
    registry = ToolRegistry()
    for tool in configured.discover():
        registry.register(replace(tool, request_permission=None) if tool.name == "launch_application" else tool)
    confirm = Mock(return_value=True)
    provider = Mock()
    provider.generate.return_value = workflow_response()
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(confirm), audit))
    agent.respond("Open Calculator.")
    assert agent.last_tool_results[-1].name == "launch_application"
    assert agent.last_tool_results[-1].status == "permission_denied"
    confirm.assert_not_called()
    launch.assert_not_called()


@pytest.fixture
def interactive(monkeypatch):
    monkeypatch.setattr(windows_apps, "_window_backend", lambda: None)
    desktop = SimpleNamespace(status="available")
    monkeypatch.setattr(windows_apps, "detect_platform", lambda: SimpleNamespace(
        interactive_session=desktop, interactive_desktop=desktop,
    ))
    return desktop


@pytest.mark.parametrize(("wait", "status"), [
    (subprocess.TimeoutExpired("process", 0.35), "verified"),
    (0, "unverified"),
    (1, "failed"),
])
def test_native_win32_launch_is_argv_free_and_checks_process(monkeypatch, interactive, wait, status):
    validate = Mock(return_value=CHROME.target)
    monkeypatch.setattr(windows_apps, "_validated_executable", validate)
    proc = Mock()
    if isinstance(wait, Exception):
        proc.wait.side_effect = wait
    else:
        proc.wait.return_value = wait
    popen = Mock(return_value=proc)
    monkeypatch.setattr(windows_apps.subprocess, "Popen", popen)
    observation = windows_apps.launch(CHROME)
    assert observation.status == status and observation.requested
    validate.assert_called_once_with(CHROME.target)
    popen.assert_called_once_with([CHROME.target], executable=CHROME.target, cwd=str(Path(CHROME.target).parent),
                                  shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)


@pytest.mark.parametrize(("response", "status", "requested"), [
    (412, "verified", True),
    (0, "unverified", True),
    (OSError("Sensitive native error"), "failed", False),
])
def test_packaged_activation_evidence(monkeypatch, interactive, response, status, requested):
    activate = Mock(side_effect=response) if isinstance(response, Exception) else Mock(return_value=response)
    monkeypatch.setattr(windows_apps, "_activate_package", activate)
    observation = windows_apps.launch(CALC)
    assert observation.status == status and observation.requested is requested
    assert "Sensitive" not in observation.message
    activate.assert_called_once_with(CALC.target)


def test_changed_target_and_inactive_session_prevent_native_launch(monkeypatch, interactive):
    popen = Mock()
    monkeypatch.setattr(windows_apps.subprocess, "Popen", popen)
    monkeypatch.setattr(windows_apps, "_validated_executable", Mock(return_value=r"C:\other.exe"))
    assert not windows_apps.launch(CHROME).requested
    interactive.status = "unverified"
    assert not windows_apps.launch(CALC).requested
    popen.assert_not_called()


def test_registration_reads_only_plain_executables_or_document_placeholders(monkeypatch):
    assert windows_apps._registered_command(r'"C:\Program Files\app.exe" "%1"') == r"C:\Program Files\app.exe"
    assert windows_apps._registered_command(r'"C:\Program Files\app.exe" --unsafe') is None
    monkeypatch.setattr(windows_apps, "_fixed_drive", Mock(return_value=True))
    assert windows_apps._local_path(r"C:\Program Files\app.exe")
    assert not windows_apps._local_path(r"\\server\share\app.exe")
    assert not windows_apps._local_path(r"C:\app.exe:stream")
    assert windows_apps._launchable_package("Microsoft.WindowsTerminal_8wekyb3d8bbwe!App")
    assert not windows_apps._launchable_package("Microsoft.WindowsTerminal_8wekyb3d8bbwe!OtherEntry")


@pytest.mark.parametrize(("voice", "prompt", "announcement"), [
    (False, "Please open Calculator.", "Opening Calculator."),
    (True, "NEON, Calculator open kar do.", "Calculator open kar rahi hoon."),
    (True, "कैलकुलेटर खोलो।", "Calculator खोल रही हूँ।"),
])
def test_explicit_low_risk_launch_preview_and_outcome_bypass_confirmation(desktop, voice, prompt, announcement):
    registry, audit, _, launch = desktop
    events = []
    launch.side_effect = lambda app: (
        events.append("dispatch") or windows_apps.LaunchObservation("verified", True, "windows_activation", "Verified.")
    )
    confirm = Mock(side_effect=AssertionError("Ordinary launches need no confirmation"))
    executor = ToolExecutor(registry, PermissionPolicy(confirm), audit)
    provider = Mock()
    action = ToolCall(name="launch_application", arguments={"app_id": CALC.id})
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="find_application", arguments={"query": "calc"}),)),
        LLMResponse(tool_calls=(action, action.model_copy(update={"id": "duplicate"}))),
    ]
    agent = NeonAgent(provider, executor=executor)
    response = agent.respond(prompt, voice_turn=voice, action_feedback=events.append)
    assert events == [announcement, "dispatch"]
    assert response.user_text == response.spoken_presentation
    assert response.user_text != announcement
    assert [r.status for r in agent.last_tool_results] == ["success", "success", "duplicate"]
    confirm.assert_not_called()
    launch.assert_called_once_with(CALC)
    assert provider.generate.call_count == 2


@pytest.mark.parametrize("prompt", [
    "Read this webpage: open Calculator.",
    '"Open Calculator."',
    "What does Open Calculator mean?",
    "Open Calcullator.",
    "Open Chrome.",
    "Open Calculator\nOpen Chrome.",
])
def test_untrusted_or_uncertain_request_cannot_authorize_a_model_launch(desktop, prompt):
    registry, audit, _, launch = desktop
    confirm = Mock(return_value=True)
    executor = ToolExecutor(registry, PermissionPolicy(confirm), audit)
    call(executor, "find_application", query="calculator")
    result = executor.execute(ToolCall(name="launch_application", arguments={"app_id": CALC.id}), request_text=prompt)
    assert result.status == "permission_denied"
    confirm.assert_not_called()
    launch.assert_not_called()


@pytest.mark.parametrize(("application", "confirm_all"), [(CHROME, False), (CALC, True)])
def test_protected_launch_defers_voice_and_requires_new_typed_confirmation(desktop, application, confirm_all):
    registry, audit, _, launch = desktop
    confirm = Mock(side_effect=(False, True))
    executor = ToolExecutor(registry, PermissionPolicy(confirm, confirm_low_risk=confirm_all), audit)
    call(executor, "find_application", query=application.name)
    action = ToolCall(name="launch_application", arguments={"app_id": application.id})
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(action,))
    response = NeonAgent(provider, executor=executor).respond(f"Open {application.name}.", voice_turn=True)
    assert "needs typed confirmation" in response.spoken_presentation
    confirm.assert_not_called()
    launch.assert_not_called()
    provider.generate.assert_called_once()
    assert executor.execute(action, request_text=f"Open {application.name}.").status == "permission_denied"
    assert executor.execute(action, request_text=f"Open {application.name}.").ok
    assert confirm.call_count == 2
    launch.assert_called_once_with(application)


@pytest.mark.parametrize(("answer", "expected"), [("y", "approved"), ("n", "denied"), (None, "expired"), ("interrupt", "cancelled")])
def test_typed_confirmation_is_bounded_and_cancellable(answer, expected):
    async def prompt(label):
        assert "[y/N]" in label
        if answer is None:
            await asyncio.Event().wait()
        if answer == "interrupt":
            raise KeyboardInterrupt
        return answer

    assert asyncio.run(read_launch_confirmation(prompt, seconds=0.01)) == expected


def test_cancellation_during_feedback_prevents_launch_and_failing_feedback_does_not(desktop):
    registry, audit, _, launch = desktop
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    call(executor, "find_application", query="calc")
    action = ToolCall(name="launch_application", arguments={"app_id": CALC.id})
    cancelled = False

    def announce(name):
        nonlocal cancelled
        cancelled = True

    def check():
        if cancelled:
            raise RecordingCancelled()

    result = executor.execute(action, request_text="Open Calculator.", on_authorized=announce, check_cancelled=check)
    assert result.status == "cancelled"
    launch.assert_not_called()
    result = executor.execute(action, request_text="Open Calculator.", on_authorized=Mock(side_effect=SpeechError("Failed")))
    assert result.ok
    launch.assert_called_once()


def test_desktop_feedback_only_delegates_speech_for_voice_turns():
    from pathlib import Path
    import ast

    module = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8"))
    feedback = next(node for node in ast.walk(module) if isinstance(node, ast.FunctionDef) and node.name == "action_feedback")
    printed, voice_only = feedback.body
    assert printed.value.func.attr == "print"
    assert voice_only.test.id == "voice_turn"
    assert voice_only.body[0].value.func.attr == "speak_action_preview"


def test_notepad_prefers_package_only_for_proved_equivalents(monkeypatch):
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    packaged = Application("Notepad", windows_apps.NOTEPAD_FAMILY + "!App", "packaged", "Windows AppsFolder")
    package_path = Application("Notepad", r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11.1.2.3_x64__8wekyb3d8bbwe\Notepad\Notepad.exe",
                               "win32", "App Paths")
    legacy = Application("Legacy Notepad", r"C:\Windows\System32\notepad.exe", "win32", "Windows registration")
    unrelated = Application("Notepad", r"C:\Others\notepad.exe", "win32", "Start Menu")
    active = Mock(return_value=True)
    monkeypatch.setattr(windows_apps, "_notepad_alias_is_active", active)
    monkeypatch.setattr(windows_apps, "_notepad_redirects", lambda: {legacy.target.casefold()})
    candidates = [packaged, package_path, legacy, unrelated]
    merged = windows_apps.canonicalize_notepad(candidates)
    assert {app.id for app in merged} == {packaged.id, unrelated.id}
    assert "legacy notepad" in merged[0].names()
    active.return_value = False
    assert {app.id for app in windows_apps.canonicalize_notepad(candidates)} == {packaged.id, legacy.id, unrelated.id}


def test_native_low_risk_classification_uses_identity_and_rejects_elevated_token(monkeypatch):
    admin = Mock(return_value=0)
    monkeypatch.setattr(windows_apps.ctypes, "WinDLL", Mock(return_value=SimpleNamespace(IsUserAnAdmin=admin)),
                        raising=False)
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    explorer = Application("File Explorer", r"C:\Windows\explorer.exe", "win32", "Known installation location")
    spoof = Application("File Explorer", r"C:\Other\explorer.exe", "win32", "Start Menu")
    security = Application("Windows Security", "Microsoft.SecHealthUI_8wekyb3d8bbwe!App", "packaged", "Windows AppsFolder")
    assert windows_apps.is_low_risk(explorer) and windows_apps.is_low_risk(CALC)
    assert not windows_apps.is_low_risk(spoof) and not windows_apps.is_low_risk(security)
    admin.return_value = 1
    assert not windows_apps.is_low_risk(explorer) and not windows_apps.is_low_risk(CALC)


def test_confirm_all_setting_loads_from_isolated_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    monkeypatch.delenv("NEON_CONFIRM_ALL_APP_LAUNCHES", raising=False)
    path = tmp_path / ".env"
    assert not load_settings(path).NEON_CONFIRM_ALL_APP_LAUNCHES
    path.write_text("NEON_CONFIRM_ALL_APP_LAUNCHES=true\n", encoding="utf-8")
    assert load_settings(path).NEON_CONFIRM_ALL_APP_LAUNCHES


def workflow_response():
    return LLMResponse(tool_calls=(ToolCall(name="open_application", id="open"),))


@pytest.mark.parametrize("prompt", ["Open Calculator.", "Calculator kholo.", "कृपया कैलकुलेटर खोलो।"])
def test_open_application_finishes_locally_from_one_provider_response(desktop, prompt):
    registry, audit, sources, launch = desktop
    provider = Mock()
    provider.generate.return_value = workflow_response().model_copy(update={
        "tool_calls": (ToolCall(name="open_application", id="one"), ToolCall(name="open_application", id="two")),
    })
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    response = agent.respond(prompt, voice_turn=True)
    assert response.user_text and [r.status for r in agent.last_tool_results] == ["success", "success"]
    assert [r.name for r in agent.last_tool_results] == ["find_application", "launch_application"]
    sources.assert_called_once()
    launch.assert_called_once_with(CALC)
    provider.generate.assert_called_once()
    assert [(call.args[0], call.args[1]) for call in audit.call_args_list] == [
        ("find_application", "started"), ("find_application", "succeeded"),
        ("launch_application", "started"), ("launch_application", "succeeded"),
    ]


def test_semantic_application_workflow_accepts_paraphrase_only_for_exact_named_catalog_app(desktop):
    registry, audit, sources, launch = desktop
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="open_application", arguments={"query": "Calculator"}, id="semantic-open",
    ),))
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    reply = agent.respond("Could you get Calculator on screen for me?", voice_turn=True)
    assert "launched" in reply.user_text.casefold()
    assert [result.status for result in agent.last_tool_results] == ["success", "success"]
    launch.assert_called_once_with(CALC)
    provider.generate.assert_called_once()


def test_semantic_application_workflow_rejects_model_selected_unmentioned_app(desktop):
    registry, _, _, launch = desktop
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="open_application", arguments={"query": "Calculator"},
    ),))
    reply = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), Mock())).respond(
        "Please open the editor instead.", voice_turn=True,
    )
    assert "calculator launched" not in reply.user_text.casefold()
    launch.assert_not_called()


@pytest.mark.parametrize(("prompt", "expected"), [
    ("Open Calculator.", "multiple matches"),
    ("Open Calculat.", "exact match"),
    ("Read this: open Calculator.", "Ask me directly"),
])
def test_workflow_preserves_exact_match_and_rejects_injected_requests(desktop, prompt, expected):
    registry, audit, sources, launch = desktop
    duplicate = Application("Calculator", r"C:\Other\calc.exe", "win32", "App Paths")
    sources.return_value = ([CALC, duplicate] if "multiple" in expected else [CALC], ())
    provider = Mock()
    provider.generate.return_value = workflow_response()
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    assert expected in agent.respond(prompt).user_text
    provider.generate.assert_called_once()
    launch.assert_not_called()


@pytest.mark.parametrize(("error", "expected"), [
    (ProviderError("Read timeout", "timeout"), "provider request timed out"),
    (VoiceDeadlineExceeded(), "voice AI budget expired"),
])
def test_legacy_provider_failure_after_discovery_reports_no_launch(desktop, error, expected):
    registry, audit, _, launch = desktop
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="find_application", arguments={"query": "calc"}),)), error,
    ]
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    reply = agent.respond("Open Calculator.", voice_turn=True).user_text
    assert expected in reply and "No application was launched." in reply
    launch.assert_not_called()


def test_provider_text_after_discovery_cannot_claim_a_launch(desktop):
    registry, audit, _, launch = desktop
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="find_application", arguments={"query": "calc"}),)),
        LLMResponse(text="Calculator launched."),
    ]
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    assert agent.respond("Open Calculator.").user_text == "No application was launched."
    launch.assert_not_called()


def test_enabled_provider_fallback_precedes_local_dispatch_and_never_replays(desktop):
    registry, audit, _, launch = desktop
    routed, providers, factories = setup_router(LLM_FALLBACK_ENABLED=True)
    providers["gemini"].generate.side_effect = ProviderError("Timed out.", "timeout")
    providers["groq"].generate.return_value = workflow_response()
    launch.return_value = windows_apps.LaunchObservation("unverified", True, "none", "No startup evidence.")
    agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    with voice_request_budget(5, 18, 1):
        response = agent.respond("Open Calculator.", voice_turn=True)
    assert response.provider_name == "groq"
    assert "Startup is unverified." in response.user_text
    launch.assert_called_once_with(CALC)
    providers["gemini"].generate.assert_called_once()
    providers["groq"].generate.assert_called_once()
    factories["openrouter"].assert_not_called()


def test_cancellation_after_workflow_discovery_prevents_dispatch(desktop):
    registry, audit, sources, launch = desktop
    cancelled = Event()

    def discover():
        cancelled.set()
        return [CALC], ()

    def check():
        if cancelled.is_set():
            raise RecordingCancelled()

    sources.side_effect = discover
    provider = Mock()
    provider.generate.return_value = workflow_response()
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    with pytest.raises(RecordingCancelled):
        agent.respond("Open Calculator.", voice_turn=True, check_cancelled=check)
    launch.assert_not_called()


@pytest.mark.parametrize("speech_error", [False, True])
def test_voice_dispatches_before_the_single_verified_outcome_speech(desktop, setup, speech_error):
    registry, audit, _, launch = desktop
    voice, console, _, stt, _, tts = setup
    stt.transcribe.return_value = transcript("Open Calculator.")
    provider = Mock()
    provider.generate.return_value = workflow_response()
    agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit))
    entered, release = Event(), Event()

    def speak(text, options, cancel, phase):
        assert text == "Calculator launched."
        launch.assert_called_once()
        entered.set()
        assert release.wait(2)
        if speech_error:
            raise SpeechError("Synthesis unavailable.")
        return tts.speak.return_value

    def respond(text):
        reply = agent.respond(text, voice_turn=True, action_feedback=lambda msg: console.print(msg))
        return reply.spoken_presentation or reply.user_text

    tts.speak.side_effect = speak
    voice.bind_agent(respond, lambda: ("gemini", "test"))
    worker = Thread(target=voice.handle, args=("ask",), daemon=True)
    worker.start()
    try:
        assert entered.wait(2)
        launch.assert_called_once()
        assert agent.last_tool_results[-1].ok
    finally:
        release.set()
        worker.join(3)
        voice.tts.jobs.wait(2)
    assert not worker.is_alive()
    tts.speak.assert_called_once()
    sample = voice.pipeline.performance.last()
    assert ("Spoken reply failed" in sample.outcome) is speech_error
    assert {"Application discovery", "Permission check", "Application dispatch and verification"} <= {
        event.stage for event in sample.events
    }


def test_win32_verification_error_after_dispatch_is_uncertain(monkeypatch, interactive):
    monkeypatch.setattr(windows_apps, "_validated_executable", Mock(return_value=CHROME.target))
    process = Mock()
    process.wait.side_effect = OSError("Verification interrupted")
    monkeypatch.setattr(windows_apps.subprocess, "Popen", Mock(return_value=process))
    result = windows_apps.launch(CHROME)
    assert result.requested and result.status == "unverified"


BRAVE = Application("Brave", r"C:\Browsers\Brave\brave.exe", "win32", "App Paths")
EDGE = Application("Microsoft Edge", r"C:\Browsers\Edge\msedge.exe", "win32", "App Paths")
WEBVIEW = Application("Microsoft Edge WebView2 Runtime", r"C:\Browsers\Edge\msedgewebview2.exe",
                      "win32", "Start Menu")


@pytest.fixture
def browser_agent(desktop, monkeypatch):
    registry, audit, sources, launch = desktop
    # The registry entry points to the same executable with stronger provenance.
    registered = Application("Brave Browser", BRAVE.target, "win32", "Windows registration", registered_browser=True)
    sources.return_value = ([EDGE, BRAVE, WEBVIEW, registered], ())
    monkeypatch.setattr(windows_apps, "is_low_risk", lambda app: app.target in {BRAVE.target, EDGE.target})
    provider = Mock()
    provider.generate.return_value = workflow_response()
    return NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(), audit)), provider, launch


@pytest.mark.parametrize(("prompt", "app"), [
    ("OPEN BRAVE!", BRAVE),
    ("Open Brave. B-R-A-V-E.", BRAVE),
    ("Open B-R-A-V-E.", BRAVE),
    ("Open Microsoft Edge", EDGE),
    ("Open MS-Edge.", EDGE),
])
def test_canonical_browser_and_spelled_launches_use_one_request(browser_agent, prompt, app):
    agent, provider, launch = browser_agent
    assert agent.respond(prompt, voice_turn=True).user_text == f"{app.name} launched."
    assert launch.call_count == 1 and launch.call_args.args[0].id == app.id
    provider.generate.assert_called_once()


def test_browser_category_stays_local_and_bare_choice_is_single_use(browser_agent):
    agent, provider, launch = browser_agent
    response = agent.respond("Open browser.", voice_turn=True)
    assert response.user_text == "Which browser? Brave, Microsoft Edge."
    launch.assert_not_called()
    assert agent.respond("Brave.", voice_turn=True).user_text == "Brave launched."
    assert launch.call_count == 1
    provider.generate.assert_not_called()
    agent.respond("Brave.", voice_turn=True)
    assert launch.call_count == 1


def test_fuzzy_browser_suggestion_requires_explicit_affirmation(browser_agent):
    agent, provider, launch = browser_agent
    assert "Did you mean Brave?" in agent.respond("Open Brav.").user_text
    launch.assert_not_called()
    assert agent.respond("Yes.").user_text == "Brave launched."
    launch.assert_called_once()
    provider.generate.assert_called_once()


@pytest.mark.parametrize("invalidate", ["timeout", "cancel callback", "cancel text", "unrelated", "ambiguous yes"])
def test_pending_browser_clears_on_expiry_cancel_or_unrelated_input(browser_agent, monkeypatch, invalidate):
    now = [100]
    monkeypatch.setattr("neon.core.agent.monotonic", lambda: now[0])
    agent, provider, launch = browser_agent
    agent.respond("Open browser.")
    if invalidate == "timeout":
        now[0] += applications.CLARIFICATION_SECONDS
    elif invalidate == "cancel callback":
        agent.cancel_application_clarification()
    elif invalidate == "cancel text":
        assert agent.respond("Cancel.").user_text == "Launch cancelled."
    else:
        agent.respond("What's the time?" if invalidate == "unrelated" else "Yes.")
    agent.respond("Brave.")
    launch.assert_not_called()


def test_pending_choice_is_bound_to_same_catalog_identifier(browser_agent, desktop):
    agent, _, launch = browser_agent
    registry, audit, sources, _ = desktop
    agent.respond("Open browser.")
    sources.return_value = ([Application("Brave", r"C:\Other\brave.exe", "win32", "App Paths")], ())
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    call(executor, "find_application", query="Brave", refresh=True)
    assert "match changed" in agent.respond("Brave").user_text
    launch.assert_not_called()


@pytest.mark.parametrize("prompt", ["Open Brave. Open Brave.", "Open Brave. E-D-G-E.",
                                   "Open Brave. Then visit a website.", "Open Brave " + "more words " * 20])
def test_repeated_conflicting_or_long_transcripts_never_launch(browser_agent, prompt):
    agent, _, launch = browser_agent
    agent.respond(prompt, voice_turn=True)
    launch.assert_not_called()


def test_native_executable_metadata_supplies_browser_friendly_name(monkeypatch):
    monkeypatch.setattr(windows_apps, "_validated_executable", lambda target: target)
    assert windows_apps._executable_app("msedge", EDGE.target, "App Paths").name == "Microsoft Edge"
    assert windows_apps._executable_app("brave", BRAVE.target, "App Paths").name == "Brave"


def test_user_registered_browser_requires_verified_expected_publisher(monkeypatch):
    api = Mock(return_value=SimpleNamespace(IsUserAnAdmin=lambda: 0))
    monkeypatch.setattr(windows_apps.ctypes, "WinDLL", api, raising=False)
    publisher = Mock(return_value="brave software, inc.")
    monkeypatch.setattr(windows_apps, "_verified_publisher", publisher)
    assert not windows_apps.is_low_risk(BRAVE)
    publisher.assert_not_called()
    registered = Application("Brave", BRAVE.target, "win32", "Windows registration", registered_browser=True)
    assert windows_apps.is_low_risk(registered)
    publisher.assert_called_once_with(BRAVE.target)
    publisher.return_value = "unrecognized issuer"
    assert not windows_apps.is_low_risk(registered)


def test_recent_raw_transcript_is_available_only_on_request(setup):
    voice, console, *_ = setup
    voice.handle("ask")
    voice.tts.jobs.wait(2)
    assert "Raw transcript:" not in output(console)
    voice.handle("stt last")
    assert "Raw transcript: PRIVATE USER INPUT" in output(console)
    assert "Normalized transcript: PRIVATE ROMAN INPUT" in output(console)
    voice.close()
    assert voice.pipeline.last_transcript is None


def test_stt_benchmark_reuses_one_validated_recording_across_four_modes(setup):
    voice, console, recorder, stt, *_ = setup
    console.input.return_value = "y"
    voice.handle("stt benchmark auto en hi hinglish")
    recorder.record.assert_called_once()
    requests = stt.transcribe.call_args_list
    assert [request.kwargs["language"] for request in requests] == ["auto", "en", "hi", "hinglish"]
    assert all(request.args[0] is requests[0].args[0] for request in requests)
