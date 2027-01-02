"""Phase 5C1 local status boundary; no audio, titles, playback or account access."""
import asyncio
import json
import subprocess
import sys
from unittest.mock import Mock

import pytest

from neon.communication import media as m, media_worker as w
from neon.communication.cli import CommunicationCommands
from neon.communication.contracts import ConnectorError
from neon.tools.execution import ToolExecutionCancelled


def process(payload, code=0, stderr=b"private error"):
    return subprocess.CompletedProcess([], code, stdout=payload, stderr=stderr)


@pytest.mark.parametrize("code,label", list(m.PLAYBACK_STATES.items()))
def test_worker_only_gets_current_source_and_playback(code, label):
    session, manager = Mock(), Mock()
    session.source_app_user_model_id = "Fixture.Media\n\x1b\u202e [bold]"
    session.get_playback_info.return_value.playback_status = code
    manager.get_current_session.return_value = session

    async def factory():
        return manager

    result = asyncio.run(w.inspect(factory))
    assert result == m.MediaStatus(label, "Fixture.Media [bold]")
    assert "Fixture.Media" not in repr(result)
    assert manager.get_current_session.call_count == 2
    assert [call[0] for call in session.method_calls] == ["get_playback_info", "get_playback_info"]
    session.try_get_media_properties_async.assert_not_called()
    manager.get_sessions.assert_not_called()


def test_worker_no_current_session():
    manager = Mock()
    manager.get_current_session.return_value = None

    async def factory():
        return manager

    assert asyncio.run(w.inspect(factory)) == m.MediaStatus("no_session")


@pytest.mark.parametrize("change", ["source", "status", "none", "new_session", "unknown", "bad_source", "float", "bool"])
def test_worker_fails_closed_on_change_or_invalid_state(change):
    manager, a, b = Mock(), Mock(), Mock()
    for obj in (a, b):
        obj.source_app_user_model_id = "Fixture.App"
        obj.get_playback_info.return_value.playback_status = 4
    if change == "source":
        b.source_app_user_model_id = "Different.App"
    elif change == "status":
        b.get_playback_info.return_value.playback_status = 5
    elif change == "none":
        b = None
    elif change == "new_session":
        a = None
    elif change == "unknown":
        a.get_playback_info.return_value.playback_status = 99
    elif change == "bad_source":
        a.source_app_user_model_id = ""
    elif change == "float":
        a.get_playback_info.return_value.playback_status = 4.0
    elif change == "bool":
        a.get_playback_info.return_value.playback_status = True
    manager.get_current_session.side_effect = [a, b]

    async def factory():
        return manager

    with pytest.raises(ConnectorError):
        asyncio.run(w.inspect(factory))


def test_reader_launch_only_fixed_local_worker_and_no_provider_credentials(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-not-real")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-not-real")
    run = Mock(return_value=process(b'{"state":"playing","source":"Fixture.App"}'))
    result = m.MediaReader(run=run, platform=lambda: "win32").read(approved=True)
    assert result == m.MediaStatus("playing", "Fixture.App")
    args, kwargs = run.call_args
    assert args[0] == [sys.executable, "-E", "-m", "neon.communication.media_worker"]
    assert kwargs["timeout"] == m.MEDIA_SECONDS and kwargs["stdin"] == subprocess.DEVNULL
    assert not kwargs.get("shell") and kwargs["capture_output"]
    assert "GEMINI_API_KEY" not in kwargs["env"] and "GROQ_API_KEY" not in kwargs["env"]


@pytest.mark.parametrize("platform,approved", [("win32", False), ("linux", True)])
def test_reader_denial_or_non_windows_never_launches(platform, approved):
    run = Mock()
    with pytest.raises(ConnectorError):
        m.MediaReader(run=run, platform=lambda: platform).read(approved=approved)
    run.assert_not_called()


@pytest.mark.parametrize("payload,code", [(b"{}", 3), (b"{}", 4), (b"{}", 0), (b"[]", 0),
    (b"x" * (m.MAX_MEDIA_BYTES + 1), 0), (b'{"state":"playing","source":"a","source":"b"}', 0),
    (br'{"state":"playing","source":"\u001b"}', 0), (b'{"state":"unknown","source":"a"}', 0),
    (b'{"state":"no_session","source":"a"}', 0), (b'{"state":"playing","source":""}', 0),
    (b'{"state":"playing","source":"a","title":"private"}', 0),
    (b'{"state":"playing","source":1}', 0)])
def test_reader_rejects_malformed_unavailable_or_private_data(payload, code):
    run = Mock(return_value=process(payload, code))
    with pytest.raises(ConnectorError) as error:
        m.MediaReader(run=run, platform=lambda: "win32").read(approved=True)
    assert "private" not in str(error.value)
    run.assert_called_once()


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("fixture", 10, output=b"private"), OSError("private")])
def test_worker_timeout_or_start_failure_no_retry(error):
    run = Mock(side_effect=error)
    with pytest.raises(ConnectorError) as exc:
        m.MediaReader(run=run, platform=lambda: "win32").read(approved=True)
    assert "private" not in str(exc.value)
    run.assert_called_once()


def test_reader_no_session_and_cancellation(monkeypatch):
    run = Mock(return_value=process(b'{"state":"no_session","source":""}'))
    reader = m.MediaReader(run=run, platform=lambda: "win32")
    assert reader.read(approved=True) == m.MediaStatus("no_session")
    monkeypatch.setattr(m, "check_tool_cancellation", Mock(side_effect=[None, ToolExecutionCancelled()]))
    with pytest.raises(ToolExecutionCancelled):
        reader.read(approved=True)
    assert run.call_count == 2


def test_cli_media_decline_no_worker():
    media, console = Mock(), Mock()
    console.input.return_value = "n"
    CommunicationCommands(console, media=media).handle("media status")
    media.read.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="WinRT dependency import smoke only on Windows")
def test_windows_winrt_binding_has_documented_status_api():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
        GlobalSystemMediaTransportControlsSession as Session,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
    )
    assert callable(Manager.request_async) and callable(Manager.get_current_session)
    assert callable(Session.get_playback_info)
    assert int(Status.PLAYING) == 4 and int(Status.PAUSED) == 5
