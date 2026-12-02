"""Regression coverage for budgeted history and lossless tool wire projections."""

from unittest.mock import Mock, call

import pytest

from neon.core.agent import NeonAgent
from neon.core.conversation_context import select_history
from neon.desktop.windows.native import WindowSnapshot
from neon.llm.base import LLMResponse, Message, ToolCall, ToolResult
from support.desktop_files import host, make_agent, native, put
from support.desktop_input import action, agent_for, backend, editor_backend
from support.desktop_windows import CHROME, NOTEPAD, service


def pair(user, reply):
    return Message(role="user", text=user), Message(role="assistant", text=reply)


def fill_history(agent):
    for index in range(8):
        agent._remember_turn(*pair(f"Unrelated topic {index}.", "Long background sentence. " * 100))


def test_soft_budget_keeps_current_recent_and_relevant_history():
    relevant = pair("Define Northstar deployment.", "Use the staging endpoint and audit before release.")
    noise = pair("A separate story.", "This sentence belongs to an unrelated story. " * 100)
    recent = pair("Keep this recent item.", "अभी की पूरी जानकारी।")
    current = Message(role="user", text="Detail the Northstar deployment. " + "आवाज़ " * 100)
    history = (*relevant, *noise, *recent)
    selected = select_history(history, current, max_bytes=360, recent_turns=1)
    assert selected[:2] == relevant and selected[-2:] == recent
    assert selected[2].text == noise[0].text
    assert selected[3].text.startswith("[Earlier reply excerpt] ")
    assert len("".join(message.text for message in selected).encode("utf-8")) <= 360
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Done.")
    agent = NeonAgent(provider, max_history_bytes=360, recent_history_turns=1)
    agent._history.extend(history)
    agent.respond(current.text)
    assert provider.generate.call_args.args[0].messages == (*selected, current)
    assert agent._history[3] == noise[1]


def test_preference_survives_rolling_history_and_clear():
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Understood.")
    agent = NeonAgent(provider, max_history_turns=2, max_history_bytes=1)
    agent.respond("My preference is the term Northstar.")
    fill_history(agent)
    assert all("Northstar" not in message.text for message in agent._history)
    agent.respond("A new topic.")
    messages = provider.generate.call_args.args[0].messages
    assert sum("Northstar" in message.text for message in messages) == 1
    assert messages[-1].text == "A new topic."
    agent.clear()
    agent.respond("Start over.")
    assert len(provider.generate.call_args.args[0].messages) == 1


def test_continue_previous_task_keeps_full_retained_history():
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Continuing the draft.")
    agent = NeonAgent(provider, max_history_bytes=1, recent_history_turns=1)
    agent._remember_turn(*pair("Prepare the draft with these two constraints.", "Draft checkpoint A and B."))
    fill_history(agent)
    prior = tuple(agent._history)
    agent.respond("Continue the previous task.")
    assert provider.generate.call_args.args[0].messages[:-1] == prior


def test_open_the_first_one_uses_local_file_selection_under_budget(host):
    folders, shell, _, _ = host
    document = put(folders["desktop"], "budget-resume.pdf")
    agent, provider, _, _ = make_agent(
        native("search_files", query="budget-resume"),
        native("open_file", selection=1),
    )
    fill_history(agent)
    agent.respond("Find my budget-resume PDF.")
    reply = agent.respond("Open the first one.")
    assert "could not be verified" in reply.user_text
    assert all("budget-resume.pdf" not in message.text for message in provider.generate.call_args.args[0].messages)
    shell.assert_called_once_with(document, False)


