"""Phase 5B: an isolated, one-shot outbound communication practice contract.

No Google credential, file read, remote draft, network, or actual email send.
The fixture stores receipt metadata only. The ledger is session-local because
there is no external side effect; a live adapter will require a durable ledger.
"""

from dataclasses import dataclass, field, replace
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import SMTP, default
from hashlib import sha256
import json
import re
from threading import RLock
from time import monotonic
from typing import Literal
import unicodedata
from uuid import uuid4

from neon.tools.execution import check_tool_cancellation

PREVIEW_SECONDS = 90.0
MAX_SUBJECT_BYTES = 512
MAX_BODY_BYTES = 8192
MAX_BODY_LINES = 100
MAX_ATTEMPTS = 32
MAX_WIRE_BYTES = 20_000
_OPERATION = re.compile(r"[0-9a-f]{32}")
SAMPLE_NAME = "neon-practice-note.txt"
SAMPLE_BYTES = b"NEON synthetic attachment. No personal file or remote upload.\n"

_MESSAGES = {
    "recipient": "Choose one exact practice recipient address shown in the prompt.",
    "content": "Use nonempty bounded plain text without control characters.",
    "attachment": "Only the single generated sample attachment is supported.",
    "busy": "Discard the current draft or reconcile the uncertain practice operation first.",
    "missing": "No current practice draft. Create a new draft explicitly.",
    "changed": "The practice draft, account or recipient changed. No delivery attempted.",
    "expired": "The draft or confirmation expired. Create a fresh preview.",
    "confirmation": "The exact practice preview and typed confirmation are required.",
    "duplicate": "This practice operation or identical content was already attempted. No repeat.",
    "limit": "The session's bounded practice attempt ledger is full.",
    "no_receipt": "No uncertain practice receipt to reconcile.",
}


class DraftError(Exception):
    def __init__(self, code: str):
        self.code = code if code in _MESSAGES else "changed"
        super().__init__(_MESSAGES[self.code])


@dataclass(frozen=True)
class FixtureAccount:
    id: str
    address: str


@dataclass(frozen=True)
class FixtureRecipient:
    id: str
    address: str


PRACTICE_ACCOUNT = FixtureAccount("fixture-sender", "neon@practice.invalid")
PRACTICE_RECIPIENTS = (
    FixtureRecipient("fixture-recipient-1", "recipient-one@practice.invalid"),
    FixtureRecipient("fixture-recipient-2", "recipient-two@practice.invalid"),
)


def _digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _plain(value, *, limit, multiline=False):
    if (not isinstance(value, str) or len(value) > limit or not value.strip()
            or any(unicodedata.category(c).startswith("C") and not (multiline and c == "\n") for c in value)):
        raise DraftError("content")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise DraftError("content") from None
    if size > limit or multiline and value.count("\n") >= MAX_BODY_LINES:
        raise DraftError("content")
    return value


def _recipient(address):
    # Full literal only; no display names, fuzzy search, comma-separated
    # addressing, case normalization, automatic aliases, or real recipients.
    candidate = next((item for item in PRACTICE_RECIPIENTS if item.address == address), None)
    if candidate is None:
        raise DraftError("recipient")
    return candidate


@dataclass(frozen=True)
class SampleAttachment:
    name: str = SAMPLE_NAME
    content: bytes = field(default=SAMPLE_BYTES, repr=False)

    @property
    def size(self):
        return len(self.content)

    @property
    def digest(self):
        return _digest(self.content)


@dataclass(frozen=True)
class DeliveryBinding:
    operation_id: str
    account: FixtureAccount
    recipient: FixtureRecipient
    wire_digest: str = field(repr=False)
    content_digest: str = field(repr=False)


@dataclass(frozen=True)
class DraftPreview:
    binding: DeliveryBinding
    subject: str = field(repr=False)
    body: str = field(repr=False)
    attachment: SampleAttachment | None = field(repr=False)
    wire: bytes = field(repr=False)
    expires_at: float = field(repr=False)

    @property
    def confirmation(self):
        # Short human-readable challenge plus exact in-memory preview binding.
        return f"SIMULATE {self.binding.operation_id[:12]}"


