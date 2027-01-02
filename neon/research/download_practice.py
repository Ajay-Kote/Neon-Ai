"""Bounded synthetic download fixture with isolated, no-overwrite local storage."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
from threading import RLock
from time import monotonic
from uuid import uuid4

from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation

ORIGIN = "https://downloads.neon.invalid"
MAX_BYTES = 8192
PREVIEW_SECONDS = 90
_ASSETS = {
    "notes": ("practice-notes.txt", "text/plain", b"NEON synthetic practice notes.\nNo real web download.\n"),
    "table": ("practice-table.csv", "text/csv", b"topic,level\npython,beginner\ntesting,advanced\n"),
}
_NAMES = frozenset(a[0] for a in _ASSETS.values())
_MESSAGES = {
    "asset": "Choose only an exact synthetic download asset: notes or table.",
    "source": "Synthetic source metadata, origin, response type, length or hash mismatch.",
    "limit": "Synthetic download exceeded its size limit.",
    "path": "Controlled destination is unavailable, altered or unsafe.",
    "collision": "Destination already exists. Overwrite is never permitted.",
    "pending": "Discard the current preview or reconcile the uncertain save first.",
    "missing": "No matching current practice preview or receipt.",
    "expired": "Practice approval expired. Stage a fresh preview.",
    "approval": "Exact fresh one-time typed approval required; preview discarded.",
    "duplicate": "This synthetic file was already attempted. No repeat save in this scope.",
    "cancelled": "Practice operation cancelled.",
    "receipt": "Receipt or file identity/content could not be verified.",
}


class DownloadPracticeError(Exception):
    def __init__(self, code):
        self.code = code if code in _MESSAGES else "path"
        super().__init__(_MESSAGES[self.code])


def _fail(code):
    raise DownloadPracticeError(code)


@dataclass(frozen=True)
class Asset:
    scope: str
    revision: int
    key: str
    url: str
    filename: str
    mime: str
    length: int
    digest: str


@dataclass(frozen=True, repr=False)
class Response:
    status: int
    url: str
    mime: str
    length: int
    disposition: str
    encoding: str
    body: bytes


def _get_asset(key, scope, revision):
    if type(key) is not str or key not in _ASSETS:
        _fail("asset")
    filename, mime, data = _ASSETS[key]
    return Asset(scope, revision, key, f"{ORIGIN}/files/{filename}", filename, mime,
                 len(data), sha256(data).hexdigest())


def _check_asset(asset, key):
    if (type(asset) is not Asset or type(asset.scope) is not str or len(asset.scope) != 32
            or any(c not in "0123456789abcdef" for c in asset.scope)
            or type(asset.revision) is not int or asset.revision < 1
            or asset != _get_asset(key, asset.scope, asset.revision)):
        _fail("source")
    return asset


def _body(response, asset):
    if type(response) is not Response or type(response.body) is not bytes:
        _fail("source")
    if len(response.body) > MAX_BYTES or (type(response.length) is int and response.length > MAX_BYTES):
        _fail("limit")
    if (type(response.status) is not int or response.status != 200 or response.url != asset.url
            or response.mime != asset.mime or type(response.length) is not int
            or response.length != asset.length or len(response.body) != asset.length
            or response.disposition != f'attachment; filename="{asset.filename}"'
            or response.encoding != "identity" or sha256(response.body).hexdigest() != asset.digest):
        _fail("source")
    return response.body


class DownloadFixture:
    """In-process source metadata and responses; reserved source URLs never fetched."""
    def __init__(self):
        self.scope = uuid4().hex
        self.revision = 1

    def inspect(self, key):
        return _get_asset(key, self.scope, self.revision)

    def fetch(self, asset):
        if self.inspect(asset.key) != asset:
            _fail("source")
        data = _ASSETS[asset.key][2]
        return Response(200, asset.url, asset.mime, len(data),
                        f'attachment; filename="{asset.filename}"', "identity", data)


@dataclass(frozen=True)
class Destination:
    root: str
    root_identity: tuple[int, int]
    filename: str
    path: str


@dataclass(frozen=True, repr=False)
class SavePreview:
    operation_id: str
    asset: Asset
    destination: Destination
    confirmation: str
    expires: float


@dataclass(frozen=True)
class Receipt:
    operation_id: str
    asset: Asset
    destination: Destination
    file_identity: tuple[int, int]


@dataclass(frozen=True, repr=False)
class OpenPreview:
    receipt: Receipt
    confirmation: str
    expires: float


@dataclass(frozen=True, repr=False)
class SaveAttempt:
    preview: SavePreview
    state: str
    receipt: Receipt | None = None


def _binding(value):
    try:
        return sha256(json.dumps(asdict(value), ensure_ascii=True, sort_keys=True,
                                 allow_nan=False).encode("ascii")).hexdigest()
    except (ValueError, TypeError, OverflowError, RecursionError):
        _fail("approval")


def _identity(info):
    return (info.st_dev, info.st_ino)


def _plain(info, directory=False):
    return ((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            and info.st_ino != 0)


class PracticeStore:
    """Only fixed fixture names under one private temporary directory.

    POSIX directory-relative operations anchor the checked directory. Windows
    uses checked absolute paths; not a hardened sandbox against local races.
    Normal path collisions are refused and verified file bytes alone may open.
    """
    def __init__(self):
        self.root = None
        self.identity = None
        self._receipts = {}
        self._owned = {}

    def _ensure(self, create=False):
        try:
            if self.root is None:
                if not create:
                    _fail("path")
                self.root = Path(tempfile.mkdtemp(prefix="neon-download-practice-")).resolve(strict=True)
                info = self.root.lstat()
                if not _plain(info, directory=True):
                    _fail("path")
                self.identity = _identity(info)
            info = self.root.lstat()
            if not _plain(info, directory=True) or _identity(info) != self.identity:
                _fail("path")
            return self.root
        except OSError:
            _fail("path")

    @contextmanager
    def _access(self):
        root = self._ensure()
        fd = None
        try:
            if os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd and hasattr(os, "O_DIRECTORY"):
                fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
                info = os.fstat(fd)
                if not _plain(info, directory=True) or _identity(info) != self.identity:
                    _fail("path")
            yield fd
            self._ensure()
        finally:
            if fd is not None:
                os.close(fd)

    def _stat(self, name, fd):
        if fd is None:
            return (self._ensure() / name).lstat()
        return os.stat(name, dir_fd=fd, follow_symlinks=False)

    def _open(self, name, flags, fd, mode=0o600):
        flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        if fd is None:
            return os.open(self._ensure() / name, flags, mode)
        return os.open(name, flags, mode, dir_fd=fd)

    def _link(self, temporary, filename, fd):
        if fd is None:
            root = self._ensure()
            # os.link never overwrites an existing destination.
            os.link(root / temporary, root / filename)
        else:
            os.link(temporary, filename, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)

    def _unlink(self, name, fd, identity):
        try:
            info = self._stat(name, fd)
            if _plain(info) and _identity(info) == identity:
                if fd is None:
                    (self._ensure() / name).unlink()
                else:
                    os.unlink(name, dir_fd=fd)
                return True
        except OSError:
            pass
        return False

    def destination(self, filename, *, create=True):
        if filename not in _NAMES:
            _fail("path")
        root = self._ensure(create=create)
        return Destination(str(root), self.identity, filename, str(root / filename))

    def check_empty(self, destination):
        if destination != self.destination(destination.filename, create=False):
            _fail("path")
        try:
            with self._access() as fd:
                try:
                    self._stat(destination.filename, fd)
                except FileNotFoundError:
                    return
                _fail("collision")
        except OSError:
            _fail("path")

    def _read(self, receipt, fd):
        name = receipt.destination.filename
        try:
            before = self._stat(name, fd)
            if (not _plain(before) or _identity(before) != receipt.file_identity or
                    before.st_size != receipt.asset.length or before.st_nlink != 1):
                _fail("receipt")
            handle = self._open(name, os.O_RDONLY, fd)
            with os.fdopen(handle, "rb") as stream:
                actual = os.fstat(stream.fileno())
                if (not _plain(actual) or _identity(actual) != receipt.file_identity or
                        actual.st_size != receipt.asset.length or actual.st_nlink != 1):
                    _fail("receipt")
                data = stream.read(MAX_BYTES + 1)
                after = os.fstat(stream.fileno())
                if (_identity(after) != receipt.file_identity or after.st_size != receipt.asset.length
                        or after.st_nlink != 1):
                    _fail("receipt")
            final = self._stat(name, fd)
            if (not _plain(final) or _identity(final) != receipt.file_identity or final.st_nlink != 1
                    or len(data) != receipt.asset.length or sha256(data).hexdigest() != receipt.asset.digest):
                _fail("receipt")
            return data
        except OSError:
            _fail("receipt")

    def publish(self, preview, data):
        asset, dest = preview.asset, preview.destination
        _check_asset(asset, asset.key)
        if (type(data) is not bytes or len(data) != asset.length or len(data) > MAX_BYTES
                or sha256(data).hexdigest() != asset.digest or dest.filename != asset.filename):
            _fail("source")
        self.check_empty(dest)
        temporary = ".stage-" + uuid4().hex
        try:
            with self._access() as dir_fd:
                initial = None
                linked = False
                try:
                    handle = self._open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, dir_fd)
                    with os.fdopen(handle, "wb") as stream:
                        info = os.fstat(stream.fileno())
                        initial = _identity(info)
                        if not _plain(info) or info.st_nlink != 1:
                            _fail("path")
                        written = stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                        if written != len(data) or os.fstat(stream.fileno()).st_size != len(data):
                            _fail("receipt")
                    check_tool_cancellation()
                    info = self._stat(temporary, dir_fd)
                    if not _plain(info) or _identity(info) != initial or info.st_nlink != 1:
                        _fail("path")
                    self._ensure()
                    self._link(temporary, dest.filename, dir_fd)
                    linked = True
                finally:
                    if initial is not None and not self._unlink(temporary, dir_fd, initial):
                        _fail("receipt")
                if not linked:
                    _fail("receipt")
                receipt = Receipt(preview.operation_id, asset, dest, initial)
                # Track even an uncertain linked file; cleanup never deletes changed bytes.
                self._owned[dest.filename] = receipt
                self._read(receipt, dir_fd)
                self._ensure()
                self._receipts[preview.operation_id] = receipt
                return receipt
        except FileExistsError:
            _fail("collision")
        except OSError:
            _fail("path")

    def receipt(self, operation_id):
        return self._receipts.get(operation_id)

    def read_verified(self, receipt):
        if (type(receipt) is not Receipt or self._receipts.get(receipt.operation_id) != receipt
                or receipt.destination != self.destination(receipt.asset.filename, create=False)):
            _fail("receipt")
        with self._access() as fd:
            return self._read(receipt, fd)

    def clear(self):
        """Best effort removal of verified owned files only, never recursive."""
        if self.root is None:
            return True
        clean = True
        try:
            with self._access() as fd:
                for name, receipt in self._owned.items():
                    try:
                        self._read(receipt, fd)
                        if not self._unlink(name, fd, receipt.file_identity):
                            clean = False
                    except DownloadPracticeError:
                        clean = False
            self._ensure().rmdir()
        except (OSError, DownloadPracticeError):
            clean = False
        self.root = self.identity = None
        self._owned.clear()
        self._receipts.clear()
        return clean


class DownloadPracticeSession:
    """One-shot typed save and separate typed inert-text opening gates."""
    def __init__(self, fixture=None, store=None, clock=monotonic):
        self._fixture = fixture if fixture is not None else DownloadFixture()
        self._store = store if store is not None else PracticeStore()
        self._clock = clock
        self._lock = RLock()
        self._pending = self._pending_binding = None
        self._open = self._open_binding = None
        self._attempted = set()
        self._accepted = {}
        self._last = None

    def clear(self):
        with self._lock:
            clean = self._store.clear()
            self._fixture = DownloadFixture()
            self._pending = self._pending_binding = self._open = self._open_binding = self._last = None
            self._attempted.clear()
            self._accepted.clear()
            return clean

    def assets(self):
        with self._lock:
            return tuple(_check_asset(self._fixture.inspect(k), k) for k in _ASSETS)

    def _expire(self):
        for attr, binding_attr in (("_pending", "_pending_binding"), ("_open", "_open_binding")):
            value = getattr(self, attr)
            if value is not None:
                try:
                    if getattr(self, binding_attr) != _binding(value):
                        _fail("approval")
                except DownloadPracticeError:
                    setattr(self, attr, None)
                    setattr(self, binding_attr, None)
                    raise
                if value.expires <= self._clock():
                    setattr(self, attr, None)
                    setattr(self, binding_attr, None)

    def stage(self, key):
        with self._lock:
            self._expire()
            if self._pending is not None or self._open is not None or (self._last and self._last.state == "uncertain"):
                _fail("pending")
            asset = _check_asset(self._fixture.inspect(key), key)
            if key in self._attempted:
                _fail("duplicate")
            dest = self._store.destination(asset.filename)
            self._store.check_empty(dest)
            op = uuid4().hex
            preview = SavePreview(op, asset, dest, "SAVE " + op, self._clock() + PREVIEW_SECONDS)
            self._pending, self._pending_binding = preview, _binding(preview)
            return preview

    def preview(self):
        with self._lock:
            self._expire()
            return self._pending or self._open

    def discard(self):
        with self._lock:
            self._pending = self._pending_binding = self._open = self._open_binding = None

    def status(self):
        with self._lock:
            self._expire()
            return self._last

    def _approved(self, value, binding, confirmation):
        if value is None:
            _fail("missing")
        if type(confirmation) is not str or confirmation != value.confirmation or binding != _binding(value):
            _fail("approval")
        if value.expires <= self._clock():
            _fail("expired")

    def _verified(self, receipt, preview):
        return (type(receipt) is Receipt and receipt.operation_id == preview.operation_id
                and receipt.asset == preview.asset and receipt.destination == preview.destination
                and type(receipt.file_identity) is tuple and len(receipt.file_identity) == 2
                and all(type(v) is int for v in receipt.file_identity) and receipt.file_identity[1] != 0)

    def apply(self, confirmation):
        with self._lock:
            preview, binding = self._pending, self._pending_binding
            self._pending = self._pending_binding = None
            self._approved(preview, binding, confirmation)
            asset = _check_asset(self._fixture.inspect(preview.asset.key), preview.asset.key)
            if asset != preview.asset:
                _fail("source")
            self._store.check_empty(preview.destination)
            if preview.expires <= self._clock():
                _fail("expired")
            if asset.key in self._attempted:
                _fail("duplicate")
            try:
                check_tool_cancellation()
            except ToolExecutionCancelled:
                _fail("cancelled")
            self._attempted.add(asset.key)
            self._last = SaveAttempt(preview, "rejected")
            try:
                data = _body(self._fixture.fetch(asset), asset)
                check_tool_cancellation()
            except ToolExecutionCancelled:
                _fail("cancelled")
            except DownloadPracticeError:
                raise
            except Exception:
                _fail("source")
            if preview.expires <= self._clock():
                _fail("expired")
            self._last = SaveAttempt(preview, "uncertain")
            try:
                receipt = self._store.publish(preview, data)
                check_tool_cancellation()
                if not self._verified(receipt, preview):
                    _fail("receipt")
                self._store.read_verified(receipt)
            except (Exception, KeyboardInterrupt):
                return self._last
            self._accepted[asset.key] = receipt
            self._last = SaveAttempt(preview, "saved", receipt)
            return self._last

    def reconcile(self):
        with self._lock:
            attempt = self._last
            if attempt is None or attempt.state != "uncertain":
                _fail("missing")
            try:
                check_tool_cancellation()
                receipt = self._store.receipt(attempt.preview.operation_id)
                if not self._verified(receipt, attempt.preview):
                    _fail("receipt")
                self._store.read_verified(receipt)
                check_tool_cancellation()
            except (Exception, KeyboardInterrupt):
                return attempt
            self._accepted[receipt.asset.key] = receipt
            self._last = SaveAttempt(attempt.preview, "saved", receipt)
            return self._last

    def plan_open(self, key):
        with self._lock:
            self._expire()
            if self._open is not None or self._pending is not None or (self._last and self._last.state == "uncertain"):
                _fail("pending")
            if type(key) is not str or key not in _ASSETS:
                _fail("asset")
            receipt = self._accepted.get(key)
            if receipt is None:
                _fail("missing")
            value = OpenPreview(receipt, "OPEN " + uuid4().hex, self._clock() + PREVIEW_SECONDS)
            self._open, self._open_binding = value, _binding(value)
            return value

    def open(self, confirmation):
        with self._lock:
            value, binding = self._open, self._open_binding
            self._open = self._open_binding = None
            self._approved(value, binding, confirmation)
            if self._accepted.get(value.receipt.asset.key) != value.receipt:
                _fail("receipt")
            try:
                check_tool_cancellation()
                data = self._store.read_verified(value.receipt)
                check_tool_cancellation()
                if value.expires <= self._clock():
                    _fail("expired")
                return data.decode("ascii")
            except ToolExecutionCancelled:
                _fail("cancelled")
            except UnicodeError:
                _fail("receipt")
