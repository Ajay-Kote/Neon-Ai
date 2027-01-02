"""Phase 4C: one approved effect in an owned, harmless Windows UI fixture.

No model-callable action, external app, user coordinates, clipboard, or
arbitrary keys. The only mutable controls have fixed identities and effects.
"""

from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from typing import Literal
from uuid import uuid4

from neon.desktop.input.native import NativeInput, WM_GETTEXT, WM_GETTEXTLENGTH
from neon.desktop.windows.native import WindowUnavailable
from neon.tools.execution import ToolActionError, ToolUnsupported, ToolExecutionCancelled, check_tool_cancellation
from neon.vision.grounding import GroundingService, WindowScope, contains
from neon.vision.observation import ObservationSession
from neon.vision.practice_fixture import (
    BUTTON_ID, BUTTON_LABEL, CLASS_NAME, COUNTER_ID, EDIT_ID, SAMPLE_TEXT, title_for,
)
from neon.vision.uia_worker import verify_scope

Action = Literal["click", "type"]
START_TIMEOUT = 10.0
MAX_READ_UNITS = 80
BM_CLICK = 0x00F5
WM_SETTEXT = 0x000C


def rejected():
    return ToolActionError("The owned practice window or exact control could not be verified. No further action taken.",
                           status="unverified")


@dataclass(frozen=True)
class Control:
    hwnd: int
    bounds: tuple[int, int, int, int]


@dataclass(frozen=True)
class PracticeState:
    button: Control
    edit: Control
    counter: Control
    count: str
    value: str


@dataclass(frozen=True)
class PracticeResult:
    action: Action
    verified: bool


