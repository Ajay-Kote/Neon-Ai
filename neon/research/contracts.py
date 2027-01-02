"""Conservative URL and evidence contracts for the isolated reader."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import unicodedata
from urllib.parse import urlsplit

MAX_BODY = 262_144
MAX_EXCERPTS = 12
MAX_EXCERPT = 500
MAX_TITLE = 200
MAX_IPC = 65_536
ERRORS = {
    "url": "Use an explicit public HTTPS hostname and plain path; no query, fragment, port or credentials.",
    "dns": "The hostname did not resolve exclusively to supported public IPv4 addresses.",
    "network": "The anonymous HTTPS read failed or timed out.",
    "redirect": "Redirect blocked. Review the destination separately before approving a new URL.",
    "response": "Unsupported, unsuccessful or malformed HTTP response.",
    "limit": "The response exceeded a safety limit.",
    "worker": "The isolated reader returned invalid evidence.",
    "stale": "The source observation is stale or has an invalid timestamp.",
    "approval": "No matching fresh one-time read approval.",
    "cancelled": "Research read cancelled.",
}


class ResearchError(Exception):
    def __init__(self, code: str):
        self.code = code if code in ERRORS else "worker"
        super().__init__(ERRORS[self.code])


def canonical_url(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        raise ResearchError("url")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_.~/+@,:;=!-]*)?", value):
        raise ResearchError("url")
    parts = urlsplit(value)
    host = parts.hostname or ""
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or
            any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x)
                or x.startswith("xn--") for x in labels) or
            not re.fullmatch(r"[a-z]{2,63}", labels[-1]) or
            labels[-1] in {"localhost", "local", "internal", "test", "invalid", "example",
                           "onion", "lan", "corp", "home", "arpa"}):
        raise ResearchError("url")
    path = parts.path or "/"
    if "//" in path or any(x in {".", ".."} for x in path.split("/")):
        raise ResearchError("url")
    return f"https://{host}{path}"


def clean_text(value: str) -> str:
    return " ".join("".join(
        c if c.isspace() or not unicodedata.category(c).startswith("C") else " "
        for c in value
    ).split())


def utc_stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_stamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ResearchError("worker")
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None or utc_stamp(result) != value:
            raise ValueError()
        return result
    except (ValueError, OverflowError):
        raise ResearchError("worker") from None


@dataclass(frozen=True, repr=False)
class Observation:
    url: str
    fetched_at: str
    last_modified: str | None
    title: str
    excerpts: tuple[str, ...]
    body_sha256: str
    truncated: bool

    @classmethod
    def from_wire(cls, data: object, url: str, now: datetime) -> "Observation":
        if not isinstance(data, dict) or set(data) != {
            "url", "fetched_at", "last_modified", "title", "excerpts", "body_sha256", "truncated"
        } or data["url"] != url:
            raise ResearchError("worker")
        age = (now - parse_stamp(data["fetched_at"])).total_seconds()
        if not -5 <= age <= 30:
            raise ResearchError("stale")
        if data["last_modified"] is not None:
            parse_stamp(data["last_modified"])
        def valid_text(v, limit):
            return isinstance(v, str) and len(v) <= limit and clean_text(v) == v
        if (not valid_text(data["title"], MAX_TITLE) or
                not isinstance(data["excerpts"], list) or len(data["excerpts"]) > MAX_EXCERPTS or
                any(not valid_text(x, MAX_EXCERPT) or not x for x in data["excerpts"]) or
                not isinstance(data["body_sha256"], str) or
                not re.fullmatch(r"[0-9a-f]{64}", data["body_sha256"]) or
                type(data["truncated"]) is not bool):
            raise ResearchError("worker")
        return cls(**{**data, "excerpts": tuple(data["excerpts"])})
