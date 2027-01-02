"""One verified account grant, bounded per-read consent and no persistent data."""

from dataclasses import dataclass, field
from time import monotonic

from neon.communication.contracts import (
    AccessToken, AccountIdentity, ConnectorError, InboxPreview, canonical_email,
)
from neon.communication.gmail import GmailMetadataAPI
from neon.communication.oauth import authorize
from neon.tools.execution import check_tool_cancellation

READ_BUDGET_SECONDS = 40.0


@dataclass(frozen=True)
class _BoundGrant:
    account: AccountIdentity
    token: str = field(repr=False)


class CommunicationSession:
    """No model integration, refresh credentials, account cache or hidden reads."""

    def __init__(self, *, api=None, authenticate=authorize, clock=monotonic):
        self._clock = clock
        self._api = api if api is not None else GmailMetadataAPI(clock=clock)
        self._authenticate = authenticate
        self._grant: _BoundGrant | None = None

    def clear(self):
        """Discard local access only. Does not claim remote OAuth revocation."""
        self._grant = None

    def status(self) -> AccountIdentity | None:
        if self._grant is not None and self._clock() >= self._grant.account.expires_at:
            self.clear()
        return self._grant.account if self._grant else None

    def connect(self, expected_email: str, client_path: str, *, approved=False) -> AccountIdentity:
        if approved is not True:
            raise ConnectorError("not_approved")
        expected = canonical_email(expected_email)
        if self.status() is not None:
            raise ConnectorError("already_connected")
        check_tool_cancellation()
        token = self._authenticate(client_path)
        if not isinstance(token, AccessToken):
            raise ConnectorError("auth")
        token.validate()
        expires_at = self._clock() + token.expires_in
        check_tool_cancellation()
        verified = self._api.profile(token.value, min(expires_at, self._clock() + READ_BUDGET_SECONDS))
        check_tool_cancellation()
        if self._clock() >= expires_at:
            raise ConnectorError("expired")
        if verified != expected:
            raise ConnectorError("mismatch")
        account = AccountIdentity(verified, expires_at)
        self._grant = _BoundGrant(account, token.value)
        return account

    def _active(self, account, approved):
        if approved is not True:
            raise ConnectorError("not_approved")
        current = self.status()
        if current is None:
            raise ConnectorError("not_connected")
        # The approval is bound to the exact in-memory grant displayed in the
        # prompt, not merely an address or a model-supplied account selector.
        if current is not account:
            raise ConnectorError("mismatch")
        check_tool_cancellation()
        return self._grant

    def read_inbox(self, account: AccountIdentity, *, approved=False) -> InboxPreview:
        grant = self._active(account, approved)
        deadline = min(account.expires_at, self._clock() + READ_BUDGET_SECONDS)

        def still_authorized():
            if self.status() is not account or self._grant is not grant:
                raise ConnectorError("expired")
            if self._clock() >= deadline:
                raise ConnectorError("network")
            check_tool_cancellation()

        def verify_identity():
            still_authorized()
            if self._api.profile(grant.token, deadline) != account.email:
                raise ConnectorError("mismatch")
            still_authorized()

        try:
            # Verify the account with the provider before reading any headers
            # and again before returning the complete preview.
            verify_identity()
            headers, more = self._api.inbox(grant.token, deadline, still_authorized=still_authorized)
            verify_identity()
            return InboxPreview(account, headers, more)
        except ConnectorError as exc:
            if self._grant is grant and (exc.code in {"expired", "permission", "mismatch"}
                                         or self._clock() >= account.expires_at):
                self.clear()
            raise

    def revoke(self, account: AccountIdentity, *, approved=False):
        grant = self._active(account, approved)
        try:
            self._api.revoke(grant.token, min(account.expires_at, self._clock() + READ_BUDGET_SECONDS))
        finally:
            if self._grant is grant:
                self.clear()
