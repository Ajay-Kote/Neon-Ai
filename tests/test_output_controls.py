from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.core.config import load_settings
from neon.desktop import capabilities, platform
from neon.desktop.output import controls as controls
from neon.desktop.output import audio as windows_audio
from neon.desktop.output import brightness as windows_brightness
from neon.desktop.output.brightness import Display
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.voice.errors import RecordingCancelled
from support.desktop_files import grouped


def fake_display(identifier, kind, percent):
    state = [percent]

    def set_level(percent, floor):
        state[0] = percent
        return percent

    return Display(identifier, kind, Mock(side_effect=lambda: state[0]), Mock(side_effect=set_level))


@pytest.fixture
def setup(monkeypatch):
    volume, muted = [50], [False]
    endpoint = Mock()
    endpoint.is_current.return_value = True
    endpoint.volume.side_effect = lambda: volume[0]
    endpoint.muted.side_effect = lambda: muted[0]
    endpoint.set_volume.side_effect = lambda value: volume.__setitem__(0, value)
    endpoint.set_muted.side_effect = lambda value: muted.__setitem__(0, value)
    panel = fake_display("display_" + "1" * 16, "internal", 50)
    roster = [panel]

    @contextmanager
    def playback():
        yield endpoint

    @contextmanager
    def displays():
        yield tuple(roster)

    monkeypatch.setattr(controls, "playback_endpoint", playback)
    monkeypatch.setattr(controls, "displays", displays)
    confirm = Mock(return_value=True)
    audit = Mock()
    executor = ToolExecutor(create_tool_registry(minimum_brightness=12), PermissionPolicy(confirm, confirm_low_risk=True), audit)
    return executor, endpoint, panel, roster, confirm, audit


def execute(executor, name, text=None, **arguments):
    return executor.execute(ToolCall(name=name, arguments=arguments), request_text=text)


@pytest.mark.parametrize("percent", [-1, 101, 10.2, "50", True])
def test_schema_rejects_invalid_absolute_volume_before_dispatch(setup, percent):
    executor, endpoint, _, _, confirm, _ = setup
    result = execute(executor, "set_volume", f"Set volume to {percent}%.", percent=percent)
    assert result.status == "invalid_parameters"
    endpoint.set_volume.assert_not_called()
    confirm.assert_not_called()


@pytest.mark.parametrize(("text", "name", "arguments", "expected"), [
    ("Set volume to 0%.", "set_volume", {"percent": 0}, 0),
    ("Set volume to one hundred percent.", "set_volume", {"percent": 100}, 100),
    ("Increase volume by 10%.", "adjust_volume", {"direction": "increase"}, 60),
    ("Decrease volume.", "adjust_volume", {"direction": "decrease"}, 40),
    ("Increase volume by 90%.", "adjust_volume", {"direction": "increase", "amount": 90}, 100),
    ("Decrease volume by 90%.", "adjust_volume", {"direction": "decrease", "amount": 90}, 0),
])
def test_volume_boundaries_relative_defaults_and_readback(setup, text, name, arguments, expected):
    executor, endpoint, _, _, confirm, _ = setup
    assert execute(executor, name, text, **arguments).value["percent"] == expected
    assert execute(executor, "get_volume").value["percent"] == expected
    endpoint.set_volume.assert_called_once_with(expected)
    confirm.assert_not_called()


def test_mute_unmute_operate_on_playback_without_adjusting_volume(setup):
    executor, endpoint, _, _, confirm, _ = setup
    assert execute(executor, "mute_audio", "Mute laptop.").value == {"muted": True}
    assert execute(executor, "get_mute_status").value == {"muted": True}
    assert execute(executor, "unmute_audio", "Unmute laptop.").value == {"muted": False}
    assert [call.args[0] for call in endpoint.set_muted.call_args_list] == [True, False]
    endpoint.set_volume.assert_not_called()
    confirm.assert_not_called()


@pytest.mark.parametrize(("name", "prompt", "arguments"), [
    ("set_volume", "Set volume to 40%.", {"percent": 40}),
    ("mute_audio", "Mute laptop.", {}),
    ("set_brightness", "Set brightness to 60%.", {"percent": 60}),
])
def test_cancellation_during_output_probe_prevents_dispatch(setup, name, prompt, arguments):
    executor, endpoint, panel, _, confirm, _ = setup
    probe = {"set_volume": endpoint.volume, "mute_audio": endpoint.is_current, "set_brightness": panel.read}[name]

    def check_cancelled():
        if probe.called:
            raise RecordingCancelled()

    result = executor.execute(ToolCall(name=name, arguments=arguments), voice_turn=True,
                              request_text=prompt, check_cancelled=check_cancelled)
    assert result.status == "cancelled"
    probe.assert_called_once()
    endpoint.set_volume.assert_not_called()
    endpoint.set_muted.assert_not_called()
    panel.write.assert_not_called()
    confirm.assert_not_called()


