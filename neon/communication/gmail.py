"""Bounded Gmail metadata API adapter; only fixed HTTPS endpoints and methods."""

from collections.abc import Callable
import json
import re
from time import monotonic

import httpx

from neon.communication.contracts import (
    ConnectorError, INBOX_LIMIT, MailHeader, canonical_email, safe_header, unique_object,
)
from neon.communication.oauth import quiet_library_logs
from neon.tools.execution import check_tool_cancellation

GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
MAX_RESPONSE_BYTES = 65_536
REQUEST_SECONDS = 8.0
_MESSAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HEADERS = ("From", "Subject", "Date")


class GmailMetadataAPI:
    """Only profile, bounded inbox listing and the three specific headers.

    Never follow redirects, accept a destination from message data, request
    bodies/attachments, mark read, search arbitrary mail or send messages.
    """

    def __init__(self, *, transport=None, clock=monotonic):
        self._transport = transport
        self._clock = clock

    def _remaining(self, deadline):
        check_tool_cancellation()
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise ConnectorError("network")
        return min(REQUEST_SECONDS, remaining)

    def _get(self, url, token, params, deadline):
        try:
            with quiet_library_logs("httpx", "httpcore"), httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False,
                timeout=self._remaining(deadline),
            ) as client:
                with client.stream("GET", url, params=params,
                                   headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                            "Accept-Encoding": "identity"}) as response:
                    status = response.status_code
                    if status != 200:
                        code = {401: "expired", 403: "permission", 429: "rate_limit"}.get(status)
                        raise ConnectorError(code or ("network" if status >= 500 else "invalid_response"))
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise ConnectorError("invalid_response")
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=8192):
                        self._remaining(deadline)
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise ConnectorError("invalid_response")
                    self._remaining(deadline)
                    result = json.loads(data, object_pairs_hook=unique_object)
                    if not isinstance(result, dict):
                        raise ConnectorError("invalid_response")
                    return result
        except ConnectorError:
            raise
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("invalid_response") from None
        except (httpx.HTTPError, OSError):
            raise ConnectorError("network") from None

    def profile(self, token: str, deadline: float) -> str:
        result = self._get(GMAIL_BASE + "/profile", token, {"fields": "emailAddress"}, deadline)
        if set(result) != {"emailAddress"}:
            raise ConnectorError("invalid_response")
        try:
            return canonical_email(result["emailAddress"])
        except ConnectorError:
            raise ConnectorError("invalid_response") from None

    def inbox(self, token: str, deadline: float, *, still_authorized: Callable[[], None]) -> tuple[tuple[MailHeader, ...], bool]:
        still_authorized()
        result = self._get(GMAIL_BASE + "/messages", token,
                           {"labelIds": "INBOX", "maxResults": str(INBOX_LIMIT),
                            "fields": "messages(id),nextPageToken"}, deadline)
        if set(result) - {"messages", "nextPageToken"}:
            raise ConnectorError("invalid_response")
        messages = result.get("messages", [])
        page = result.get("nextPageToken")
        if (not isinstance(messages, list) or len(messages) > INBOX_LIMIT
                or page is not None and (not isinstance(page, str) or not 1 <= len(page) <= 2048 or not messages)):
            raise ConnectorError("invalid_response")
        ids = []
        for row in messages:
            if (not isinstance(row, dict) or set(row) != {"id"}
                    or not isinstance(row["id"], str) or not _MESSAGE_ID.fullmatch(row["id"])
                    or row["id"] in ids):
                raise ConnectorError("invalid_response")
            ids.append(row["id"])
        headers = []
        for message_id in ids:
            still_authorized()
            payload = self._get(
                GMAIL_BASE + "/messages/" + message_id, token,
                [("format", "metadata"), ("fields", "id,labelIds,payload(headers)"),
                 *[("metadataHeaders", name) for name in _HEADERS]], deadline,
            )
            headers.append(self._parse_message(payload, message_id))
        still_authorized()
        return tuple(headers), page is not None

    @staticmethod
    def _parse_message(result, message_id):
        # A message moved out of the inbox, malformed header, or unexpected
        # body/attachment response invalidates the entire local preview.
        if set(result) != {"id", "labelIds", "payload"} or result["id"] != message_id:
            raise ConnectorError("invalid_response")
        labels = result["labelIds"]
        payload = result["payload"]
        if (not isinstance(labels, list) or "INBOX" not in labels
                or not isinstance(payload, dict) or set(payload) != {"headers"}
                or not isinstance(payload["headers"], list) or len(payload["headers"]) > 12):
            raise ConnectorError("invalid_response")
        values = {}
        for entry in payload["headers"]:
            if (not isinstance(entry, dict) or set(entry) != {"name", "value"}
                    or not isinstance(entry["name"], str)):
                raise ConnectorError("invalid_response")
            name = entry["name"].lower()
            if name not in {"from", "subject", "date"} or name in values:
                raise ConnectorError("invalid_response")
            values[name] = safe_header(entry["value"])
        return MailHeader(values.get("from", ""), values.get("subject", ""), values.get("date", ""))

    def revoke(self, token: str, deadline: float):
        # OAuth grant revocation is explicitly separate from mailbox reads.
        # No retry if Google may have accepted it. No token in URL.
        try:
            with quiet_library_logs("httpx", "httpcore"), httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False,
                timeout=self._remaining(deadline),
            ) as client:
                with client.stream("POST", REVOKE_URL, data={"token": token},
                                   headers={"Accept-Encoding": "identity"}) as response:
                    if response.status_code != 200:
                        raise ConnectorError("revoke_uncertain")
                    self._remaining(deadline)
        except (httpx.HTTPError, OSError, ConnectorError):
            raise ConnectorError("revoke_uncertain") from None
