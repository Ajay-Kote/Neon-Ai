"""Strict, synthetic in-process form practice. No HTTP client or browser writes."""
from dataclasses import asdict, dataclass
from hashlib import sha256
from html.parser import HTMLParser
import json
from threading import RLock
from time import monotonic
from urllib.parse import urlencode, urljoin
from uuid import uuid4

from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation

ORIGIN = "https://forms.neon.invalid"
PAGE = ORIGIN + "/practice"
DESTINATION = ORIGIN + "/submit"
FORM_ID = "neon-practice"
METHOD = "POST"
ENCODING = "application/x-www-form-urlencoded"
FIELDS = (("topic", ("python", "testing", "research")),
          ("level", ("beginner", "advanced")))
PREVIEW_SECONDS = 90
MAX_ATTEMPTS = 16
MAX_DOCUMENT = 8192
_MESSAGES = {
    "form": "Unsupported or altered practice page/form. No submission attempted.",
    "values": "Choose only the exact synthetic topic and level shown in the form.",
    "missing": "No current form practice preview.",
    "expired": "Form practice preview expired. Stage a fresh preview.",
    "approval": "Exact one-time typed form confirmation required; preview discarded.",
    "duplicate": "This exact practice submission was already attempted. No repeat.",
    "pending": "Discard the previous preview or reconcile its uncertain receipt first.",
    "limit": "Practice session limit reached. Reset the local fixture to start over.",
    "receipt": "No matching verified local receipt; outcome remains uncertain. No retry.",
    "cancelled": "Practice submission cancelled before dispatch.",
}


class FormPracticeError(Exception):
    def __init__(self, code):
        self.code = code if code in _MESSAGES else "form"
        super().__init__(_MESSAGES[self.code])


def _fail(code):
    raise FormPracticeError(code)


# A narrow, declarative fixture contract. The same origin is deliberately not
# accepted by Phase 6A's public HTTPS reader. No actual request is constructed.
def _markup():
    lines = ['<main><h1>NEON form practice</h1>',
             '<p>Choose synthetic values only.</p>',
             f'<form id="{FORM_ID}" method="post" action="/submit" enctype="{ENCODING}">']
    for name, choices in FIELDS:
        lines.extend([f'<label for="{name}">{name}</label>',
                      f'<select id="{name}" name="{name}" required>'])
        lines.extend(f'<option value="{v}">{v}</option>' for v in choices)
        lines.append('</select>')
    lines.append('<button type="submit">Practice submit</button></form></main>')
    return "\n".join(lines)


FIXTURE_HTML = _markup()


def _expected_tokens():
    """Explicit supported structure, not a general HTML sanitization policy."""
    tokens = [
        ("start", "main", ()), ("start", "h1", ()), ("end", "h1", ()),
        ("start", "p", ()), ("end", "p", ()),
        ("start", "form", tuple(sorted({"id": FORM_ID, "method": "post",
                                       "action": "/submit", "enctype": ENCODING}.items()))),
    ]
    for name, choices in FIELDS:
        tokens.extend([
            ("start", "label", (("for", name),)), ("end", "label", ()),
            ("start", "select", (("id", name), ("name", name), ("required", None))),
        ])
        for value in choices:
            tokens.extend([("start", "option", (("value", value),)), ("end", "option", ())])
        tokens.append(("end", "select", ()))
    tokens.extend([("start", "button", (("type", "submit"),)), ("end", "button", ()),
                   ("end", "form", ()), ("end", "main", ())])
    return tuple(tokens)


