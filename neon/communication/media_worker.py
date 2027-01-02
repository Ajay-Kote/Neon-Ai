"""Standalone optional WinRT reader; no playback commands or media content."""
import asyncio
import json
import sys

from neon.communication.contracts import ConnectorError, safe_header
from neon.communication.media import MAX_MEDIA_BYTES, PLAYBACK_STATES, parse_status


async def inspect(manager_factory=None):
    if manager_factory is None:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
        manager_factory = GlobalSystemMediaTransportControlsSessionManager.request_async
    manager = await manager_factory()

    def current():
        session = manager.get_current_session()
        if session is None:
            return "", None
        # Only the OS source identifier and playback enumeration; do not
        # request title, artist, timeline, artwork, audio or account data.
        source = session.source_app_user_model_id
        info = session.get_playback_info()
        status = info.playback_status
        if not isinstance(source, str) or not source or len(source) > 2048 or not isinstance(status, int) or isinstance(status, bool):
            raise ConnectorError("media_response")
        code = int(status)
        if code not in PLAYBACK_STATES or status != code:
            raise ConnectorError("media_response")
        return source, code

    # Compare two OS snapshots, not an assertion of persistent identity.
    # There can be multiple sessions from the same application.
    first = current()
    if current() != first:
        raise ConnectorError("media_response")
    source, state = first
    return parse_status({"source": safe_header(source), "state": "no_session" if state is None else PLAYBACK_STATES[state]})


def main():
    if sys.platform != "win32":
        return 3
    try:
        result = asyncio.run(inspect())
        payload = json.dumps({"state": result.state, "source": result.source}, ensure_ascii=True).encode("ascii")
        if len(payload) > MAX_MEDIA_BYTES:
            return 4
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
        return 0
    except (ImportError, OSError):
        return 3
    except Exception:
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