@dataclass(frozen=True)
class DraftApproval:
    binding: DeliveryBinding = field(repr=False)
    expires_at: float = field(repr=False)


@dataclass(frozen=True)
class FixtureReceipt:
    binding: DeliveryBinding = field(repr=False)


Outcome = Literal["staged", "approved", "discarded", "expired", "not_attempted", "uncertain", "simulated_accepted"]


@dataclass(frozen=True)
class PracticeOutcome:
    operation_id: str
    state: Outcome


def _content_digest(account, recipient, subject, body, attachment):
    value = {
        "account": [account.id, account.address], "recipient": [recipient.id, recipient.address],
        "subject": subject, "body": body,
        "attachment": [attachment.name, attachment.digest, attachment.size] if attachment is not None else None,
    }
    return _digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _check_attachment(attachment):
    if attachment is not None and (type(attachment) is not SampleAttachment
                                   or type(attachment.content) is not bytes
                                   or attachment.name != SAMPLE_NAME or attachment.content != SAMPLE_BYTES):
        raise DraftError("attachment")


def _wire(operation_id, account, recipient, subject, body, attachment):
    msg = EmailMessage(policy=SMTP)
    msg["From"], msg["To"] = account.address, recipient.address
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{operation_id}@practice.invalid>"
    msg.set_content(body, subtype="plain", charset="utf-8", cte="base64")
    if attachment is not None:
        msg.add_attachment(attachment.content, maintype="text", subtype="plain", filename=attachment.name)
        msg.set_boundary(f"neon-practice-{operation_id}")
    return msg.as_bytes()


def _verify_wire(binding, wire):
    """Independently parse the staged envelope and exact logical contents."""
    try:
        if (not isinstance(binding.operation_id, str) or not _OPERATION.fullmatch(binding.operation_id)
                or type(wire) is not bytes or len(wire) > MAX_WIRE_BYTES
                or _digest(wire) != binding.wire_digest):
            raise DraftError("changed")
        parsed = BytesParser(policy=default).parsebytes(wire)
        allowed = {"from", "to", "subject", "message-id", "mime-version", "content-type", "content-transfer-encoding"}
        if (parsed.defects or set(name.lower() for name in parsed.keys()) - allowed
                or any(len(parsed.get_all(name, [])) != 1 for name in ("From", "To", "Message-ID", "Subject"))):
            raise DraftError("changed")
        for header, address in (("From", binding.account.address), ("To", binding.recipient.address)):
            addresses = parsed[header].addresses
            if len(addresses) != 1 or addresses[0].addr_spec != address or addresses[0].display_name:
                raise DraftError("changed")
        if str(parsed["Message-ID"]) != f"<{binding.operation_id}@practice.invalid>":
            raise DraftError("changed")
        attachment = None
        if parsed.is_multipart():
            parts = list(parsed.iter_parts())
            if parsed.get_content_type() != "multipart/mixed" or len(parts) != 2:
                raise DraftError("changed")
            text, file = parts
            if (file.defects or file.get_content_type() != "text/plain" or file.get_content_disposition() != "attachment"
                    or file.get_filename() != SAMPLE_NAME or file.get_payload(decode=True) != SAMPLE_BYTES):
                raise DraftError("changed")
            attachment = SampleAttachment()
        else:
            text = parsed
        if (text.defects or text.get_content_type() != "text/plain" or text.get_content_disposition() is not None
                or text.get_content_charset() != "utf-8" or text.is_multipart()):
            raise DraftError("changed")
        subject = str(parsed["Subject"])
        body = text.get_content().replace("\r\n", "\n")
        _plain(subject, limit=MAX_SUBJECT_BYTES)
        _plain(body, limit=MAX_BODY_BYTES, multiline=True)
        if _content_digest(binding.account, binding.recipient, subject, body, attachment) != binding.content_digest:
            raise DraftError("changed")
    except DraftError:
        raise
    except Exception:
        raise DraftError("changed") from None


