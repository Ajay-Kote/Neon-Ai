"""Write provider request metadata without recording message or error bodies."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from neon.llm.base import ErrorCategory, TokenUsage


class ProviderAudit:
    def __init__(self, path: Path) -> None:
        self._path = path
        self.session_id = uuid4().hex

    def __call__(
        self, *, event: str, provider: str, model: str | None, outcome: str,
        duration_ms: int = 0, error: ErrorCategory | None = None, retries: int = 0,
        usage: TokenUsage | None = None, from_provider: str | None = None, from_model: str | None = None,
        turn_id: str | None = None, request_id: str | None = None,
        retry_after: float | None = None,
        reason: str | None = None, recovery_seconds: float | None = None,
        usage_source: str | None = None, rpm: int | None = None, tpm: int | None = None, rpd: int | None = None,
    ) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "session_id": self.session_id,
            "event": event,
            "provider": provider,
            "model": model,
            "outcome": outcome,
            "duration_ms": duration_ms,
            "error_category": error,
            "retry_attempts": retries,
            "token_usage": usage.model_dump() if usage else None,
            "from_provider": from_provider,
            "from_model": from_model,
            "turn_id": turn_id,
            "request_id": request_id,
            "retry_after_seconds": retry_after,
        }
        if reason is not None:
            record["reason"] = reason
        if usage_source is not None:
            record.update(usage_source=usage_source, recovery_seconds=recovery_seconds,
                          rpm=rpm, tpm=tpm, rpd=rpd)
        self._write(self._path, record)

    def diagnostic(self, record: dict) -> None:
        path = self._path.with_name(f"{self._path.stem}-diagnostics.jsonl")
        self._write(path, {"timestamp": datetime.now(timezone.utc).isoformat(), "session_id": self.session_id, **record})

    @staticmethod
    def _write(path: Path, record: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
        except OSError:
            logging.getLogger(__name__).warning("Could not write provider audit log.")
