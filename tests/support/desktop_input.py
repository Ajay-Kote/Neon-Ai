"""Desktop input fixtures and helpers."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.input import controls as inputs
from neon.desktop.input.controls import Target
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor


EDITOR = Target((101, 1, 2, 3.0, "Notepad"), "editor", 102)


CALC = Target((201, 4, 5, 6.0, "Calculator"), "calculator", 202)


class Backend:
    probe_errors = (RuntimeError,)

    def __init__(self):
        self.focus = EDITOR
        self.sent = []
        self.point = (-50, 150)
        self.available = Mock(return_value=True)
        self.emergency = Mock()
        self.read_clipboard = Mock(return_value="Mera secret\x1b[0m नमस्ते")
        self.write_clipboard = Mock()
        self.verify_point_target = Mock()

    def foreground(self):
        return self.focus

    def foreground_handle(self):
        return self.focus.identity[0]

    def modifiers_clear(self):
        return True

    def buttons_clear(self):
        return True

    def cursor(self):
        return self.point

    def move(self, point):
        self.point = point

    def physical_pixels(self):
        return nullcontext()

    def monitors(self):
        return (((-200, 100, 0, 300), False), ((0, 0, 300, 200), True))

    def send(self, events):
        self.sent.extend(events)
        return len(events)

    def double_click_delay(self):
        return 0


@pytest.fixture
def backend(monkeypatch):
    native = Backend()
    monkeypatch.setattr(inputs, "NativeInput", lambda: native)
    return native


def action(name, evidence, **arguments):
    return {"name": name, "evidence": evidence, "arguments": arguments}


def agent_for(*actions):
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="desktop_plan", arguments={"actions": list(actions)}),
    ))
    audit = Mock()
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(), audit)
    return NeonAgent(provider, executor=executor), provider, audit


def editor_backend(backend, original="", start=0, end=0):
    document = [original, start, end]

    def replace_editor_selection(target, text):
        assert target == EDITOR
        raw = document[0].encode("utf-16-le")
        document[0] = (raw[:start * 2] + text.encode("utf-16-le") + raw[end * 2:]).decode("utf-16-le")
        return True

    backend.read_editor = Mock(side_effect=lambda target: tuple(document))
    backend.replace_editor_selection = Mock(side_effect=replace_editor_selection)
    return document
