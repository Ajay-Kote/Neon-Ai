import asyncio
from threading import Event
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.voice import cli
from neon.voice.errors import RecordingCancelled
from neon.voice.trust import read_trust


@pytest.fixture
def trusted(tmp_path):
    path = tmp_path / "voice-trust.json"
    settings = Settings(LLM_PROVIDER="test", GROQ_API_KEY="private-original-key",
                        NEON_STT_CLOUD_ENABLED=True, NEON_TTS_CLOUD_ENABLED=True)

    def create(**changes):
        configured = Settings.model_validate({**settings.model_dump(), **changes}) if changes else settings
        voice = cli.VoiceCommands(configured, Mock(), trust_path=path)
        voice.bind_agent(Mock(), lambda: ("test", "test-model"))
        return voice

    first = create()
    first.console.input.side_effect = ["yes"] * 5
    first.handle("trust on")
    return first, create, path


def test_restore_authorizations_without_prompting_or_starting_mic(trusted, monkeypatch):
    first, create, path = trusted
    first.handle("reply off")
    first.close()
    assert "private-original-key" not in path.read_text()
    second = create()
    monkeypatch.setattr(second.recorder, "record", Mock(side_effect=AssertionError("microphone opened")))
    monkeypatch.setattr(cli, "load_detector", Mock(side_effect=AssertionError("detector loaded")))
    second.restore_trust()
    assert second.recorder.enabled and second.cloud_consent.granted
    assert second.tts.enabled and second.tts.cloud_authorized and not second.reply_enabled
    assert second.tts.reply_voice == "en-GB-SoniaNeural"
    second.console.input.assert_not_called()
    second.recorder.record.assert_not_called()
    assert "Free plan self-confirmed" in str(second.console.print.call_args_list)


@pytest.mark.parametrize(("changes", "mic", "stt", "edge"), [
    ({"GROQ_API_KEY": "new-credential"}, True, False, True),
    ({"NEON_STT_CLOUD_ENABLED": False}, True, False, True),
    ({"NEON_MIC_DEVICE": 2}, False, True, True),
    ({"NEON_TTS_PROVIDER": "sapi"}, True, True, False),
    ({"NEON_TTS_CLOUD_ENABLED": False}, True, True, False),
])
def test_changed_scope_removes_affected_grants(trusted, changes, mic, stt, edge, monkeypatch):
    first, create, path = trusted
    first.handle("wake autostart on")
    monkeypatch.setattr(cli, "load_detector", Mock(side_effect=AssertionError("detector loaded")))
    second = create(**changes)
    if mic and stt:
        # Edge changes are independent of the wake scope.
        monkeypatch.setattr(cli, "load_detector", Mock(return_value=(Mock(), Mock(), Mock())))
    second.restore_trust()
    assert (second.recorder.enabled, second.cloud_consent.granted, second.tts.cloud_authorized) == (mic, stt, edge)
    saved = read_trust(path)
    assert bool(saved.wake_autostart) == (mic and stt)
    third = create()
    third.restore_trust()
    assert (third.recorder.enabled, third.cloud_consent.granted, third.tts.cloud_authorized) == (mic, stt, edge)


def test_wake_route_change_only_revokes_autostart(trusted):
    first, create, path = trusted
    first.handle("wake autostart on")
    second = create(LLM_PROVIDER="other")
    second.restore_trust()
    assert second.recorder.enabled and second.cloud_consent.granted and second.tts.cloud_authorized
    assert second._wake_detector is None and read_trust(path).wake_autostart is None


def test_individual_revocation_survives_restart(trusted):
    first, create, path = trusted
    first.handle("wake autostart on")
    first.handle("stt off")
    first.handle("tts off")
    assert not first.cloud_consent.granted and not first.tts.cloud_authorized
    saved = read_trust(path)
    assert saved.microphone and saved.wake_autostart is None
    second = create()
    second.restore_trust()
    assert second.recorder.enabled and not second.cloud_consent.granted and not second.tts.cloud_authorized


def test_trust_reset_keeps_active_permissions_and_off_revokes_them(trusted):
    first, create, path = trusted
    first.handle("trust reset")
    assert not path.exists() and first.cloud_consent.granted and first.recorder.enabled
    first.handle("trust off")
    assert not first.recorder.enabled and not first.cloud_consent.granted and not first.tts.enabled and not first.reply_enabled
    second = create()
    second.restore_trust()
    assert not second.recorder.enabled and not second.cloud_consent.granted


def test_corrupt_file_fails_closed_and_can_be_cleared(trusted):
    _, create, path = trusted
    path.write_text('{"private-corrupt-value": true}')
    voice = create(NEON_VOICE_ENABLED=True, NEON_TTS_ENABLED=True)
    voice.restore_trust()
    assert not voice.recorder.enabled and not voice.cloud_consent.granted and not voice.tts.enabled
    assert "private-corrupt-value" not in str(voice.console.print.call_args_list)
    voice.handle("trust reset")
    assert not path.exists()


def test_autostart_requires_separate_choice_and_joins_capture_before_revocation(trusted, monkeypatch):
    first, create, path = trusted
    loader = Mock()
    monkeypatch.setattr(cli, "load_detector", loader)
    first.handle("wake autostart on")
    loader.assert_not_called()
    opened, closed = Event(), Event()

    class Prompt:
        async def prompt_async(self, _):
            assert await asyncio.to_thread(opened.wait, 2)
            return "/voice trust off"

    loader.return_value = (Mock(), Mock(), Prompt)
    second = create()
    second.restore_trust()
    assert not opened.is_set()

    def record(*, wake_capture):
        opened.set()
        assert wake_capture.stop.wait(2)
        closed.set()
        raise RecordingCancelled()

    monkeypatch.setattr(second.recorder, "record", record)
    command = second.read_input()
    assert closed.is_set() and command == "/voice trust off"
    second.handle(command.removeprefix("/voice "))
    assert not path.exists() and not second.recorder.enabled and second._wake_detector is None


def test_declining_free_plan_cannot_persist_groq_or_enable_autostart(trusted):
    first, _, path = trusted
    first.console.input.side_effect = ["yes", "no", "yes", "yes"]
    first.handle("trust on")
    first.handle("wake autostart on")
    saved = read_trust(path)
    assert saved.microphone and saved.edge and saved.groq_free_plan is None and saved.groq_upload is None
    assert saved.wake_autostart is None


def test_free_plan_attestation_alone_never_authorizes_upload(trusted):
    first, create, path = trusted
    first.console.input.side_effect = ["yes", "yes", "no", "yes", "yes"]
    first.handle("trust on")
    saved = read_trust(path)
    assert saved.groq_free_plan and saved.groq_upload is None
    second = create()
    second.restore_trust()
    assert not second.cloud_consent.granted


def test_autostart_off_leaves_current_wake_armed_but_disables_it_on_restart(trusted, monkeypatch):
    first, create, path = trusted
    detector = (Mock(), Mock(), Mock())
    load = Mock(return_value=detector)
    monkeypatch.setattr(cli, "load_detector", load)
    first.handle("wake on")
    first.handle("wake autostart on")
    first.handle("wake autostart off")
    assert first._wake_detector is detector and read_trust(path).wake_autostart is None
    second = create()
    second.restore_trust()
    assert second._wake_detector is None
    load.assert_called_once()