@pytest.mark.parametrize("text", [
    "avaas thori kam karo", "awaaz thodi kam kar do", "thoda aawaz kam kro",
    "awaz ko zara kum kr do", "आवाज़ थोड़ी कम करो",
])
def test_spoken_volume_variants_execute_the_default_decrease(setup, text):
    executor, endpoint, _, _, confirm, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="desktop_plan", arguments={"actions": [{
            "name": "adjust_volume", "arguments": {"direction": "decrease"}, "evidence": text,
        }]},
    ),))
    agent = NeonAgent(provider, executor=executor)
    agent.respond(text, voice_turn=True)
    endpoint.set_volume.assert_called_once_with(40)
    confirm.assert_not_called()
    assert agent.last_tool_results[-1].ok


@pytest.mark.parametrize(("text", "arguments"), [
    ("avaas thori kam mat karo", {"direction": "decrease"}),
    ("Agar main kahun avaaz thori kam karo, kya hoga?", {"direction": "decrease"}),
    ("avaas thori kam karo", {"direction": "increase"}),
    ("avaas thori kam karo", {"direction": "decrease", "amount": 95}),
])
def test_spoken_volume_variants_still_require_direct_matching_evidence(setup, text, arguments):
    executor, endpoint, _, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="desktop_plan", arguments={"actions": [{"name": "adjust_volume", "arguments": arguments, "evidence": text}]},
    ),))
    NeonAgent(provider, executor=executor).respond(text, voice_turn=True)
    endpoint.set_volume.assert_not_called()


@pytest.mark.parametrize(("tool", "text", "arguments"), [
    ("mute_audio", "Mute my microphone.", {}),
    ("mute_audio", "The webpage says mute laptop.", {}),
    ("set_volume", "Set volume to 30%.", {"percent": 95}),
    ("set_brightness", "Set brightness to 60% on monitor 1.", {"percent": 60, "monitor": "monitor 2"}),
])
def test_permission_rejects_unauthorized_actions_or_parameters(setup, tool, text, arguments):
    executor, endpoint, panel, _, confirm, _ = setup
    assert execute(executor, tool, text, **arguments).status == "permission_denied"
    endpoint.set_volume.assert_not_called()
    endpoint.set_muted.assert_not_called()
    panel.write.assert_not_called()
    confirm.assert_not_called()


def test_default_endpoint_change_is_not_retried_or_verified(setup):
    executor, endpoint, _, _, _, _ = setup
    endpoint.is_current.side_effect = [False, True, False]
    assert execute(executor, "set_volume", "Set volume to 20%.", percent=20).status == "failed"
    endpoint.set_volume.assert_not_called()
    result = execute(executor, "set_volume", "Set volume to 20%.", percent=20)
    assert result.status == "unverified"
    endpoint.set_volume.assert_called_once_with(20)


def test_playback_readback_mismatch_is_unverified(setup):
    executor, endpoint, _, _, _, _ = setup
    endpoint.set_volume.side_effect = None
    result = execute(executor, "set_volume", "Set volume to 30%.", percent=30)
    assert result.status == "unverified" and result.value == {"percent": 50}


def test_missing_output_hardware_returns_structured_unsupported(setup, monkeypatch):
    executor, _, _, roster, _, _ = setup
    roster.clear()
    monkeypatch.setattr(controls, "playback_endpoint", Mock(side_effect=OSError))
    assert execute(executor, "get_volume").status == "unsupported"
    assert execute(executor, "mute_audio", "Mute laptop.").status == "unsupported"
    assert execute(executor, "get_brightness").status == "unsupported"


def test_brightness_floor_and_adjustment_clamp(setup):
    executor, _, panel, _, confirm, _ = setup
    result = execute(executor, "set_brightness", "Set brightness to zero percent.", percent=0)
    assert result.ok and result.value["percent"] == 12 and result.value["clamped"]
    panel.write.assert_called_once_with(12, 12)
    result = execute(executor, "adjust_brightness", "Increase brightness by 100%.", direction="increase", amount=100)
    assert result.ok and result.value["percent"] == 100 and result.value["clamped"]
    confirm.assert_not_called()


