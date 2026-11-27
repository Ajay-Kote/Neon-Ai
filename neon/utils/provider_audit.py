"""Write provider request metadata without recording message or error bodies."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from neon.llm.base import ErrorCategory, TokenUsage


class ProviderAudit:
    def __init__(self, path: Path) -> None:
        self._path = path

    def __call__(
        self, *, event: str, provider: str, model: str | None, outcome: str,
        duration_ms: int = 0, error: ErrorCategory | None = None, retries: int = 0,
        usage: TokenUsage | None = None, from_provider: str | None = None, from_model: str | None = None,
        turn_id: str | None = None, request_id: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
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
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
        except OSError:
            logging.getLogger(__name__).warning("Could not write provider audit log.")
