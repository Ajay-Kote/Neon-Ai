"""Characterize turn identity, continuation receipts and release ordering."""

import pytest

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.llm.base import LLMProvider, LLMResponse, ProviderError, ToolCall
from neon.llm.request_budget import cancel_provider_request
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from neon.voice.errors import RecordingCancelled


@pytest.mark.parametrize("ending", ["success", "continuation_error", "cancelled"])
def test_mocked_turn_trace(ending):
    events = []
    turn_ids = set()
    execution_ids = []
    native_reply = object()
    cancelled = False

    def checkpoint():
        if cancelled:
            raise RecordingCancelled()

    def audit(name, outcome, *, context, execution_id):
        turn_ids.add(context.turn_id)
        execution_ids.append(execution_id)
        events.append(("audit", name, outcome, context.request_id, context.provider, context.model))

    class Provider(LLMProvider):
        def generate(self, request):
            assert cancel_provider_request.get() is checkpoint
            turn_ids.add(request.turn_id)
            exchanges = request.tool_exchanges
            events.append(("request", tuple(message.text for message in request.messages),
                           tuple(tool.name for tool in request.tools), request.allow_tool_calls,
                           tuple((result.id, result.status) for exchange in exchanges for result in exchange.results)))
            if exchanges:
                assert exchanges[0].response.provider_state is native_reply
                assert exchanges[0].results[0].value == {"recorded": True}
                if ending == "continuation_error":
                    raise ProviderError("Transport failed.", "network")
                return LLMResponse(text="Recorded.")
            return LLMResponse(
                tool_calls=(ToolCall(name="record_value", id="first"), ToolCall(name="record_value", id="second")),
                request_id="initial-request", provider_name="fixture", model_name="fixture-model",
                provider_state=native_reply,
            )

        def release_turn(self, turn_id):
            turn_ids.add(turn_id)
            events.append(("release",))

    registry = ToolRegistry()

    @registry.tool("record_value", "Record a fixture value.", NoArguments, category="test",
                   capabilities=frozenset({"system"}), permission=PermissionLevel.CONFIRM)
    def record_value():
        nonlocal cancelled
        events.append(("handler",))
        cancelled = ending == "cancelled"
        return {"recorded": True}

    def confirm(tool, _arguments):
        events.append(("confirm", tool.name))
        return True

    agent = NeonAgent(Provider(), executor=ToolExecutor(registry, PermissionPolicy(confirm), audit))
    if ending == "success":
        assert agent.respond("Record the value.", check_cancelled=checkpoint).user_text == "Recorded."
    elif ending == "continuation_error":
        with pytest.raises(ToolSequenceError, match="Transport failed") as error:
            agent.respond("Record the value.", check_cancelled=checkpoint)
        assert error.value.results == agent.last_tool_results
    else:
        with pytest.raises(RecordingCancelled):
            agent.respond("Record the value.", check_cancelled=checkpoint)

    def audit_event(outcome):
        return ("audit", "record_value", outcome, "initial-request", "fixture", "fixture-model")

    first_request = ("request", ("Record the value.",), ("record_value",), True, ())
    expected = [first_request, ("confirm", "record_value"), audit_event("started"),
                ("handler",), audit_event("succeeded")]
    if ending != "cancelled":
        expected.extend((audit_event("duplicate"), (*first_request[:-1], (("first", "success"), ("second", "duplicate")))))
    assert events == [*expected, ("release",)]
    assert len(turn_ids) == 1
    assert execution_ids[0] == execution_ids[1]
    if ending != "cancelled":
        assert execution_ids[2] != execution_ids[0]
    assert [result.status for result in agent.last_tool_results] == (
        ["success"] if ending == "cancelled" else ["success", "duplicate"]
    )
    assert cancel_provider_request.get() is None