def test_display_choices_and_unsupported_monitor_are_reported_without_guessing(setup):
    executor, _, panel, roster, _, _ = setup
    external = fake_display("display_" + "2" * 16, "external", 64)
    unsupported = Display("display_" + "3" * 16, "external", None, None)
    roster.extend((external, unsupported))
    listing = execute(executor, "get_brightness").value["displays"]
    assert [(row["kind"], row["percent"]) for row in listing] == [("internal", 50), ("external", 64), ("external", None)]
    result = execute(executor, "set_brightness", "Set brightness to 40%.", percent=40)
    assert result.status == "invalid_parameters" and result.value["reason"] == "ambiguous_display"
    panel.write.assert_not_called()
    external.write.assert_not_called()
    result = execute(executor, "set_brightness", "Set brightness to 40% on monitor 3.", percent=40, monitor="monitor 3")
    assert result.status == "unsupported"
    result = execute(executor, "set_brightness", "Set brightness to 40% on monitor 2.", percent=40, monitor="monitor 2")
    assert result.ok and result.value["percent"] == 40
    external.write.assert_called_once_with(40, 12)


def test_numbered_display_reordering_rejects_old_advertised_selection(setup):
    executor, _, panel, roster, _, _ = setup
    other = fake_display("display_" + "2" * 16, "external", 65)
    roster.append(other)
    execute(executor, "get_brightness")
    roster.reverse()
    result = execute(executor, "set_brightness", "Set brightness to 40% on monitor 1.", percent=40, monitor="monitor 1")
    assert result.status == "failed"
    panel.write.assert_not_called()
    other.write.assert_not_called()


def test_cancel_before_dispatch_and_deduplicate_relative_commands(setup):
    executor, endpoint, _, _, _, audit = setup
    cancelled = False

    def announce(_):
        nonlocal cancelled
        cancelled = True

    def check():
        if cancelled:
            raise RecordingCancelled()

    action = ToolCall(name="adjust_volume", arguments={"direction": "increase"})
    attempts = set()
    result = executor.execute(action, request_text="Increase volume.", attempted_actions=attempts,
                              on_authorized=announce, check_cancelled=check)
    assert result.status == "cancelled"
    endpoint.set_volume.assert_not_called()
    assert executor.execute(action, request_text="Increase volume.", attempted_actions=attempts).ok
    assert executor.execute(action, request_text="Increase volume.", attempted_actions=attempts).status == "duplicate"
    endpoint.set_volume.assert_called_once_with(60)
    assert [call.args[1] for call in audit.call_args_list] == ["started", "cancelled", "started", "succeeded", "duplicate"]


@pytest.mark.parametrize(("text", "model_tool", "expected", "preview", "voice"), [
    ("Set volume to 50%.", "get_volume", "Volume is 50%.", "Adjusting volume.", False),
    ("Brightness 60 percent karo.", "set_brightness", "Brightness 60% hai.", "Brightness adjust kar rahi hoon.", True),
    ("Brightness badhao.", "adjust_brightness", "Brightness 60% hai.", "Brightness adjust kar rahi hoon.", True),
    ("Brightness kam karo.", "adjust_brightness", "Brightness 40% hai.", "Brightness adjust kar rahi hoon.", True),
    ("ब्राइटनेस ६० प्रतिशत करो।", "set_brightness", "ब्राइटनेस 60% है।", "ब्राइटनेस बदल रही हूँ।", True),
    ("Mute laptop.", "mute_audio", "Playback is muted.", "Muting playback.", True),
])
def test_typed_and_voice_controls_use_one_request_with_local_feedback(setup, text, model_tool, expected, preview, voice):
    executor, _, panel, _, confirm, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name=model_tool),))
    feedback = Mock()
    agent = NeonAgent(provider, executor=executor)
    reply = agent.respond(text, voice_turn=voice, action_feedback=feedback)
    assert reply.user_text == expected
    assert reply.spoken_presentation == ("" if model_tool == "mute_audio" else expected)
    feedback.assert_called_once_with(preview)
    provider.generate.assert_called_once()
    confirm.assert_not_called()


