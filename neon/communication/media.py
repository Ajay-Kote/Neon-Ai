"""Typed, local-only Windows current media status snapshot."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys

from neon.communication.contracts import ConnectorError, safe_header, unique_object
from neon.tools.execution import check_tool_cancellation

MEDIA_SECONDS = 10.0
MAX_MEDIA_BYTES = 4096
PLAYBACK_STATES = {0: "closed", 1: "opened", 2: "changing", 3: "stopped", 4: "playing", 5: "paused"}


@dataclass(frozen=True)
class MediaStatus:
    state: str
    source: str = field(default="", repr=False)


def parse_status(value):
    if not isinstance(value, dict) or set(value) != {"state", "source"}:
        raise ConnectorError("media_response")
    state, source = value["state"], value["source"]
    if state == "no_session" and source == "":
        return MediaStatus(state)
    if (not isinstance(state, str) or state not in PLAYBACK_STATES.values()
            or not isinstance(source, str) or not source or source != safe_header(source)):
        raise ConnectorError("media_response")
    return MediaStatus(state, source)


def _worker_environment():
    # No Gemini/Groq/API credentials or arbitrary Python environment passed
    # to a disposable reader that needs only the local Windows runtime.
    allowed = {"systemroot", "windir", "path", "temp", "tmp", "systemdrive",
               "userprofile", "localappdata", "appdata", "programdata"}
    return {key: value for key, value in os.environ.items() if key.casefold() in allowed}


class MediaReader:
    def __init__(self, *, run=subprocess.run, platform=lambda: sys.platform):
        self._run, self._platform = run, platform

    def read(self, *, approved=False):
        if approved is not True:
            raise ConnectorError("not_approved")
        check_tool_cancellation()
        if self._platform() != "win32":
            raise ConnectorError("media_unavailable")
        try:
            process = self._run(
                [sys.executable, "-E", "-m", "neon.communication.media_worker"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=MEDIA_SECONDS,
                check=False, cwd=Path(__file__).resolve().parents[2],
                env=_worker_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise ConnectorError("media_timeout") from None
        except (OSError, ValueError):
            raise ConnectorError("media_unavailable") from None
        check_tool_cancellation()
        if process.returncode == 3:
            raise ConnectorError("media_unavailable")
        if process.returncode != 0 or not isinstance(process.stdout, bytes) or len(process.stdout) > MAX_MEDIA_BYTES:
            raise ConnectorError("media_response")
        try:
            return parse_status(json.loads(process.stdout, object_pairs_hook=unique_object))
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("media_response") from None
