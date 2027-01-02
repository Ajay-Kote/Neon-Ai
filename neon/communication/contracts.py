"""Small read-only connector contract; private values are never in repr()."""

from dataclasses import dataclass, field
from math import isfinite
import re
import unicodedata

GMAIL_METADATA_SCOPE = "https://www.googleapis.com/auth/gmail.metadata"
GMAIL_SCOPES = frozenset({GMAIL_METADATA_SCOPE})
CALENDAR_SCOPES = frozenset({
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events.owned.readonly",
})
INBOX_LIMIT = 5
MAX_ACCESS_SECONDS = 3600
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,8192}")

ERROR_MESSAGES = {
    "not_approved": "Explicit typed approval is required.",
    "invalid_account": "Enter the exact email address of the intended account.",
    "invalid_config": "Use a local Google Desktop app OAuth client JSON file.",
    "unavailable": "The optional communication adapter is unavailable. Check its installation.",
    "auth": "Google authorization was denied, expired, cancelled, or could not be verified.",
    "scope": "The authorization did not grant exactly Gmail metadata-only access.",
    "calendar_scope": "The authorization did not grant exactly the two read-only Calendar scopes.",
    "calendar_missing": "No active Calendar session. Connect explicitly first.",
    "calendar_plan": "The Calendar preview expired, changed, or was already used. Start a new read.",
    "calendar_identity": "Calendar account, ownership or timezone did not match. Local access was discarded.",
    "calendar_response": "The Calendar response could not be verified. No partial events retained.",
    "media_unavailable": "Windows media status is unavailable. Check Windows and optional WinRT dependencies.",
    "media_timeout": "The local media reader timed out. No result retained.",
    "media_response": "The local media session changed or could not be verified.",
    "expired": "The session expired or Google rejected its access token. Reconnect before reading.",
    "permission": "Google denied the requested access. Check Google API eligibility and permissions.",
    "mismatch": "The authenticated account did not match the approved address. Local access was discarded.",
    "already_connected": "Disconnect the existing account before connecting another.",
    "not_connected": "No active Gmail session. Connect explicitly first.",
    "network": "The Google request did not complete within the local network budget.",
    "rate_limit": "Google rate-limited the request. No automatic retry.",
    "invalid_response": "The Google response could not be verified. No partial results retained.",
    "revoke_uncertain": "Google revocation was not verified. Local access was discarded; check Google Account permissions.",
}


class ConnectorError(Exception):
    """Fixed, display-safe error. Never include provider response or exception text."""

    def __init__(self, code: str):
        self.code = code if code in ERROR_MESSAGES else "invalid_response"
        super().__init__(ERROR_MESSAGES[self.code])


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def canonical_email(value: str) -> str:
    if (not isinstance(value, str) or len(value) > 254
            or not _EMAIL.fullmatch(value) or ".." in value):
        raise ConnectorError("invalid_account")
    # Account identity comparison is exact apart from ASCII case. Never
    # remove dots, plus suffixes or normalize into a different account.
    return value.lower()


def safe_header(value: str) -> str:
    if not isinstance(value, str):
        raise ConnectorError("invalid_response")
    # Strip escapes, formatting invisibles and line breaks; do not interpret
    # mail headers as instructions. Display only, no model exposure.
    cleaned = "".join(" " if char.isspace() else char
                      for char in value[:2048]
                      if char.isspace() or not unicodedata.category(char).startswith("C"))
    return " ".join(cleaned.split())[:240]


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)
    scopes: frozenset[str]
    expires_in: float

    def validate(self, *, expected_scopes=GMAIL_SCOPES):
        if expected_scopes not in (GMAIL_SCOPES, CALENDAR_SCOPES) or self.scopes != expected_scopes:
            raise ConnectorError("calendar_scope" if expected_scopes == CALENDAR_SCOPES else "scope")
        if not isinstance(self.value, str) or not _TOKEN.fullmatch(self.value):
            raise ConnectorError("auth")
        if (type(self.expires_in) not in (int, float) or not isfinite(self.expires_in)
                or not 0 < self.expires_in <= MAX_ACCESS_SECONDS):
            raise ConnectorError("auth")


@dataclass(frozen=True)
class AccountIdentity:
    email: str = field(repr=False)
    expires_at: float = field(repr=False)
    provider: str = "gmail"


@dataclass(frozen=True)
class MailHeader:
    sender: str = field(repr=False)
    subject: str = field(repr=False)
    date: str = field(repr=False)


@dataclass(frozen=True)
class InboxPreview:
    account: AccountIdentity = field(repr=False)
    headers: tuple[MailHeader, ...] = field(repr=False)
    more_available: bool = False