def test_same_for_chrome_and_restore_that_window_keep_verified_identity(service):
    windows, executor, _, _ = service
    windows.snapshot.return_value = WindowSnapshot((CHROME, NOTEPAD))
    windows.inspect.side_effect = lambda hwnd: CHROME if hwnd == CHROME.hwnd else NOTEPAD
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name="manage_window", arguments={"action": "maximize", "target": "Notepad"}),)),
        LLMResponse(tool_calls=(ToolCall(name="manage_window", arguments={"action": "maximize", "target": "Chrome"}),)),
        LLMResponse(tool_calls=(ToolCall(name="restore_previous"),)),
    ]
    agent = NeonAgent(provider, executor=executor, max_history_bytes=1, recent_history_turns=1)
    fill_history(agent)
    agent.respond("Maximize Notepad.")
    agent.respond("Do the same for Chrome.")
    same_request = provider.generate.call_args.args[0]
    assert any(message.text == "Maximize Notepad." for message in same_request.messages)
    agent.respond("Restore that window.")
    assert windows.perform.call_args_list == [
        call(NOTEPAD, "maximize"), call(CHROME, "maximize"), call(CHROME, "restore"),
    ]


@pytest.mark.parametrize("prior_verified", [False, True])
def test_repeat_does_not_authorize_unverified_or_different_window_action(service, prior_verified):
    windows, executor, confirm, _ = service
    windows.inspect.return_value = CHROME
    provider = Mock()
    agent = NeonAgent(provider, executor=executor, max_history_bytes=1)
    if prior_verified:
        provider.generate.return_value = LLMResponse(tool_calls=(
            ToolCall(name="manage_window", arguments={"action": "maximize", "target": "Chrome"}),
        ))
        agent.respond("Maximize Chrome.")
        windows.perform.reset_mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="manage_window", arguments={"action": "close", "target": "Chrome"}),
    ))
    agent.respond("Do the same for Chrome.")
    windows.perform.assert_not_called()
    confirm.assert_not_called()


def test_cancel_that_operation_discards_pending_writing_before_model_dispatch(backend):
    editor_backend(backend)
    agent, provider, _ = agent_for(action("type_text", "Write"))
    fill_history(agent)
    agent.respond("Write")
    assert "cancelled" in agent.respond("Cancel that operation.").user_text
    assert agent._writing_clarification is None
    provider.generate.assert_called_once()
    backend.replace_editor_selection.assert_not_called()


def test_budget_cannot_bypass_pending_typed_confirmation(service):
    windows, executor, confirm, _ = service
    windows.inspect.return_value = CHROME
    confirm.return_value = False
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="manage_window"),))
    agent = NeonAgent(provider, executor=executor, max_history_bytes=1, recent_history_turns=1)
    fill_history(agent)
    agent.respond("Close Chrome.")
    assert len(provider.generate.call_args.args[0].messages) == 3
    confirm.assert_called_once()
    windows.perform.assert_not_called()
    assert agent.last_tool_results[-1].status == "permission_denied"


def test_large_tool_projection_keeps_all_statuses_and_reasons_and_leaves_original_intact():
    reason = "The interactive Windows desktop has not been verified for this feature."
    value = {
        "verification": "partial",
        "path": r"C:\Synthetic\report.txt",
        "capabilities": {
            name: {"status": "unverified", "reason": reason, "id": f"cap-{name}"}
            for name in ("audio", "mouse", "windows", "apps")
        },
    }
    result = ToolResult(name="get_desktop_capabilities", ok=True, value=value)
    wire = result.provider_payload(compact=True)["output"]
    for group in wire["shared_capability_reasons"]:
        for name in group["capabilities"]:
            assert wire["capabilities"][name] | {"reason": group["reason"]} == result.value["capabilities"][name]
    assert wire["verification"] == value["verification"] and wire["path"] == value["path"]
    assert result.provider_payload() == {"output": value}
    assert "shared_capability_reasons" not in result.value
    denial = ToolResult(name="delete_item", id="pending-call", ok=False, status="confirmation_required",
                        error="Confirm in the terminal.", value={"path": value["path"]})
    assert denial.provider_payload(compact=True) == denial.provider_payload()
    pending = denial.model_copy(update={"value": None})
    assert pending.provider_payload(compact=True) == {
        "status": "confirmation_required", "error": "Confirm in the terminal.",
    }
