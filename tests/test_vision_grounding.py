"""Phase 4B1 tests: explicitly authorized, bounded local accessibility reads."""

from dataclasses import replace
from datetime import datetime, timezone
import json
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.desktop import screenshots
from neon.tools.execution import ToolActionError
from neon.vision import grounding, uia_worker
from neon.vision.cli import VisionCommands
from neon.vision.observation import ObservationSession
from support.desktop_windows import CHROME
from test_screenshots import DISPLAYS, capture  # noqa: F401 - native fixture


def scope():
    return grounding.WindowScope(
        identity=CHROME.identity, bounds=(0, 0, 100, 100),
        displays=(((0, 0, 100, 100), True),), window_dpi=144,
    )


class Node:
    """UIA-shaped fixture that rejects accidental value reads and mutations."""

    def __init__(self, kind=50033, label="", *, pid=CHROME.pid, private=False,
                 offscreen=False, bounds=(1, 2, 60, 70), enabled=True, children=()):
        self.CurrentControlType = kind
        self.CurrentProcessId = pid
        self.CurrentIsPassword = private
        self.CurrentIsOffscreen = offscreen
        self.CurrentBoundingRectangle = SimpleNamespace(**dict(zip(
            ("left", "top", "right", "bottom"), bounds, strict=True)))
        self.CurrentIsEnabled = enabled
        self._name = Mock(return_value=label)
        self.children = list(children)
        self.next = None
        for a, b in zip(self.children, self.children[1:]):
            a.next = b

    @property
    def CurrentName(self):
        return self._name()


class Walker:
    def GetFirstChildElement(self, parent):
        return parent.children[0] if parent.children else None

    def GetNextSiblingElement(self, node):
        return node.next


def test_fixture_reads_only_eligible_roles_and_physical_bounds():
    button = Node(50000, "Save")
    text = Node(50020, "Hello world")
    field_child = Node(50020, "sensitive typed value")
    edit = Node(50004, "secret", children=[field_child])
    password = Node(50004, "password", private=True, children=[field_child])
    document = Node(50030, "document body", children=[field_child])
    foreign = Node(50000, "foreign process", pid=999, children=[field_child])
    hidden = Node(50020, "hidden", offscreen=True, children=[field_child])
    outside = Node(50000, "off window", bounds=(-1, 0, 20, 10))
    disabled = Node(50002, "Remember me", enabled=False)
    root = Node(children=[button, text, edit, password, document, foreign, hidden, outside, disabled])
    result = grounding._read_tree(root, Walker(), scope())
    assert [(item.role, item.label, item.enabled) for item in result.controls] == [
        ("button", "Save", True), ("text", "Hello world", True), ("edit", "", True),
        ("checkbox", "Remember me", False),
    ]
    assert result.visited == 9
    assert not result.limited
    assert result.controls[0].bounds == (1, 2, 60, 70)
    for forbidden in (root, edit, field_child, password, document, foreign, hidden, outside):
        forbidden._name.assert_not_called()


@pytest.mark.parametrize("root", [None, Node(private=True), Node(pid=999), Node(offscreen=True)])
def test_protected_or_foreign_root_is_rejected(root):
    walker = Mock()
    with pytest.raises(ToolActionError):
        grounding._read_tree(root, walker, scope())
    walker.GetFirstChildElement.assert_not_called()


def test_control_limit_and_node_limit_are_bounded():
    many = Node(children=[Node(50000, f"B{i}") for i in range(500)])
    result = grounding._read_tree(many, Walker(), scope())
    assert len(result.controls) == grounding.MAX_CONTROLS
    assert result.visited == grounding.MAX_CONTROLS
    assert result.limited
    irrelevant = Node(children=[Node() for _ in range(500)])
    result = grounding._read_tree(irrelevant, Walker(), scope())
    assert not result.controls and result.visited == grounding.MAX_VISITED and result.limited


def test_depth_limit_and_cyclic_sibling_are_bounded():
    nested = Node(50000, "too deep")
    for _ in range(grounding.MAX_DEPTH + 2):
        nested = Node(children=[nested])
    result = grounding._read_tree(nested, Walker(), scope())
    assert result.limited and not result.controls
    cycle = Node()
    cycle.next = cycle
    root = Node(children=[cycle])
    result = grounding._read_tree(root, Walker(), scope())
    assert result.limited and result.visited == grounding.MAX_VISITED


def test_label_sanitizes_terminal_control_codes_and_bounds_length():
    label = grounding.safe_label("Save\x1b[31m\x00\u202e\n" + "🙂" * 500)
    assert len(label) == grounding.MAX_LABEL
    assert not any(ch in label for ch in "\x1b\x00\u202e\n")
    assert "Save" in label


