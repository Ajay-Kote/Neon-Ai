"""Extract only structured retry guidance from provider responses."""

from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import isfinite


def seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        delay = float(value)
    except (ValueError, OverflowError):
        return None
    return delay if isfinite(delay) and delay >= 0 else None


def retry_delay(headers: Mapping[str, str], metadata: dict | None = None) -> float | None:
    header = headers.get("retry-after", "")
    delay = seconds(header)
    if delay is None and header:
        try:
            date = parsedate_to_datetime(header)
            delay = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, OverflowError, TypeError):
            pass
    values = [delay]
    if metadata:
        values.append(seconds(metadata.get("retry_after_seconds")))
    reset = seconds(headers.get("x-ratelimit-reset"))
    if reset is not None:
        if reset > 10_000_000_000:
            reset /= 1000
        values.append(max(0.0, reset - datetime.now(timezone.utc).timestamp()))
    return max((value for value in values if value is not None), default=None)
