"""Bounded parent/worker interface with a sanitized environment."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from neon.tools.execution import check_tool_cancellation
from .contracts import ERRORS, MAX_IPC, Observation, ResearchError, canonical_url


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ResearchError("worker")
        result[key] = value
    return result


def read_page(url, *, run=None, clock=None):
    url = canonical_url(url)
    check_tool_cancellation()
    keep = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    try:
        process = (run or subprocess.run)(
            [sys.executable, "-E", "-m", "neon.research.worker"],
            input=json.dumps({"url": url}).encode("ascii"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
            cwd=Path(__file__).resolve().parents[2], env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ResearchError("network") from None
    check_tool_cancellation()
    if process.returncode != 0 or not isinstance(process.stdout, bytes) or len(process.stdout) > MAX_IPC:
        raise ResearchError("worker")
    try:
        result = json.loads(process.stdout, object_pairs_hook=_unique)
    except (ValueError, UnicodeError, RecursionError):
        raise ResearchError("worker") from None
    if not isinstance(result, dict):
        raise ResearchError("worker")
    if set(result) == {"ok", "code"} and result["ok"] is False:
        code = result["code"]
        raise ResearchError(code if isinstance(code, str) and code in ERRORS else "worker")
    if set(result) != {"ok", "observation"} or result["ok"] is not True:
        raise ResearchError("worker")
    return Observation.from_wire(result["observation"], url, (clock or (lambda: datetime.now(timezone.utc)))())