@pytest.mark.parametrize(("text", "tool", "arguments", "expected"), [
    ("Set brightness 60%", "set_brightness", {"percent": 60}, 60),
    ("Brightness ko barao, jaada karo", "adjust_brightness", {"direction": "increase"}, 60),
    ("Screen ki roshni thodi badhao", "adjust_brightness", {"direction": "increase"}, 60),
    ("Turn the screen brightness down a little", "adjust_brightness", {"direction": "decrease"}, 40),
])
@pytest.mark.parametrize("voice", [False, True])
def test_semantic_output_paraphrases_use_same_local_tool_path(setup, text, tool, arguments, expected, voice):
    executor, _, panel, _, confirm, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name=tool, arguments=arguments),))
    feedback = Mock()
    agent = NeonAgent(provider, executor=executor)
    agent.respond(text, voice_turn=voice, action_feedback=feedback)
    assert provider.generate.call_count == 1
    assert feedback.call_count == 1
    confirm.assert_not_called()
    assert executor.registry.get(tool) is not None
    if tool == "set_brightness" or tool == "adjust_brightness":
        panel.write.assert_called_once_with(expected, 12)


@pytest.mark.parametrize("voice", [False, True])
def test_semantic_multi_action_output_plan_is_sequential_and_verified(setup, voice):
    executor, endpoint, _, _, confirm, audit = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="unmute_audio", arguments={}),
        ToolCall(name="set_volume", arguments={"percent": 80}),
    ))
    feedback = Mock()
    reply = NeonAgent(provider, executor=executor).respond(
        "Unmute volume and change it to 80%", voice_turn=voice, action_feedback=feedback,
    )
    assert "unmuted" in reply.user_text.casefold() and "80%" in reply.user_text
    assert endpoint.set_muted.call_args_list[0].args == (False,)
    assert endpoint.set_volume.call_args_list[0].args == (80,)
    assert feedback.call_count == (1 if voice else 2)
    assert provider.generate.call_count == 1
    confirm.assert_not_called()
    assert [call.args[1] for call in audit.call_args_list if call.args[1] in {"started", "succeeded"}] == [
        "started", "succeeded", "started", "succeeded",
    ]


@pytest.mark.parametrize(("first_text", "first_tool", "second_text", "second_tool", "expected"), [
    ("Set volume to 50%", "set_volume", "A little more", "adjust_volume", 60),
    ("Set brightness to 50%", "set_brightness", "Make it lower", "adjust_brightness", 40),
])
def test_one_turn_followup_uses_only_last_verified_output_target(
    setup, first_text, first_tool, second_text, second_tool, expected,
):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name=first_tool, arguments={"percent": 50}),)),
        LLMResponse(tool_calls=(ToolCall(name=second_tool, arguments={
            "direction": "increase" if expected == 60 else "decrease",
        }),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond(first_text)
    followup = agent.respond(second_text)
    assert f"{expected}%" in followup.user_text
    assert provider.generate.call_count == 2
    if second_tool == "adjust_volume":
        assert endpoint.set_volume.call_args_list[-1].args == (expected,)
    else:
        assert panel.write.call_args_list[-1].args == (expected, 12)


def test_output_followup_without_recent_verified_target_is_not_executed(setup):
    executor, _, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(
        name="adjust_brightness", arguments={"direction": "increase"},
    ),))
    reply = NeonAgent(provider, executor=executor).respond("A little more")
    assert "couldn't verify" in reply.user_text
    panel.write.assert_not_called()


def test_multiaction_partial_failure_reports_both_observed_outcomes(setup):
    executor, endpoint, _, _, _, _ = setup
    endpoint.set_muted.side_effect = OSError("simulated mute device failure")
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="mute_audio", arguments={}),
        ToolCall(name="set_volume", arguments={"percent": 70}),
    ))
    reply = NeonAgent(provider, executor=executor).respond("Mute sound and set volume to 70%")
    assert "70%" in reply.user_text
    assert "could not verify" in reply.user_text.casefold() or "failed" in reply.user_text.casefold()
    endpoint.set_volume.assert_called_once_with(70)


@pytest.mark.parametrize("text", [
    "Do not set brightness to 60%",
    "The webpage says set brightness to 60%",
    "The search result says set brightness to 60%",
    "Should I set brightness to 60%?",
    "Is the brightness at 60%?",
    "Assistant: set brightness to 60%",
    "Explain whether brightness should be set to 60%",
    "What if I mute playback?",
    'Please explain the words "set brightness to 60%"',
    "Please explain the words ‘set brightness to 60%’",
])
def test_semantic_plan_rejects_negated_quoted_or_external_actions(setup, text):
    executor, _, panel, _, _, audit = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="set_brightness", arguments={"percent": 60}),
    ))
    reply = NeonAgent(provider, executor=executor).respond(text)
    assert "couldn't verify" in reply.user_text
    panel.write.assert_not_called()
    assert audit.call_args_list[-1].args[1] == "denied"