@contextmanager
def launch_fixture(token):
    if sys.platform != "win32":
        raise ToolUnsupported("The controlled interaction preview requires Windows.")
    try:
        process = subprocess.Popen(
            [sys.executable, "-E", "-m", "neon.vision.practice_fixture", token],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=Path(__file__).resolve().parents[2], shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        raise ToolUnsupported("The local practice window could not start.") from None
    try:
        yield process
    finally:
        # Only the exact child process created above is stopped; never search
        # by name, terminate another program, or retry a delivered effect.
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                # The fixture also self-closes after one minute.
                pass


class NativePractice:
    def __init__(self):
        try:
            self.backend = NativeInput()
        except (WindowUnavailable, OSError, AttributeError, ImportError):
            raise ToolUnsupported("Windows interaction APIs are unavailable.") from None

    def locate(self, process, token):
        b = self.backend
        if process.poll() is not None or not b.available():
            raise rejected()
        hwnd = b.gui.FindWindow(CLASS_NAME, title_for(token))
        if not hwnd or b.gui.GetForegroundWindow() != hwnd:
            return None
        window = b.windows.inspect(hwnd)
        if (window is None or window.pid != process.pid or window.window_class != CLASS_NAME
                or b.gui.GetWindowText(hwnd) != title_for(token)):
            raise rejected()
        return window.identity

    def _owned(self, process, token, scope):
        if self.locate(process, token) != scope.identity:
            raise rejected()
        verify_scope(self.backend, scope)
        self.backend.emergency()
        check_tool_cancellation()

    def _child(self, scope, control_id, expected_class, *, action_target=False):
        b = self.backend
        root, pid, tid, *_ = scope.identity
        hwnd = b.gui.GetDlgItem(root, control_id)
        if (not hwnd or b.gui.GetParent(hwnd) != root
                or b.windows.process.GetWindowThreadProcessId(hwnd) != (tid, pid)
                or b.gui.GetClassName(hwnd).casefold() != expected_class
                or not b.gui.IsWindowVisible(hwnd) or not b.gui.IsWindowEnabled(hwnd)
                or not b.user.IsWindowUnicode(hwnd)):
            raise rejected()
        bounds = tuple(b.gui.GetWindowRect(hwnd))
        if not contains(scope.bounds, bounds):
            raise rejected()
        if expected_class == "edit" and (b.gui.GetWindowLong(hwnd, -16) & (0x20 | 0x0800)
                                          or b._editor_message(hwnd, 0x00D2) != 0):
            raise rejected()
        if action_target:
            x, y = (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2
            if b.gui.WindowFromPoint((x, y)) != hwnd:
                raise rejected()
        return Control(hwnd, bounds)

    def _text(self, control):
        b = self.backend
        length = b._editor_message(control.hwnd, WM_GETTEXTLENGTH)
        if length is None or not 0 <= length <= MAX_READ_UNITS:
            raise rejected()
        buffer = ctypes.create_string_buffer((length + 1) * 2)
        copied = b._editor_message(control.hwnd, WM_GETTEXT, length + 1, buffer)
        if copied != length or b._editor_message(control.hwnd, WM_GETTEXTLENGTH) != length:
            raise rejected()
        try:
            return buffer.raw[:length * 2].decode("utf-16-le")
        except UnicodeError:
            raise rejected() from None

    def _state(self, scope, action):
        button = self._child(scope, BUTTON_ID, "button", action_target=action == "click")
        edit = self._child(scope, EDIT_ID, "edit", action_target=action == "type")
        counter = self._child(scope, COUNTER_ID, "static")
        if len({button.hwnd, edit.hwnd, counter.hwnd}) != 3 or self._text(button) != BUTTON_LABEL:
            raise rejected()
        return PracticeState(button, edit, counter, self._text(counter), self._text(edit))

    def snapshot(self, process, token, scope, action):
        b = self.backend
        with b.physical_pixels():
            self._owned(process, token, scope)
            state = self._state(scope, action)
            self._owned(process, token, scope)
            return state

    def perform(self, process, token, scope, action, expected, still_fresh):
        b = self.backend
        with b.physical_pixels():
            self._owned(process, token, scope)
            if self._state(scope, action) != expected:
                raise rejected()
            self._owned(process, token, scope)
            target = (self._child(scope, BUTTON_ID, "button", action_target=True) if action == "click"
                      else self._child(scope, EDIT_ID, "edit", action_target=True) if action == "type" else None)
            if (target is None or target != (expected.button if action == "click" else expected.edit)
                    or process.poll() is not None or b.gui.GetForegroundWindow() != scope.identity[0]
                    or not still_fresh()):
                raise rejected()
            b.emergency()
            check_tool_cancellation()
            # No global input. WM_SETTEXT changes only the fixture's empty
            # edit value, BM_CLICK activates only its exact button handle.
            # Timeout is ambiguous; never retry. Independent readback follows.
            if action == "click":
                sent = b._editor_message(expected.button.hwnd, BM_CLICK)
            elif action == "type":
                raw = SAMPLE_TEXT.encode("utf-16-le") + b"\0\0"
                buffer = ctypes.create_string_buffer(raw, len(raw))
                sent = b._editor_message(expected.edit.hwnd, WM_SETTEXT, buffer=buffer)
            else:
                raise rejected()
            if sent is None:
                raise ToolActionError("Practice action delivery is unverified; it may have occurred. No retry.",
                                      status="unverified")


class PracticeService:
    def __init__(self, *, launch=launch_fixture, native=NativePractice,
                 session=ObservationSession, grounding=GroundingService, clock=monotonic, wait=sleep):
        self._launch = launch
        self._native = native
        self._session = session
        self._grounding = grounding
        self._clock, self._wait = clock, wait

    def run(self, action: Action, *, approved=False, progress=lambda _: None):
        if approved is not True or action not in {"click", "type"}:
            raise ToolActionError("A supported practice action requires explicit typed approval.",
                                  status="invalid_parameters")
        token = uuid4().hex
        session = self._session()
        try:
            with self._launch(token) as process:
                native = self._native()
                progress("Bring the new NEON Practice window to the foreground. Waiting up to 10 seconds.")
                deadline = self._clock() + START_TIMEOUT
                identity = None
                while self._clock() < deadline:
                    check_tool_cancellation()
                    identity = native.locate(process, token)
                    if identity is not None:
                        break
                    self._wait(0.1)
                if identity is None:
                    raise rejected()
                observation = session.observe("window", approved=True, expected_window_identity=identity)
                if observation.window_identity != identity:
                    raise rejected()
                scope = WindowScope(identity=identity, bounds=observation.bounds,
                                    displays=observation.displays, window_dpi=observation.window_dpi)
                result = self._grounding().inspect(session, approved=True)
                before = native.snapshot(process, token, scope, action)
                if result.limited or before.count != "0" or before.value != "":
                    raise rejected()
                target = before.button if action == "click" else before.edit
                role, label = ("button", BUTTON_LABEL) if action == "click" else ("edit", "")
                matches = [item for item in result.controls if item.role == role and item.bounds == target.bounds
                           and item.label == label]
                if len(matches) != 1 or not matches[0].enabled or session.latest() is not observation:
                    raise rejected()
                progress(f"Verified practice {role} at {target.bounds}. Delivering one approved action.")
                try:
                    native.perform(process, token, scope, action, before, lambda: session.latest() is observation)
                except (ToolActionError, ToolExecutionCancelled):
                    raise
                except Exception:
                    raise ToolActionError("Practice action delivery is unverified; it may have occurred. No retry.",
                                          status="unverified") from None
                try:
                    after = native.snapshot(process, token, scope, action)
                    verified = (session.latest() is observation
                                and (after.button, after.edit, after.counter) == (before.button, before.edit, before.counter)
                                and (after.count, after.value) == (("1", "") if action == "click" else ("0", SAMPLE_TEXT)))
                except Exception:
                    verified = False
                return PracticeResult(action, verified)
        except (ToolActionError, ToolExecutionCancelled):
            raise
        except Exception:
            raise rejected() from None
        finally:
            session.clear()