class FixtureOutbox:
    """A disposable in-memory test transport; never imports a network adapter."""

    def __init__(self):
        self._receipts: dict[str, FixtureReceipt] = {}
        self._lock = RLock()

    def identity(self):
        return PRACTICE_ACCOUNT

    def resolve(self, address):
        return _recipient(address)

    def simulate(self, binding: DeliveryBinding, wire: bytes) -> FixtureReceipt:
        with self._lock:
            if (binding.account != self.identity() or binding.recipient != self.resolve(binding.recipient.address)
                    or _digest(wire) != binding.wire_digest):
                raise DraftError("changed")
            if (binding.operation_id in self._receipts
                    or any(r.binding.content_digest == binding.content_digest for r in self._receipts.values())):
                raise DraftError("duplicate")
            if len(self._receipts) >= MAX_ATTEMPTS:
                raise DraftError("limit")
            _verify_wire(binding, wire)
            # Store only metadata; no message body or attachment retained.
            receipt = FixtureReceipt(replace(binding))
            self._receipts[binding.operation_id] = receipt
            return receipt

    def lookup(self, operation_id: str) -> FixtureReceipt | None:
        with self._lock:
            return self._receipts.get(operation_id)

    def clear(self):
        with self._lock:
            self._receipts.clear()


class DraftPractice:
    """A state machine whose sole enabled destination is the local fixture."""

    def __init__(self, *, gateway=None, clock=monotonic):
        self._gateway = gateway if gateway is not None else FixtureOutbox()
        self._clock = clock
        self._lock = RLock()
        self._pending: DraftPreview | None = None
        self._expected: DeliveryBinding | None = None
        self._expires = 0.0
        self._approval: DraftApproval | None = None
        self._attempts: dict[str, DeliveryBinding] = {}
        self._attempted_content: set[str] = set()
        self._last: PracticeOutcome | None = None

    def _discard_content(self):
        self._pending = self._expected = self._approval = None
        self._expires = 0.0

    def _expire(self):
        if self._pending is not None and self._clock() >= self._expires:
            self._last = PracticeOutcome(self._pending.binding.operation_id, "expired")
            self._discard_content()

    def _identities(self, binding):
        if (self._gateway.identity() != PRACTICE_ACCOUNT or binding.account != PRACTICE_ACCOUNT
                or self._gateway.resolve(binding.recipient.address) != binding.recipient
                or _recipient(binding.recipient.address) != binding.recipient):
            raise DraftError("changed")

    def stage(self, recipient: str, subject: str, body: str, *, attachment=None) -> DraftPreview:
        # The user types all content themselves. No old inbox or LLM data
        # becomes a draft through this service.
        with self._lock:
            self._expire()
            if self._pending is not None or self._last and self._last.state == "uncertain":
                raise DraftError("busy")
            if len(self._attempts) >= MAX_ATTEMPTS:
                raise DraftError("limit")
            target = _recipient(recipient)
            subject = _plain(subject, limit=MAX_SUBJECT_BYTES)
            body = _plain(body, limit=MAX_BODY_BYTES, multiline=True)
            # MIME text/plain ends with a newline. Expose that actual logical
            # body in the preview instead of silently appending after approval.
            if not body.endswith("\n"):
                body += "\n"
            if len(body.encode()) > MAX_BODY_BYTES:
                raise DraftError("content")
            _check_attachment(attachment)
            operation_id = uuid4().hex
            if operation_id in self._attempts:
                raise DraftError("duplicate")
            content_digest = _content_digest(PRACTICE_ACCOUNT, target, subject, body, attachment)
            if content_digest in self._attempted_content:
                raise DraftError("duplicate")
            wire = _wire(operation_id, PRACTICE_ACCOUNT, target, subject, body, attachment)
            binding = DeliveryBinding(operation_id, PRACTICE_ACCOUNT, target, _digest(wire), content_digest)
            _verify_wire(binding, wire)
            check_tool_cancellation()
            self._identities(binding)
            self._expires = self._clock() + PREVIEW_SECONDS
            self._expected = replace(binding)
            self._pending = DraftPreview(binding, subject, body, attachment, wire, self._expires)
            self._approval = None
            self._last = PracticeOutcome(operation_id, "staged")
            return self._pending

    def preview(self):
        with self._lock:
            self._expire()
            if self._pending is not None:
                self._validate(self._pending)
            return self._pending

    def status(self):
        with self._lock:
            self._expire()
            return self._last

    def discard(self):
        with self._lock:
            self._expire()
            if self._pending is not None:
                self._last = PracticeOutcome(self._pending.binding.operation_id, "discarded")
                self._discard_content()
            return self._last

    def clear(self):
        with self._lock:
            self._discard_content()
            self._attempts.clear()
            self._attempted_content.clear()
            self._last = None
            self._gateway.clear()

    def _validate(self, preview):
        self._expire()
        if type(preview) is DraftPreview and preview.binding.operation_id in self._attempts:
            raise DraftError("duplicate")
        if self._pending is None:
            raise DraftError("expired" if self._last and self._last.state == "expired" else "missing")
        if preview is not self._pending or preview.binding != self._expected or preview.expires_at != self._expires:
            raise DraftError("changed")
        _check_attachment(preview.attachment)
        _plain(preview.subject, limit=MAX_SUBJECT_BYTES)
        _plain(preview.body, limit=MAX_BODY_BYTES, multiline=True)
        binding = preview.binding
        if (type(preview.wire) is not bytes or _digest(preview.wire) != binding.wire_digest or
                _content_digest(binding.account, binding.recipient, preview.subject, preview.body,
                                preview.attachment) != binding.content_digest):
            raise DraftError("changed")
        if binding.operation_id in self._attempts or binding.content_digest in self._attempted_content:
            raise DraftError("duplicate")
        return binding

    def approve(self, preview, typed_answer: str):
        with self._lock:
            # Any new approval attempt invalidates an earlier approval.
            self._approval = None
            if self._pending is not None:
                self._last = PracticeOutcome(self._pending.binding.operation_id, "staged")
            binding = self._validate(preview)
            if typed_answer != preview.confirmation:
                raise DraftError("confirmation")
            check_tool_cancellation()
            self._identities(binding)
            if self._clock() >= self._expires:
                self._expire()
                raise DraftError("expired")
            self._approval = DraftApproval(replace(binding), self._expires)
            self._last = PracticeOutcome(binding.operation_id, "approved")
            return self._approval

    def deliver(self, preview, approval):
        with self._lock:
            # Approval is one-use even if a preflight check fails.
            held = self._approval
            self._approval = None
            if self._pending is not None:
                self._last = PracticeOutcome(self._pending.binding.operation_id, "staged")
            binding = self._validate(preview)
            if approval is not held or held is None or held.binding != binding or held.expires_at != self._expires:
                self._last = PracticeOutcome(binding.operation_id, "staged")
                raise DraftError("confirmation")

            try:
                check_tool_cancellation()
                self._identities(binding)
                if self._clock() >= self._expires:
                    raise DraftError("expired")
                check_tool_cancellation()
            except (Exception, KeyboardInterrupt):
                self._last = PracticeOutcome(binding.operation_id, "not_attempted")
                self._discard_content()
                return self._last

            # Claim the operation BEFORE entering the possibly-effectful
            # boundary. Never retry this operation or identical content.
            self._attempts[binding.operation_id] = replace(binding)
            self._attempted_content.add(binding.content_digest)
            self._last = PracticeOutcome(binding.operation_id, "uncertain")
            wire = preview.wire
            self._discard_content()
            try:
                receipt = self._gateway.simulate(binding, wire)
                check_tool_cancellation()
                self._identities(binding)
                if type(receipt) is FixtureReceipt and receipt.binding == self._attempts[binding.operation_id]:
                    self._last = PracticeOutcome(binding.operation_id, "simulated_accepted")
            except (Exception, KeyboardInterrupt):
                # Includes cancellation/timeout after potential acceptance.
                # No second delivery; keep only receipt binding, not content.
                pass
            return self._last

    def reconcile(self):
        with self._lock:
            if self._last is None or self._last.state != "uncertain":
                raise DraftError("no_receipt")
            binding = self._attempts[self._last.operation_id]
            try:
                check_tool_cancellation()
                self._identities(binding)
                receipt = self._gateway.lookup(binding.operation_id)
                check_tool_cancellation()
                self._identities(binding)
                if type(receipt) is FixtureReceipt and receipt.binding == binding:
                    self._last = PracticeOutcome(binding.operation_id, "simulated_accepted")
            except (Exception, KeyboardInterrupt):
                # Absence or lookup failure cannot demonstrate non-delivery.
                pass
            return self._last
