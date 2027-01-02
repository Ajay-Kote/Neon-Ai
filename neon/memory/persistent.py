"""Explicit, local, bounded personal memory; no transcript or provider integration."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import RLock
import time
from uuid import uuid4

from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation

PROFILE_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,31}", re.ASCII)
KEY_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,31}", re.ASCII)
PREFERENCES = {
    "language": ("en", "hi", "hinglish", "auto"),
    "answer-style": ("short", "balanced", "detailed"),
    "theme": ("light", "dark", "system"),
    "editor": ("vscode", "notepad", "other"),
}
PROJECT_STATES = ("active", "paused", "completed")
ROUTINE_FREQUENCIES = ("daily", "weekly", "monthly", "paused")
RETENTION_DAYS = (1, 7, 30, 90)
MAX_ENTRIES = 64
MAX_DB_BYTES = 1024 * 1024
PREVIEW_SECONDS = 90
SOURCE = "typed-local"
APP_ID = 0x4E454F4E  # NEON
SCHEMA_VERSION = 1
_PROFILE_SQL = "CREATE TABLE profile (id TEXT PRIMARY KEY CHECK(length(id) BETWEEN 1 AND 32)) WITHOUT ROWID"
_ENTRY_SQL = """CREATE TABLE entries (
category TEXT NOT NULL,
key TEXT NOT NULL,
value TEXT NOT NULL,
created_at INTEGER NOT NULL,
updated_at INTEGER NOT NULL,
expires_at INTEGER NOT NULL,
revision TEXT NOT NULL,
source TEXT NOT NULL,
PRIMARY KEY(category,key)
) WITHOUT ROWID"""
_SCHEMA = {"profile": _PROFILE_SQL, "entries": _ENTRY_SQL}
_MESSAGES = {
    "profile": "Use a lowercase local profile slug, 1–32 letters, digits or hyphens.",
    "entry": "Use an allowed category, key and structured non-sensitive value.",
    "retention": "Choose retention of 1, 7, 30 or 90 days.",
    "consent": "Persistent memory is off. Preview and explicitly enable the selected profile first.",
    "pending": "Discard the existing memory preview before staging another.",
    "missing": "No matching memory preview or entry.",
    "approval": "Exact fresh one-time typed approval required; preview discarded.",
    "expired": "Memory preview expired. Stage a fresh preview.",
    "storage": "Local memory storage unavailable, unsafe, incompatible or corrupted.",
    "stale": "The approved memory entry changed or expired. Inspect and stage again.",
    "limit": "The local memory profile reached its bounded entry or storage limit.",
    "cancelled": "Memory operation cancelled before commit.",
    "uncertain": "Memory commit could not be verified. Inspect the profile before staging again.",
}


class PersistentMemoryError(Exception):
    def __init__(self, code):
        self.code = code if code in _MESSAGES else "storage"
        super().__init__(_MESSAGES[self.code])


def _fail(code):
    raise PersistentMemoryError(code)


def profile_id(value):
    if type(value) is not str or not PROFILE_PATTERN.fullmatch(value):
        _fail("profile")
    return value


def entry_key(category, key):
    if type(category) is not str or type(key) is not str or not KEY_PATTERN.fullmatch(key):
        _fail("entry")
    if category == "preference" and key in PREFERENCES:
        return category, key
    if category in {"project", "routine"}:
        return category, key
    _fail("entry")


def entry_value(category, key, value):
    entry_key(category, key)
    allowed = PREFERENCES[key] if category == "preference" else (
        PROJECT_STATES if category == "project" else ROUTINE_FREQUENCIES)
    if type(value) is not str or value not in allowed:
        _fail("entry")
    return value


def retention_days(value):
    if type(value) is not int or value not in RETENTION_DAYS:
        _fail("retention")
    return value


def _uuid(value):
    return type(value) is str and len(value) == 32 and all(c in "0123456789abcdef" for c in value)


def _epoch(value):
    # Bound persisted timestamps to dates representable across all target OSes.
    if type(value) is not int or not 0 <= value <= 4_102_444_800:
        _fail("storage")
    return value


@dataclass(frozen=True, repr=False)
class Entry:
    category: str
    key: str
    value: str
    created_at: int
    updated_at: int
    expires_at: int
    revision: str
    source: str = SOURCE


def _validate_entry(entry):
    if type(entry) is not Entry:
        _fail("storage")
    try:
        entry_value(entry.category, entry.key, entry.value)
        created, updated, expires = map(_epoch, (entry.created_at, entry.updated_at, entry.expires_at))
    except PersistentMemoryError:
        _fail("storage")
    if (not created <= updated < expires or expires - updated not in {x * 86400 for x in RETENTION_DAYS}
            or not _uuid(entry.revision) or entry.source != SOURCE):
        _fail("storage")
    return entry


def _plain(info, directory=False):
    return ((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            and info.st_ino != 0
            and (directory or info.st_nlink == 1))


def _identity(info):
    return info.st_dev, info.st_ino


def _private(info, directory=False):
    if not _plain(info, directory):
        _fail("storage")
    if os.name != "nt":
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            _fail("storage")


def memory_root():
    # The OS user profile is trusted configuration, not model/user path input.
    return Path.home() / ".neon-personal-memory-v1"


class MemoryStore:
    """One database per OS-user-local logical profile; SQLite plaintext.

    No custom path in the CLI. A root override is only for integration tests.
    Reject unexpected files, schemas, links, and permissive POSIX modes.
    Windows relies on inherited user-profile ACLs; not an adversarial sandbox.
    """
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else memory_root()

    def path(self, profile):
        return self.root / ("profile-" + profile_id(profile) + ".sqlite3")

    def _root(self, create=False):
        try:
            if create:
                try:
                    self.root.mkdir(mode=0o700)
                except FileExistsError:
                    pass
            info = self.root.lstat()
            _private(info, directory=True)
            return _identity(info)
        except OSError:
            _fail("storage")

    def _no_sidecars(self, path):
        # Refuse even a dangling symlink or hot journal; do not auto-recover
        # an unverified database from a sidecar. No WAL is enabled.
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                Path(str(path) + suffix).lstat()
            except FileNotFoundError:
                continue
            except OSError:
                _fail("storage")
            _fail("storage")

    def _file(self, path):
        try:
            info = path.lstat()
            _private(info)
            if info.st_size > MAX_DB_BYTES:
                _fail("limit")
            return _identity(info)
        except OSError:
            _fail("storage")

    def _schema(self, connection, profile):
        app = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        objects = connection.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY name LIMIT 4").fetchall()
        actual = {name: sql for kind, name, sql in objects if kind == "table"}
        if (app != APP_ID or version != SCHEMA_VERSION or len(objects) != 2 or actual != _SCHEMA
                or connection.execute("SELECT id FROM profile LIMIT 2").fetchall() != [(profile,)]):
            _fail("storage")
        if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
            _fail("storage")

    def _connect(self, profile, create=False):
        path = self.path(profile)
        root_identity = self._root(create=create)
        self._no_sidecars(path)
        new = False
        connection = None
        try:
            if create:
                try:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                                 getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o600)
                except FileExistsError:
                    pass
                else:
                    try:
                        _private(os.fstat(fd))
                    finally:
                        os.close(fd)
                    new = True
            file_identity = self._file(path)
            if self._root() != root_identity:
                _fail("storage")
            self._no_sidecars(path)
            # Use mode=rw: SQLite must never create a path not explicitly staged.
            connection = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True,
                                         timeout=1.0, isolation_level=None)
            if self._root() != root_identity or self._file(path) != file_identity:
                _fail("storage")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute("PRAGMA secure_delete=ON")
            connection.execute("PRAGMA synchronous=FULL")
            if new:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(_PROFILE_SQL)
                connection.execute(_ENTRY_SQL)
                connection.execute("INSERT INTO profile(id) VALUES (?)", (profile,))
                connection.execute(f"PRAGMA application_id={APP_ID}")
                connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                connection.execute("COMMIT")
            self._schema(connection, profile)
            return connection, root_identity, file_identity
        except (OSError, sqlite3.Error):
            if connection is not None:
                connection.close()
            _fail("storage")
        except BaseException:
            if connection is not None:
                connection.close()
            raise

    def _check_identity(self, profile, root_identity, file_identity):
        if self._root() != root_identity or self._file(self.path(profile)) != file_identity:
            _fail("storage")

    def enable(self, profile):
        con, root_id, file_id = self._connect(profile, create=True)
        try:
            self._check_identity(profile, root_id, file_id)
            return root_id, file_id
        finally:
            con.close()

    def _rows(self, con):
        rows = con.execute(
            "SELECT category,key,value,created_at,updated_at,expires_at,revision,source "
            "FROM entries ORDER BY category,key LIMIT ?", (MAX_ENTRIES + 1,)
        ).fetchall()
        if len(rows) > MAX_ENTRIES:
            _fail("limit")
        return tuple(_validate_entry(Entry(*row)) for row in rows)

    def _transaction(self, profile, binding, now, action=None):
        now = _epoch(now)
        try:
            check_tool_cancellation()
        except ToolExecutionCancelled:
            _fail("cancelled")
        con, root_id, file_id = self._connect(profile)
        committing = False
        try:
            if binding != (root_id, file_id):
                _fail("storage")
            con.execute("BEGIN IMMEDIATE")
            # Recheck schema under the write lock; no triggers or unexpected tables.
            self._schema(con, profile)
            self._check_identity(profile, root_id, file_id)
            rows = self._rows(con)
            # Refuse a backwards clock relative to any record's recorded update.
            if any(row.updated_at > now for row in rows):
                _fail("storage")
            live = tuple(row for row in rows if row.expires_at > now)
            # Retention cleanup is part of explicitly enabled local-profile access.
            con.execute("DELETE FROM entries WHERE expires_at<=?", (now,))
            value = action(con, live) if action else live
            self._check_identity(profile, root_id, file_id)
            check_tool_cancellation()
            committing = True
            con.execute("COMMIT")
            self._check_identity(profile, root_id, file_id)
            return value
        except ToolExecutionCancelled:
            _fail("uncertain" if committing else "cancelled")
        except (sqlite3.Error, OSError, KeyboardInterrupt):
            _fail("uncertain" if committing else "storage")
        except PersistentMemoryError:
            if committing:
                _fail("uncertain")
            raise
        finally:
            if con.in_transaction:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            con.close()

    def list(self, profile, binding, now):
        return self._transaction(profile, binding, now)

    def change(self, profile, binding, now, category, key, previous, replacement):
        entry_key(category, key)
        if previous is not None:
            _validate_entry(previous)
            if (previous.category, previous.key) != (category, key):
                _fail("stale")
        if replacement is not None:
            _validate_entry(replacement)
            if (replacement.category, replacement.key) != (category, key) or replacement.expires_at <= now:
                _fail("stale")
        def action(con, live):
            current = next((r for r in live if (r.category, r.key) == (category, key)), None)
            if current != previous:
                _fail("stale")
            if replacement is None:
                if current is None:
                    _fail("missing")
                con.execute("DELETE FROM entries WHERE category=? AND key=?", (category, key))
            else:
                if current is None and len(live) >= MAX_ENTRIES:
                    _fail("limit")
                con.execute(
                    "INSERT INTO entries(category,key,value,created_at,updated_at,expires_at,revision,source) "
                    "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(category,key) DO UPDATE SET "
                    "value=excluded.value,created_at=excluded.created_at,updated_at=excluded.updated_at,"
                    "expires_at=excluded.expires_at,revision=excluded.revision,source=excluded.source",
                    (replacement.category, replacement.key, replacement.value, replacement.created_at,
                     replacement.updated_at, replacement.expires_at, replacement.revision, replacement.source),
                )
            return replacement
        return self._transaction(profile, binding, now, action)


@dataclass(frozen=True, repr=False)
class ConsentPreview:
    profile: str
    path: str
    confirmation: str
    expires: float


@dataclass(frozen=True, repr=False)
class WritePreview:
    profile: str
    path: str
    storage_identity: tuple
    action: str
    category: str
    key: str
    previous: Entry | None
    replacement: Entry | None
    confirmation: str
    expires: float


def _binding(value):
    try:
        return sha256(json.dumps(asdict(value), ensure_ascii=True, sort_keys=True,
                                 allow_nan=False).encode("ascii")).hexdigest()
    except (TypeError, ValueError, OverflowError, RecursionError):
        _fail("approval")


class MemorySession:
    """Typed-only controller; consent is never persisted or forwarded to a model."""
    def __init__(self, store=None, wall_clock=lambda: int(time.time()), monotonic=time.monotonic):
        self.store = store if store is not None else MemoryStore()
        self._wall = wall_clock
        self._mono = monotonic
        self._lock = RLock()
        self.profile = "default"
        self._consent = None
        self._pending = self._pending_binding = None

    @property
    def enabled(self):
        return self._consent is not None

    def clear(self):
        with self._lock:
            self._consent = self._pending = self._pending_binding = None

    def select(self, profile):
        with self._lock:
            profile = profile_id(profile)
            self.clear()
            self.profile = profile
            return profile

    def _prune(self):
        if self._pending is not None:
            try:
                if self._pending_binding != _binding(self._pending):
                    _fail("approval")
            except PersistentMemoryError:
                self.discard()
                raise
            if self._pending.expires <= self._mono():
                self.discard()

    def discard(self):
        with self._lock:
            self._pending = self._pending_binding = None

    def _stage(self, preview):
        self._pending, self._pending_binding = preview, _binding(preview)
        return preview

    def preview(self):
        with self._lock:
            self._prune()
            return self._pending

    def enable_preview(self):
        with self._lock:
            self._prune()
            if self._pending is not None or self.enabled:
                _fail("pending")
            return self._stage(ConsentPreview(self.profile, str(self.store.path(self.profile)),
                                              "ENABLE " + uuid4().hex, self._mono() + PREVIEW_SECONDS))

    def _require(self):
        if self._consent is None:
            _fail("consent")
        return self._consent

    def entries(self):
        with self._lock:
            return self.store.list(self.profile, self._require(), _epoch(self._wall()))

    def _stage_change(self, category, key, value=None, days=None, delete=False):
        with self._lock:
            self._prune()
            binding = self._require()
            if self._pending is not None:
                _fail("pending")
            entry_key(category, key)
            if not delete:
                entry_value(category, key, value)
                retention_days(days)
            now = _epoch(self._wall())
            rows = self.store.list(self.profile, binding, now)
            previous = next((r for r in rows if (r.category, r.key) == (category, key)), None)
            if delete and previous is None:
                _fail("missing")
            replacement = None if delete else _validate_entry(Entry(
                category, key, value, previous.created_at if previous is not None else now,
                now, _epoch(now + days * 86400), uuid4().hex))
            if replacement is not None and previous is None and len(rows) >= MAX_ENTRIES:
                _fail("limit")
            action = "delete" if delete else ("edit" if previous else "create")
            return self._stage(WritePreview(self.profile, str(self.store.path(self.profile)), binding,
                                            action, category, key, previous, replacement,
                                            ("DELETE " if delete else "SAVE ") + uuid4().hex,
                                            self._mono() + PREVIEW_SECONDS))

    def stage_set(self, category, key, value, days):
        return self._stage_change(category, key, value, days)

    def stage_delete(self, category, key):
        return self._stage_change(category, key, delete=True)

    def confirm(self, confirmation):
        with self._lock:
            preview, binding = self._pending, self._pending_binding
            self.discard()
            if preview is None:
                _fail("missing")
            if (type(confirmation) is not str or confirmation != preview.confirmation
                    or binding != _binding(preview) or preview.profile != self.profile
                    or preview.path != str(self.store.path(self.profile))):
                _fail("approval")
            if preview.expires <= self._mono():
                _fail("expired")
            try:
                check_tool_cancellation()
            except ToolExecutionCancelled:
                _fail("cancelled")
            if type(preview) is ConsentPreview:
                self._consent = self.store.enable(self.profile)
                return preview
            if type(preview) is not WritePreview or self._require() != preview.storage_identity:
                _fail("approval")
            return self.store.change(self.profile, self._consent, _epoch(self._wall()),
                                     preview.category, preview.key, preview.previous, preview.replacement)
