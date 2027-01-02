"""Bounded Gmail metadata API adapter; only fixed HTTPS endpoints and methods."""

from collections.abc import Callable
import re

from neon.communication.contracts import (
    ConnectorError, INBOX_LIMIT, MailHeader, canonical_email, safe_header,
)
from neon.communication.google_http import GoogleReadTransport, REVOKE_URL, MAX_RESPONSE_BYTES, REQUEST_SECONDS

GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_MESSAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HEADERS = ("From", "Subject", "Date")


class GmailMetadataAPI(GoogleReadTransport):
    """Only profile, bounded inbox listing and the three specific headers.

    Never follow redirects, accept a destination from message data, request
    bodies/attachments, mark read, search arbitrary mail or send messages.
    """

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
