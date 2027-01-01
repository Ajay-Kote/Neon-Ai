"""Explicit, bounded local memory; never a provider context or tool registry."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import stat
from time import time
import unicodedata

KINDS = frozenset({"preference", "project", "routine"})
RETENTION_DAYS = 90
MAX_ITEMS = 256
MAX_VALUE = 1000
_KEY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_SECRET_LABEL = re.compile(r"password|passwd|secret|token|api[_.-]?key|credential|private[_.-]?key|otp|pin(?:$|[_.-])")


class MemoryError(ValueError):
    """A safe, non-content-bearing error message."""


@dataclass(frozen=True)
class MemoryEntry:
    key: str
    kind: str
    value: str
    expires_at: int


class MemoryStore:
    def __init__(self, path: Path, *, clock=time):
        self.path = Path(path)
        self.clock = clock

    @staticmethod
    def _check_private(path: Path, *, directory: bool) -> None:
        if path.is_symlink() or path.is_junction():
            raise MemoryError("Local memory does not follow links or junctions.")
        info = path.stat()
        correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if not correct_type or (not directory and info.st_nlink != 1):
            raise MemoryError("Local memory requires a private, regular storage location.")
        if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise MemoryError("Local memory storage must be private to this user.")

    def _exists(self) -> bool:
        if self.path.parent.is_symlink() or self.path.parent.is_junction():
            raise MemoryError("Local memory does not follow links or junctions.")
        if not self.path.parent.exists():
            return False
        self._check_private(self.path.parent, directory=True)
        if self.path.is_symlink() or self.path.is_junction():
            raise MemoryError("Local memory does not follow links or junctions.")
        if not self.path.exists():
            return False
        self._check_private(self.path, directory=False)
        return True

    @contextmanager
    def _connection(self):
        if not self._exists():
            yield None
            return
        connection = sqlite3.connect(self.path.absolute().as_uri() + "?mode=rw", uri=True, timeout=3)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("PRAGMA trusted_schema = OFF")
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _enabled(connection) -> bool:
        return bool(connection.execute("SELECT enabled FROM consent WHERE id=1").fetchone()[0])

    def status(self) -> bool:
        with self._connection() as connection:
            return connection is not None and self._enabled(connection)

    def enable(self) -> None:
        if not self._exists():
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._check_private(self.path.parent, directory=True)
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with self._connection() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS consent (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))")
            connection.execute("CREATE TABLE IF NOT EXISTS entries (key TEXT PRIMARY KEY, kind TEXT NOT NULL, value TEXT NOT NULL, expires_at INTEGER NOT NULL)")
            connection.execute("INSERT INTO consent VALUES (1,1) ON CONFLICT(id) DO UPDATE SET enabled=1")

    def disable(self) -> None:
        with self._connection() as connection:
            if connection is not None:
                connection.execute("UPDATE consent SET enabled=0 WHERE id=1")

    @staticmethod
    def _key(raw: str) -> str:
        key = raw.lower()
        if not _KEY.fullmatch(key):
            raise MemoryError("Use a 1–64 character key (letters, numbers, dot, underscore or hyphen).")
        return key

    def _prune(self, connection) -> None:
        connection.execute("DELETE FROM entries WHERE expires_at <= ?", (int(self.clock()),))

    def set(self, kind: str, key: str, value: str) -> None:
        key = self._key(key)
        if _SECRET_LABEL.search(key):
            raise MemoryError("Do not store credentials or secrets in local memory.")
        if kind not in KINDS:
            raise MemoryError("Choose preference, project or routine.")
        if not value.strip() or len(value) > MAX_VALUE or any(unicodedata.category(c).startswith("C") for c in value):
            raise MemoryError("Use 1–1,000 visible text characters; control characters are not allowed.")
        with self._connection() as connection:
            if connection is None or not self._enabled(connection):
                raise MemoryError("Local memory is disabled. Opt in with /memory enable.")
            self._prune(connection)
            existing = connection.execute("SELECT 1 FROM entries WHERE key=?", (key,)).fetchone()
            if not existing and connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] >= MAX_ITEMS:
                raise MemoryError("Local memory is full. Forget an entry before adding one.")
            connection.execute(
                "INSERT INTO entries VALUES (?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, value=excluded.value, expires_at=excluded.expires_at",
                (key, kind, value, int(self.clock()) + RETENTION_DAYS * 86400),
            )

    def entries(self) -> list[MemoryEntry]:
        with self._connection() as connection:
            if connection is None:
                return []
            self._prune(connection)
            return [MemoryEntry(*record) for record in connection.execute(
                "SELECT key, kind, value, expires_at FROM entries ORDER BY key LIMIT ?", (MAX_ITEMS,)
            )]

    def forget(self, key: str) -> bool:
        key = self._key(key)
        with self._connection() as connection:
            if connection is None:
                return False
            return connection.execute("DELETE FROM entries WHERE key=?", (key,)).rowcount == 1

    def clear(self) -> None:
        with self._connection() as connection:
            if connection is not None:
                connection.execute("DELETE FROM entries")


def default_store() -> MemoryStore:
    return MemoryStore(Path.home() / ".neon" / "memory.sqlite3")