def test_provider_read_error_never_returns_partial_result():
    bad = Node(50000, "bad")
    bad._name.side_effect = RuntimeError("private provider failure")
    root = Node(children=[Node(50000, "good"), bad])
    with pytest.raises(RuntimeError):
        grounding._read_tree(root, Walker(), scope())


@pytest.fixture
def session():
    source = Mock()
    source.capture_frame.return_value = screenshots.CapturedFrame(
        (0, 0, 100, 100), (((0, 0, 100, 100), True),),
        datetime(2027, 1, 2, tzinfo=timezone.utc), CHROME.identity, 144,
        b"\x01\x02\x03\xff" * 10000,
    )
    times = [100.0]
    session = ObservationSession(capture=source, clock=lambda: times[0])
    return session, source, times


def valid_response():
    return grounding.InspectionResult(
        controls=(grounding.GroundedControl(role="button", label="Save", bounds=(1, 1, 20, 20),
                                            enabled=True),),
        limited=False, visited=1,
    ).model_dump_json().encode("utf-8")


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setattr(grounding, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=valid_response(), stderr=b"private stderr"))
    return grounding.GroundingService(run=run), run


def test_worker_is_local_bounded_and_no_pixels_or_credentials_in_request(session, runner):
    observation, _, _ = session
    observation.observe("window", approved=True)
    service, run = runner
    result = service.inspect(observation, approved=True)
    assert result.controls[0].label == "Save"
    args, kwargs = run.call_args
    assert args[0] == [sys.executable, "-E", "-m", "neon.vision.uia_worker"]
    assert kwargs["timeout"] == grounding.MAX_WORKER_SECONDS
    assert kwargs["capture_output"] is True
    assert "shell" not in kwargs
    payload = json.loads(kwargs["input"])
    assert set(payload) == {"identity", "bounds", "displays", "window_dpi"}
    assert len(kwargs["input"]) < grounding.MAX_REQUEST_BYTES


@pytest.mark.parametrize("mode", ["unapproved", "missing", "expired", "primary"])
def test_unapproved_or_stale_observations_never_start_worker(session, runner, mode):
    observation, _, times = session
    service, run = runner
    if mode != "missing":
        observation.observe("primary" if mode == "primary" else "window", approved=True)
    if mode == "expired":
        times[0] += 16
    with pytest.raises(ToolActionError):
        service.inspect(observation, approved=mode != "unapproved")
    run.assert_not_called()


@pytest.mark.parametrize("response", [
    b"bad JSON", b"x" * (grounding.MAX_RESPONSE_BYTES + 1),
    b'{"controls":[],"limited":false,"visited":0,"unexpected":"x"}',
    b'{"controls":[{"role":"button","label":"bad\\u001b","bounds":[1,1,2,2],"enabled":true}],"limited":false,"visited":1}',
    b'{"controls":[{"role":"edit","label":"sensitive","bounds":[1,1,2,2],"enabled":true}],"limited":false,"visited":1}',
    b'{"controls":[{"role":"button","label":"outside","bounds":[1,1,999,999],"enabled":true}],"limited":false,"visited":1}',
    b'{"controls":[{"role":"button","label":"Save","bounds":[1,1,2,2],"enabled":true}],"limited":false,"visited":0}',
])
def test_invalid_worker_response_discards_handle(session, runner, response):
    observation, _, _ = session
    observation.observe("window", approved=True)
    service, run = runner
    run.return_value.stdout = response
    with pytest.raises(ToolActionError):
        service.inspect(observation, approved=True)
    assert observation.latest() is None


@pytest.mark.parametrize("failure", [3, 4, subprocess.TimeoutExpired("worker", 12), OSError("private path")])
def test_worker_failure_redacts_errors_and_clears_handle(session, runner, failure):
    observation, _, _ = session
    observation.observe("window", approved=True)
    service, run = runner
    if isinstance(failure, int):
        run.return_value.returncode = failure
    else:
        run.side_effect = failure
    with pytest.raises(ToolActionError) as exc:
        service.inspect(observation, approved=True)
    assert "private" not in str(exc.value)
    assert observation.latest() is None


def test_expiry_during_worker_discards_response(session, runner):
    observation, _, times = session
    observation.observe("window", approved=True)
    service, run = runner
    def late(*args, **kwargs):
        times[0] += 16
        return SimpleNamespace(returncode=0, stdout=valid_response())
    run.side_effect = late
    with pytest.raises(ToolActionError):
        service.inspect(observation, approved=True)
    assert observation.latest() is None