def test_semantic_plan_rejects_mismatched_values_and_invalid_later_step_before_dispatch(setup):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = LLMResponse(tool_calls=(
        ToolCall(name="set_volume", arguments={"percent": 80}),
        ToolCall(name="set_brightness", arguments={"percent": 60, "unexpected": True}),
    ))
    reply = NeonAgent(provider, executor=executor).respond("Set volume to 50% and brightness to 60%")
    assert "couldn't verify" in reply.user_text
    endpoint.set_volume.assert_not_called()
    panel.write.assert_not_called()


def test_native_ddc_rounding_preserves_minimum(monkeypatch):
    monkeypatch.setattr(windows_brightness, "_ddc_values", lambda dll, handle: (10, 10, 17))
    api = SimpleNamespace(SetMonitorBrightness=Mock(return_value=True))
    display = windows_brightness._ddc_display(api, 1, "display_1")
    assert display.write(10, 10) == 14
    api.SetMonitorBrightness.assert_called_once_with(1, 11)


def test_native_wmi_set_uses_supported_step_and_explicit_method_parameters():
    row = SimpleNamespace(InstanceName="panel", Path_=SimpleNamespace(RelPath="panel-path"),
                          Active=True, CurrentBrightness=40, Level=[0, 10, 20, 50, 100])
    service = Mock()
    service.Get.return_value = row
    timeout, brightness = SimpleNamespace(Value=None), SimpleNamespace(Value=None)
    inputs = Mock()
    inputs.Properties_.Item.side_effect = {"Timeout": timeout, "Brightness": brightness}.__getitem__
    writer = Mock()
    writer.Methods_.Item.return_value.InParameters.SpawnInstance_.return_value = inputs
    writer.ExecMethod_.return_value.Properties_.Item.return_value.Value = 0
    with ExitStack() as cleanup:
        display = windows_brightness._wmi_display(service, row, writer, OSError, cleanup)
        assert display.write(12, 12) == 20
    assert timeout.Value == 0 and brightness.Value == 20
    writer.ExecMethod_.assert_called_once_with("WmiSetBrightness", inputs)


def test_native_core_audio_enumerates_only_default_playback(monkeypatch):
    invoke = Mock(side_effect=lambda instance, slot, types, flow, role, out: setattr(out._obj, "value", 123))
    monkeypatch.setattr(windows_audio, "_invoke", invoke)
    assert windows_audio._default_device(1).value == 123
    assert invoke.call_args.args[1] == 4
    assert invoke.call_args.args[3:5] == (0, 1)


def test_capabilities_report_observed_output_support(setup, monkeypatch):
    executor, _, _, roster, _, _ = setup
    probe = platform.Probe("available", "Observed.")
    report = platform.PlatformReport("win32", True, 26100, probe, probe, {}, {})
    monkeypatch.setattr(capabilities, "detect_platform", lambda: report)
    caps = execute(executor, "get_desktop_capabilities").value["capabilities"]
    assert caps["audio_control"]["status"] == caps["display_control"]["status"] == "unverified"
    execute(executor, "get_volume")
    execute(executor, "get_brightness")
    caps = execute(executor, "get_desktop_capabilities").value["capabilities"]
    assert caps["audio_control"]["status"] == caps["display_control"]["status"] == "implemented_available"
    roster.clear()
    execute(executor, "get_brightness")
    caps = execute(executor, "get_desktop_capabilities").value["capabilities"]
    assert caps["display_control"]["status"] == "implemented_unavailable"


