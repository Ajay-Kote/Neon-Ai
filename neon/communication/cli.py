"""Typed-only local communication preview; never routes messages into the LLM."""

from math import ceil
from time import monotonic

from neon.communication.contracts import ConnectorError, canonical_email
from neon.communication.session import CommunicationSession
from neon.tools.execution import ToolExecutionCancelled

COMM_HELP = """\
/comm connect gmail   Authorize one Gmail metadata-only session in your browser
/comm status          Show the verified local account and remaining session time
/comm inbox           Read up to five inbox header sets after explicit approval
/comm disconnect      Discard local access (does not revoke Google authorization)
/comm revoke          Request Google OAuth revocation, then discard local access
/comm help            Show communication preview commands
Only From, Subject and Date are displayed. Header content is untrusted.
No body, attachment, send, deletion, refresh token, or model-callable tool.
Content may remain visible in terminal scrollback. NEON does not save/upload it."""


class CommunicationCommands:
    def __init__(self, console, *, session=None, clock=monotonic):
        self.console = console
        self.session = session if session is not None else CommunicationSession(clock=clock)
        self._clock = clock

    def clear(self):
        self.session.clear()

    def _print(self, text):
        self.console.print(text, markup=False, highlight=False)

    def _account(self):
        account = self.session.status()
        if account is None:
            raise ConnectorError("not_connected")
        return account

    def handle(self, command):
        parts = command.casefold().split()
        try:
            if parts in ([], ["help"]):
                self._print(COMM_HELP)
            elif parts == ["connect", "gmail"]:
                if self.session.status() is not None:
                    raise ConnectorError("already_connected")
                email = canonical_email(self.console.input("Exact intended Gmail address: ").strip())
                path = self.console.input("Local Google Desktop OAuth client JSON path: ").strip().strip('"')
                answer = self.console.input(
                    f"Open Google authorization for {email}? Request Gmail metadata only, "
                    "verify this account, keep access in memory until expiry. [y/N] "
                )
                if answer.strip().casefold() != "y":
                    self._print("Connection declined.")
                    return
                self._print("Complete Google authorization in the browser. Do not paste tokens or passwords into NEON.")
                account = self.session.connect(email, path, approved=True)
                self._print(f"Verified Gmail session: {account.email}. No inbox headers read.")
            elif parts == ["status"]:
                account = self.session.status()
                if account is None:
                    self._print("No active Gmail session.")
                else:
                    remaining = max(0, ceil(account.expires_at - self._clock()))
                    self._print(f"Gmail metadata session: {account.email} · expires in {remaining}s.")
                    self._print("Status is local; Google access is checked on the next approved read.")
            elif parts == ["inbox"]:
                account = self._account()
                if self.console.input(
                    f"Read up to five inbox header sets for {account.email} from Google? "
                    "Sender, subject and date will be shown locally; no bodies or attachments. [y/N] "
                ).strip().casefold() != "y":
                    self._print("Inbox read declined.")
                    return
                result = self.session.read_inbox(account, approved=True)
                self._print(f"Verified inbox preview for {account.email}: {len(result.headers)} header sets.")
                for index, header in enumerate(result.headers, 1):
                    self._print(f"{index}. Untrusted mail headers")
                    self._print(f"   From: {header.sender or '(not provided)'}")
                    self._print(f"   Subject: {header.subject or '(not provided)'}")
                    self._print(f"   Date: {header.date or '(not provided)'}")
                if result.more_available:
                    self._print("More messages exist; no further page was read.")
                self._print("No body, attachment or message content was sent to a model. Terminal scrollback may retain the headers.")
            elif parts == ["disconnect"]:
                self.clear()
                self._print("Local Gmail access discarded. Google authorization may remain; manage it in Google Account settings.")
            elif parts == ["revoke"]:
                account = self._account()
                if self.console.input(
                    f"Revoke Google OAuth access for {account.email}? This can revoke other grants/tokens for "
                    "the same OAuth client. Local access will be discarded. [y/N] "
                ).strip().casefold() != "y":
                    self._print("Revocation declined.")
                    return
                try:
                    self.session.revoke(account, approved=True)
                except (KeyboardInterrupt, ToolExecutionCancelled):
                    self.clear()
                    self._print("Revocation interrupted. Local access discarded; verify Google Account permissions.")
                    return
                self._print("Google acknowledged revocation; local access discarded.")
            else:
                self._print(COMM_HELP)
        except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
            self._print("Communication operation cancelled. No partial content displayed.")
        except ConnectorError as exc:
            self._print(str(exc))
