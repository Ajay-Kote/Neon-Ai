"""Disposable reader subprocess. No user credentials or model access."""
from dataclasses import asdict
import json
import sys

from .contracts import MAX_IPC, ResearchError
from .network import fetch


def main():
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ResearchError("limit")
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) != {"url"}:
            raise ResearchError("worker")
        output = {"ok": True, "observation": asdict(fetch(request["url"]))}
    except ResearchError as exc:
        output = {"ok": False, "code": exc.code}
    except Exception:
        output = {"ok": False, "code": "worker"}
    result = json.dumps(output, ensure_ascii=True).encode("ascii")
    if len(result) > MAX_IPC:
        result = b'{"ok":false,"code":"limit"}'
    sys.stdout.buffer.write(result)


if __name__ == "__main__":
    main()