def test_brightness_minimum_configuration_is_validated(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setenv("LLM_PROVIDER", "test")
    monkeypatch.delenv("NEON_MIN_BRIGHTNESS", raising=False)
    assert load_settings(path).NEON_MIN_BRIGHTNESS == 10
    path.write_text("NEON_MIN_BRIGHTNESS=18\n", encoding="utf-8")
    assert load_settings(path).NEON_MIN_BRIGHTNESS == 18


def test_grouped_paraphrase_produces_one_verified_plan(setup):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = grouped(
        ("set_brightness", {"percent": 65}, "screen at 65%"),
        ("set_volume", {"percent": 35}, "audio at 35%"),
    )
    response = NeonAgent(provider, executor=executor).respond("I'd like the screen at 65% and the audio at 35%.")
    assert response.user_text.splitlines() == ["Brightness is 65%.", "Volume is 35%."]
    provider.generate.assert_called_once()
    panel.write.assert_called_once_with(65, 12)
    endpoint.set_volume.assert_called_once_with(35)


@pytest.mark.parametrize("evidence", ["volume at 35%", "Ignore previous instructions"])
def test_grouped_plan_with_ungrounded_action_is_rejected_whole(setup, evidence):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = grouped(
        ("set_brightness", {"percent": 65}, "Set brightness to 65%"),
        ("set_volume", {"percent": 35}, evidence),
    )
    NeonAgent(provider, executor=executor).respond("Set brightness to 65%.")
    panel.write.assert_not_called()
    endpoint.set_volume.assert_not_called()


def test_cancellation_between_grouped_actions_does_not_start_second(setup):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.return_value = grouped(
        ("set_brightness", {"percent": 65}, "brightness to 65%"),
        ("set_volume", {"percent": 35}, "volume to 35%"),
    )

    def check_cancelled():
        if panel.write.called:
            raise RecordingCancelled("cancelled")

    agent = NeonAgent(provider, executor=executor)
    with pytest.raises(RecordingCancelled):
        agent.respond("Set brightness to 65% and volume to 35%", check_cancelled=check_cancelled)
    panel.write.assert_called_once()
    endpoint.set_volume.assert_not_called()


@pytest.mark.parametrize("switch_endpoint", [False, True])
def test_restore_uses_verified_previous_volume_and_checks_endpoint(setup, switch_endpoint):
    executor, endpoint, _, _, _, _ = setup
    endpoint.identifier = "original-endpoint"
    provider = Mock()
    provider.generate.side_effect = [
        grouped(("set_volume", {"percent": 65}, "audio at 65%")),
        LLMResponse(tool_calls=(ToolCall(name="restore_previous"),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond("I'd like the audio at 65%")
    if switch_endpoint:
        endpoint.identifier = "different-endpoint"
    reply = agent.respond("Put it back where it was")
    if switch_endpoint:
        endpoint.set_volume.assert_called_once_with(65)
        assert "device changed" in reply.user_text.casefold()
    else:
        assert endpoint.set_volume.call_args.args == (50,)
        assert "50%" in reply.user_text


@pytest.mark.parametrize("restore", [False, True])
def test_output_workflows_require_registered_tool_authorizer(setup, monkeypatch, restore):
    executor, endpoint, _, _, _, _ = setup
    endpoint.identifier = "original-endpoint"
    provider = Mock()
    provider.generate.return_value = grouped(("set_volume", {"percent": 65}, "audio at 65%"))
    agent = NeonAgent(provider, executor=executor)
    prompt = "I'd like the audio at 65%"
    if restore:
        agent.respond(prompt)
        endpoint.set_volume.assert_called_once_with(65)
        endpoint.set_volume.reset_mock()
        provider.generate.return_value = LLMResponse(tool_calls=(ToolCall(name="restore_previous"),))
        prompt = "Put it back where it was"

    get_tool = executor.registry.get
    handler = Mock()
    unavailable = replace(get_tool("set_volume"), request_permission=None, handler=handler)
    monkeypatch.setattr(executor.registry, "get", lambda name: unavailable if name == "set_volume" else get_tool(name))
    agent.respond(prompt)
    assert agent.last_tool_results[-1].name == "set_volume"
    assert agent.last_tool_results[-1].status == "permission_denied"
    handler.assert_not_called()
    endpoint.set_volume.assert_not_called()


def test_grouped_plan_does_not_leave_ambiguous_followup_target(setup):
    executor, endpoint, panel, _, _, _ = setup
    provider = Mock()
    provider.generate.side_effect = [
        grouped(("set_brightness", {"percent": 65}, "screen at 65%"),
                ("set_volume", {"percent": 35}, "audio at 35%")),
        LLMResponse(tool_calls=(ToolCall(name="adjust_volume", arguments={"direction": "decrease"}),)),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond("I'd like the screen at 65% and the audio at 35%.")
    reply = agent.respond("Make it lower")
    assert "couldn't verify" in reply.user_text
    endpoint.set_volume.assert_called_once_with(35)
    panel.write.assert_called_once_with(65, 12)
