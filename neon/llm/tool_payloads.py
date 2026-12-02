"""Lossless wire projections for known tool results."""

import json

from pydantic import JsonValue


def compact_desktop_capabilities(value: JsonValue) -> JsonValue:
    """Group verbatim repeated reasons while retaining every capability and status."""
    if not isinstance(value, dict) or "shared_capability_reasons" in value:
        return value
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, dict):
        return value
    groups: dict[str, list[str]] = {}
    for name, detail in capabilities.items():
        if isinstance(detail, dict) and isinstance(reason := detail.get("reason"), str) and reason:
            groups.setdefault(reason, []).append(name)
    shared = [{"reason": reason, "capabilities": names} for reason, names in groups.items() if len(names) > 1]
    if not shared:
        return value
    grouped = {name for group in shared for name in group["capabilities"]}
    projected = {
        **value,
        "capabilities": {
            name: {key: field for key, field in detail.items() if key != "reason"} if name in grouped else detail
            for name, detail in capabilities.items()
        },
        "shared_capability_reasons": shared,
    }
    options = {"ensure_ascii": False, "separators": (",", ":")}
    return projected if len(json.dumps(projected, **options).encode("utf-8")) < len(
        json.dumps(value, **options).encode("utf-8")
    ) else value