def test_native_worker_verifies_scope_before_and_after(capture):
    backend, _, _, directory, _ = capture
    backend.user.GetDpiForWindow.return_value = 144
    selected = grounding.WindowScope(identity=CHROME.identity, bounds=(0, 0, 3, 2),
                                     displays=DISPLAYS, window_dpi=144)
    root = Node(children=[Node(50000, "OK", bounds=(0, 0, 2, 2))])
    client = Mock()
    client.ElementFromHandle.return_value = root
    client.ControlViewWalker = Walker()
    result = uia_worker.inspect(selected, native=lambda: backend, automation=lambda: client)
    assert result.controls[0].label == "OK"
    assert backend.windows.inspect.call_count == 2
    assert backend.user.GetDpiForWindow.call_count == 2
    client.ElementFromHandle.assert_called_once_with(CHROME.hwnd)
    backend.user.SendInput.assert_not_called()
    assert not directory.exists()


@pytest.mark.parametrize("change", ["focus", "identity", "dpi", "layout"])
def test_native_worker_never_returns_results_after_scope_changes(capture, change):
    backend, _, _, _, _ = capture
    backend.user.GetDpiForWindow.return_value = 144
    selected = grounding.WindowScope(identity=CHROME.identity, bounds=(0, 0, 3, 2),
                                     displays=DISPLAYS, window_dpi=144)
    if change == "focus":
        backend.windows.inspect.side_effect = [CHROME, replace(CHROME, foreground=False)]
    elif change == "identity":
        backend.windows.inspect.side_effect = [CHROME, replace(CHROME, pid=999)]
    elif change == "dpi":
        backend.user.GetDpiForWindow.side_effect = [144, 96]
    else:
        backend.monitors.side_effect = [DISPLAYS, DISPLAYS[:1]]
    client = Mock()
    client.ElementFromHandle.return_value = Node(children=[Node(50000, "OK", bounds=(0, 0, 2, 2))])
    client.ControlViewWalker = Walker()
    with pytest.raises(ToolActionError):
        uia_worker.inspect(selected, native=lambda: backend, automation=lambda: client)
    backend.user.SendInput.assert_not_called()


@pytest.mark.parametrize("reply", ["n", "yes", "", EOFError(), KeyboardInterrupt()])
def test_inspect_decline_or_cancel_no_capture_or_worker(session, reply):
    observation, source, _ = session
    console, service, wait = Mock(), Mock(), Mock()
    if isinstance(reply, str):
        console.input.return_value = reply
    else:
        console.input.side_effect = reply
    VisionCommands(console, session=observation, grounding=service, wait=wait).handle("inspect window")
    source.capture_frame.assert_not_called()
    service.inspect.assert_not_called()
    wait.assert_not_called()
    assert observation.latest() is None


def test_inspect_prints_labels_as_literal_and_clears(session, runner):
    observation, _, _ = session
    service, _ = runner
    console, wait = Mock(), Mock()
    console.input.return_value = "y"
    VisionCommands(console, session=observation, grounding=service, wait=wait).handle("inspect window")
    wait.assert_called_once_with(3)
    printed = [call for call in console.print.call_args_list if "button — Save" in call.args[0]]
    assert printed and printed[0].kwargs["markup"] is False
    assert observation.latest() is None


def test_main_inspection_is_not_sent_to_llm_or_tool_audit(monkeypatch, session, runner, tmp_path):
    observation, _, _ = session
    service, _ = runner
    console = Mock()
    console.input.side_effect = ["/vision inspect window", "y", "/vision status", "/exit"]
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "VisionCommands", lambda c: VisionCommands(
        c, session=observation, grounding=service, wait=Mock()))
    assert main.main() == 0
    provider.generate.assert_not_called()
    assert observation.latest() is None
    assert not (tmp_path / "logs" / "tool-executions.jsonl").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM adapter smoke test")
def test_windows_uia_com_adapter_initializes():
    # Use a separate interpreter as production does; no desktop enumeration,
    # no physical user display assumptions or provider/network calls.
    result = subprocess.run(
        [sys.executable, "-c", "from neon.vision.uia_worker import create_automation; "
         "assert create_automation().ControlViewWalker"],
        capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")


def test_4d_real_worker_timeout_has_specific_recoverable_type(session, runner):
    from neon.vision.recovery import ReadingTimeout
    observed, _, _ = session
    observed.observe("window", approved=True)
    service, run = runner
    run.side_effect = subprocess.TimeoutExpired("worker", 12, output=b"private output", stderr=b"private")
    with pytest.raises(ReadingTimeout) as exc:
        service.inspect(observed, approved=True)
    assert "private" not in str(exc.value)
    assert observed.latest() is None
    run.assert_called_once()