class _FormParser(HTMLParser):
    """Reject every extra form, control, attribute, base element and override."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens = []
        self.stack = []
        self.action = None
        self.method = None

    def _token(self, token):
        index = len(self.tokens)
        expected = _expected_tokens()
        if index >= len(expected) or token != expected[index]:
            _fail("form")
        self.tokens.append(token)

    def handle_starttag(self, tag, attrs):
        if len(attrs) != len(dict(attrs)):
            _fail("form")
        self._token(("start", tag, tuple(sorted(attrs))))
        self.stack.append(tag)
        if tag == "form":
            self.action = dict(attrs)["action"]
            self.method = dict(attrs)["method"].upper()

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            _fail("form")
        self._token(("end", tag, ()))
        self.stack.pop()

    def handle_data(self, data):
        if data.strip() and (not self.stack or self.stack[-1] not in {"h1", "p", "label", "option", "button"}):
            _fail("form")

    def handle_startendtag(self, tag, attrs):
        _fail("form")

    def handle_decl(self, decl):
        _fail("form")

    def unknown_decl(self, data):
        _fail("form")

    def handle_pi(self, data):
        _fail("form")

    def handle_comment(self, data):
        _fail("form")


@dataclass(frozen=True)
class FormSnapshot:
    scope: str
    revision: int
    page: str
    origin: str
    form_id: str
    destination: str
    method: str
    encoding: str
    fields: tuple
    document_sha256: str


def inspect_document(page, document, scope, revision):
    if (page != PAGE or type(document) is not str or not 1 <= len(document) <= MAX_DOCUMENT
            or any(not (32 <= ord(c) <= 126 or c in "\n\r\t") for c in document)
            or type(scope) is not str or len(scope) != 32 or any(c not in "0123456789abcdef" for c in scope)
            or type(revision) is not int or revision < 1):
        _fail("form")
    parser = _FormParser()
    try:
        parser.feed(document)
        parser.close()
    except (ValueError, AssertionError):
        _fail("form")
    if parser.stack or tuple(parser.tokens) != _expected_tokens():
        _fail("form")
    destination = urljoin(page, parser.action)
    if destination != DESTINATION or parser.method != METHOD:
        _fail("form")
    return FormSnapshot(scope, revision, PAGE, ORIGIN, FORM_ID, destination, METHOD, ENCODING, FIELDS,
                        sha256(document.encode("ascii")).hexdigest())


def _values(topic, level):
    if type(topic) is not str or type(level) is not str or topic not in FIELDS[0][1] or level not in FIELDS[1][1]:
        _fail("values")
    return (("topic", topic), ("level", level))


def _digest(snapshot, values):
    data = json.dumps({"snapshot": asdict(snapshot), "values": values}, sort_keys=True,
                      ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return sha256(data).hexdigest()


@dataclass(frozen=True, repr=False)
class FormPreview:
    operation_id: str
    snapshot: FormSnapshot
    values: tuple
    encoded_body: str
    digest: str
    confirmation: str
    expires: float


@dataclass(frozen=True)
class FormReceipt:
    scope: str
    operation_id: str
    digest: str
    destination: str
    status: str


@dataclass(frozen=True, repr=False)
class Attempt:
    preview: FormPreview
    state: str
    receipt: FormReceipt | None = None


def _preview_binding(preview):
    try:
        raw = json.dumps(asdict(preview), sort_keys=True, ensure_ascii=True, allow_nan=False)
        return sha256(raw.encode("ascii")).hexdigest()
    except (ValueError, TypeError, OverflowError, RecursionError):
        _fail("approval")


def _valid_receipt(receipt, preview):
    return type(receipt) is FormReceipt and receipt == FormReceipt(
        preview.snapshot.scope, preview.operation_id, preview.digest,
        preview.snapshot.destination, "accepted")


def _verify_preview(preview, snapshot):
    if type(preview) is not FormPreview or preview.snapshot != snapshot:
        _fail("form")
    if (type(preview.values) is not tuple or len(preview.values) != 2
            or any(type(v) is not tuple or len(v) != 2 for v in preview.values)):
        _fail("values")
    expected = _values(preview.values[0][1], preview.values[1][1])
    if (preview.values != expected or preview.encoded_body != urlencode(expected)
            or preview.digest != _digest(snapshot, expected)
            or type(preview.operation_id) is not str or len(preview.operation_id) != 32
            or any(c not in "0123456789abcdef" for c in preview.operation_id)
            or preview.confirmation != "SUBMIT " + preview.operation_id):
        _fail("form")


class FormFixture:
    """Only this in-memory fixture can accept an operation; never opens a socket."""
    def __init__(self):
        self._lock = RLock()
        self.reset()

    def reset(self):
        with self._lock:
            self._scope = uuid4().hex
            self._revision = 1
            self._page = PAGE
            self._document = FIXTURE_HTML
            self._receipts = {}
            self._values = set()

    def inspect(self):
        with self._lock:
            return inspect_document(self._page, self._document, self._scope, self._revision)

    def accept(self, preview):
        with self._lock:
            # Reinspect at the acceptance boundary (closes check/accept races).
            snapshot = self.inspect()
            _verify_preview(preview, snapshot)
            if preview.operation_id in self._receipts or preview.values in self._values:
                _fail("duplicate")
            if len(self._receipts) >= MAX_ATTEMPTS:
                _fail("limit")
            receipt = FormReceipt(snapshot.scope, preview.operation_id, preview.digest,
                                  snapshot.destination, "accepted")
            self._receipts[preview.operation_id] = receipt
            self._values.add(preview.values)
            return receipt

    def receipt(self, operation_id):
        with self._lock:
            return self._receipts.get(operation_id)


class FormPracticeSession:
    """Synchronous typed-only approval service, with one pending/uncertain operation."""
    def __init__(self, fixture=None, clock=monotonic):
        self._fixture = fixture if fixture is not None else FormFixture()
        self._clock = clock
        self._lock = RLock()
        self._pending = None
        self._pending_digest = None
        self._last = None
        self._attempted = set()

    def clear(self):
        with self._lock:
            self._fixture.reset()
            self._pending = self._pending_digest = self._last = None
            self._attempted.clear()

    def inspect(self):
        with self._lock:
            return self._fixture.inspect()

    def _discard_expired(self):
        if self._pending is None:
            return
        try:
            if self._pending_digest != _preview_binding(self._pending):
                _fail("approval")
        except FormPracticeError:
            self._pending = self._pending_digest = None
            raise
        if self._pending.expires <= self._clock():
            self._pending = self._pending_digest = None

    def stage(self, topic, level):
        with self._lock:
            self._discard_expired()
            if self._pending is not None or (self._last is not None and self._last.state == "uncertain"):
                _fail("pending")
            values = _values(topic, level)
            if values in self._attempted:
                _fail("duplicate")
            if len(self._attempted) >= MAX_ATTEMPTS:
                _fail("limit")
            snapshot = self._fixture.inspect()
            op = uuid4().hex
            preview = FormPreview(op, snapshot, values, urlencode(values), _digest(snapshot, values),
                                  "SUBMIT " + op, self._clock() + PREVIEW_SECONDS)
            self._pending = preview
            # Preserve an independent immutable copy, including challenge and deadline.
            self._pending_digest = _preview_binding(preview)
            return preview

    def preview(self):
        with self._lock:
            self._discard_expired()
            return self._pending

    def discard(self):
        with self._lock:
            self._pending = self._pending_digest = None

    def status(self):
        with self._lock:
            self._discard_expired()
            return self._last

    def apply(self, confirmation):
        with self._lock:
            preview, binding = self._pending, self._pending_digest
            # Consume before validation or dispatch; no retry on any outcome.
            self._pending = self._pending_digest = None
            if preview is None:
                _fail("missing")
            if (type(confirmation) is not str or confirmation != preview.confirmation
                    or binding != _preview_binding(preview)):
                _fail("approval")
            if preview.expires <= self._clock():
                _fail("expired")
            _verify_preview(preview, self._fixture.inspect())
            if preview.expires <= self._clock():
                _fail("expired")
            if preview.values in self._attempted:
                _fail("duplicate")
            try:
                check_tool_cancellation()
            except ToolExecutionCancelled:
                self._last = Attempt(preview, "cancelled")
                _fail("cancelled")
            self._attempted.add(preview.values)
            self._last = Attempt(preview, "uncertain")
            # From here any error may follow acceptance. Never dispatch again.
            try:
                receipt = self._fixture.accept(preview)
                check_tool_cancellation()
                if not _valid_receipt(receipt, preview):
                    _fail("receipt")
            except (Exception, KeyboardInterrupt):
                return self._last
            self._last = Attempt(preview, "accepted", receipt)
            return self._last

    def reconcile(self):
        with self._lock:
            attempt = self._last
            if attempt is None or attempt.state != "uncertain":
                _fail("receipt")
            try:
                check_tool_cancellation()
                receipt = self._fixture.receipt(attempt.preview.operation_id)
                check_tool_cancellation()
                if not _valid_receipt(receipt, attempt.preview):
                    _fail("receipt")
            except (Exception, KeyboardInterrupt):
                return attempt
            self._last = Attempt(attempt.preview, "accepted", receipt)
            return self._last
