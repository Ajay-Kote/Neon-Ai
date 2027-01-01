"""Bounded, local Windows file discovery and identifier-based shell handoff."""

from __future__ import annotations

import heapq
import os
import re
import stat
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from neon.desktop.filesystem import native as native
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported, check_tool_cancellation, claim_tool_identity

FILE_SEARCHES = frozenset({"search_files", "search_folders", "list_directory", "get_recent_files"})
FILE_OPENS = frozenset({"open_file", "open_folder"})
CREATES = frozenset({"create_file", "create_folder"})
FILE_CHANGES = CREATES | {"copy_item", "move_item", "rename_item", "delete_item"}
FILE_TOOLS = FILE_SEARCHES | FILE_OPENS | FILE_CHANGES | {"get_file_info"}
PAGE_LIMIT = 20
MAX_OFFSET = 200
RESULT_LIFETIME = 90
DEFAULT_SEARCH_ENTRIES = 4000
DEFAULT_SEARCH_SECONDS = 1.5
_SELECTION = Literal["only", "newest"] | int

FILE_TYPES = {
    "document": {"pdf", "docx", "odt", "rtf", "txt", "md"},
    "spreadsheet": {"xlsx", "ods", "csv", "tsv"},
    "presentation": {"pptx", "odp"},
    "image": {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff"},
    "audio": {"mp3", "wav", "flac", "m4a", "ogg"},
    "video": {"mp4", "mkv", "mov", "avi", "webm"},
    "code": {"py", "js", "ts", "java", "cpp", "cs", "rs", "go", "html", "css", "sql"},
    "archive": {"zip", "7z", "tar", "gz", "rar"},
}
OPENABLE_SUFFIXES = frozenset().union(*(kinds for name, kinds in FILE_TYPES.items()
                                        if name not in {"code", "archive"}))
_PROTECTED_NAMES = {
    "appdata", "windows", "program files", "program files (x86)", "programdata",
    "system volume information", "$recycle.bin", "recovery", "node_modules",
}
_CREDENTIAL_NAME = re.compile(
    r"(?:^|[ ._-])(?:credentials?|passwords?|secrets?|tokens?|(?:private|access|api)[ _-]?keys?)(?:$|[ ._-])|^id_(?:rsa|dsa|ecdsa|ed25519)",
    re.I,
)
_PROTECTED_SUFFIXES = {".key", ".pem", ".pfx", ".p12", ".kdbx", ".ppk", ".ovpn", ".lnk", ".url"}
_PLACES = {
    "desktop": ("desktop", "डेस्कटॉप"),
    "downloads": ("downloads", "download", "डाउनलोड", "डाउनलोड्स"),
    "documents": ("documents", "डॉक्यूमेंट्स", "दस्तावेज़", "दस्तावेज"),
    "pictures": ("pictures", "photos", "तस्वीरें", "फ़ोटो", "फोटो"),
    "videos": ("videos", "वीडियो"),
    "music": ("music", "संगीत", "गाने"),
}


class FileArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PageArguments(FileArguments):
    limit: int = Field(default=10, ge=1, le=PAGE_LIMIT)
    offset: int = Field(default=0, ge=0, le=MAX_OFFSET)
    next_page: bool = Field(default=False, description="Continue the same recent local search. Supply no other arguments.")


class SearchArguments(PageArguments):
    location: str = Field(default="personal", max_length=260, description="Known folder, personal, or an absolute local directory supplied by the user.")
    query: str | None = Field(default=None, min_length=1, max_length=120)
    scope_folder: str | None = Field(default=None, min_length=1, max_length=100,
                                    description="Literal name of an enclosing folder the user named.")
    depth: int = Field(default=5, ge=0, le=8)
    order: Literal["relevance", "newest", "name"] = "relevance"
    modified_after: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="Inclusive local date, YYYY-MM-DD.")
    modified_before: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="Exclusive local date, YYYY-MM-DD.")

    @model_validator(mode="after")
    def dates(self):
        after = date.fromisoformat(self.modified_after) if self.modified_after else None
        before = date.fromisoformat(self.modified_before) if self.modified_before else None
        if after is not None and before is not None and after >= before:
            raise ValueError("The modification date range is empty.")
        return self


def spoken_folder_key(name: str) -> str:
    """Compare a spoken folder name without changing its real filesystem spelling."""
    return re.sub(r"[ _-]+", "", unicodedata.normalize("NFKC", name).casefold())


class FolderSearchArguments(SearchArguments):
    exact_name: bool = Field(default=False, description="Match the whole folder name, allowing spoken spaces, underscores and hyphens.")

    @model_validator(mode="after")
    def exact_requires_query(self):
        if self.exact_name and (not self.query or not spoken_folder_key(self.query)):
            raise ValueError("A whole folder name is required.")
        return self


class FileSearchArguments(SearchArguments):
    extensions: list[str] = Field(default_factory=list, max_length=8, description="File suffixes such as pdf or java, without a dot.")
    file_type: Literal["document", "spreadsheet", "presentation", "image", "audio", "video", "code", "archive"] | None = None
    min_bytes: int | None = Field(default=None, ge=0)
    max_bytes: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def file_filters(self):
        if any(not re.fullmatch(r"\.?[a-zA-Z0-9]{1,12}", extension) for extension in self.extensions):
            raise ValueError("Invalid extension.")
        if self.min_bytes is not None and self.max_bytes is not None and self.min_bytes > self.max_bytes:
            raise ValueError("Invalid size range.")
        return self


class ItemArguments(FileArguments):
    selection: _SELECTION = Field(default="only", description="Use only for a unique target, newest when explicitly requested, or the user's one-based result number.")
    item_id: SkipJsonSchema[str | None] = Field(default=None, pattern=r"^fs_[0-9a-f]{32}$")

    @model_validator(mode="after")
    def selection_range(self):
        if type(self.selection) is int and not 1 <= self.selection <= PAGE_LIMIT:
            raise ValueError("Result number is out of range.")
        return self


class FolderArguments(ItemArguments):
    location: str | None = Field(default=None, max_length=260, description="Known folder or absolute local directory from the user. For list_directory, drives lists available local drives. Otherwise select a recent folder result.")


class ListArguments(FolderArguments, PageArguments):
    kind: Literal["file", "folder", "all"] = "all"


@dataclass(frozen=True)
class FileItem:
    path: Path
    scope: Path
    label: str
    metadata: os.stat_result
    folder: bool

    @property
    def identity(self) -> tuple[int, int, int]:
        return _identity(self.metadata)


def _identity(metadata: os.stat_result) -> tuple[int, int, int]:
    return metadata.st_dev, metadata.st_ino, getattr(metadata, "st_birthtime_ns", 0)


def _safe_label(value: str) -> str:
    return "".join(char if not unicodedata.category(char).startswith("C") else "\ufffd" for char in value)


def _private_name(name: str) -> bool:
    return (name.startswith((".", "$")) or name.casefold() in _PROTECTED_NAMES
            or Path(name).suffix.casefold() in _PROTECTED_SUFFIXES or bool(_CREDENTIAL_NAME.search(name))
            or bool(re.search(r"\.\{[0-9a-f-]{36}\}$", name, re.I)))


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _parse_path(value: str) -> PureWindowsPath:
    path = PureWindowsPath(value)
    if not re.fullmatch(r"[a-zA-Z]:", path.drive) or not path.is_absolute():
        raise ValueError("Supply an absolute path on a local drive.")
    if any(part in {".", ".."} or part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
           or re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", part, re.I)
           for part in re.split(r"[\\/]", value[3:]) if part):
        raise ValueError("Supply a canonical local directory path.")
    return path


def _path_in_request(value: str, text: str) -> bool:
    # Keep the literal path spelling. A parent prefix inside a longer path is not consent.
    normalized = text.replace("/", "\\").casefold()
    literal = value.replace("/", "\\").casefold()
    if re.fullmatch(r"[a-z]:\\", literal):
        return bool(re.search(r"(?<![\w\\])" + re.escape(literal[:2]) + r"(?:\\(?=$|[\s\"'.,!?])|(?![\w\\]))", normalized))
    if any(f"{quote}{literal}{quote}" in normalized for quote in ('"', "'")):
        return True
    return any(
        normalized[max(0, match.start() - 1):match.start()] not in {"\\", ":"}
        and not normalized[match.end():].strip()
        for match in re.finditer(re.escape(literal), normalized)
    )


def _place_in_request(location: str, text: str) -> bool:
    return any(re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", text, re.I)
               for label in _PLACES.get(location, ()))


def folder_scope_authorized(scope: str | None, text: str) -> bool:
    if scope is None:
        return True
    if scope != scope.strip() or re.search(r"[\\/]", scope) or _private_name(scope):
        return False
    try:
        _parse_path("C:\\" + scope)
    except ValueError:
        return False
    return bool(re.search(r"(?<!\w)" + re.escape(scope) + r"(?!\w)", text, re.I))


def location_authorized(location: str | None, text: str, *, single: bool, allow_drives: bool = False) -> bool:
    if location is None:
        return True
    if location == "personal":
        return not single
    if location == "drives":
        return allow_drives and bool(re.search(r"\b(?:drives?|volumes?)\b|\u0921\u094d\u0930\u093e\u0907\u0935", text, re.I))
    if location in _PLACES:
        return _place_in_request(location, text)
    try:
        path = _parse_path(location)
    except ValueError:
        return False
    return not any(_private_name(part) for part in path.parts[1:]) and _path_in_request(location, text)


class FileDiscovery:
    def __init__(self, entries: int, seconds: float) -> None:
        self.entries = entries
        self.seconds = seconds
        self.observed = False
        self.management_observed = False
        self._items: dict[str, tuple[float, FileItem]] = {}

    @staticmethod
    def _windows() -> None:
        if os.name != "nt":
            raise ToolUnsupported("File discovery requires Windows.")

    def _roots(self, location: str) -> list[tuple[str, Path]]:
        self._windows()
        if location == "personal" or location in native.KNOWN_FOLDERS:
            known = native.known_folders()
            roots = list(known.items()) if location == "personal" else [(location, known[location])] if location in known else []
        else:
            try:
                path = Path(_parse_path(location))
            except ValueError:
                raise ToolActionError("Choose a known folder or an absolute local directory.", status="invalid_parameters") from None
            roots = [(path.name or path.drive, path)]
        drives = native.local_drives()
        valid = [(label, path) for label, path in roots if path.anchor.upper() in drives and self._permitted(path)]
        if not valid:
            raise ToolUnsupported("No accessible local folder matches that location.")
        return valid

    @staticmethod
    def _permitted(path: Path) -> bool:
        if any(_private_name(component) for component in path.parts[1:]):
            return False
        protected = (os.environ.get(name) for name in ("SystemRoot", "ProgramData", "ProgramFiles", "APPDATA", "LOCALAPPDATA"))
        return not any(value and _inside(path, Path(value)) for value in protected)

    def _remember(self, item: FileItem) -> str:
        now = monotonic()
        self._items = {key: cached for key, cached in self._items.items() if cached[0] > now}
        # Reuse identifiers for the same observed target so duplicate opens are suppressed.
        for key, (_, existing) in self._items.items():
            if existing.path == item.path and existing.identity == item.identity:
                self._items[key] = now + RESULT_LIFETIME, item
                return key
        if len(self._items) >= 256:
            del self._items[next(iter(self._items))]
        identifier = "fs_" + uuid4().hex
        self._items[identifier] = now + RESULT_LIFETIME, item
        return identifier

    def _lookup(self, item_id: str | None) -> FileItem:
        cached = self._items.get(item_id) if item_id else None
        if cached is None or cached[0] <= monotonic():
            raise ToolActionError("That result expired. Search again.", status="invalid_parameters")
        return cached[1]

    @staticmethod
    def _visible(metadata: os.stat_result) -> bool:
        return not getattr(metadata, "st_file_attributes", 0) & (native.REPARSE | native.HIDDEN_OR_SYSTEM)

    def _pin_result(self, item: FileItem) -> FileItem | None:
        # Windows DirEntry.stat leaves file IDs unset. Resolve IDs only for
        # the visible page and the candidate used by the newest selector.
        try:
            with native.pinned_path(item.path) as metadata:
                observed = item.metadata
                if (not self._visible(metadata) or not metadata.st_ino
                        or stat.S_IFMT(metadata.st_mode) != stat.S_IFMT(observed.st_mode)
                        or getattr(metadata, "st_birthtime_ns", None) != getattr(observed, "st_birthtime_ns", None)
                        or (not item.folder and (metadata.st_size != observed.st_size
                                                or metadata.st_mtime_ns != observed.st_mtime_ns))):
                    return None
                return replace(item, metadata=metadata)
        except OSError:
            return None

    def _revalidate(self, item: FileItem, metadata: os.stat_result) -> None:
        if (not self._permitted(item.path) or not _inside(item.path, item.scope)
                or not self._visible(metadata) or _identity(metadata) != item.identity
                or (not stat.S_ISDIR(metadata.st_mode) if item.folder else not stat.S_ISREG(metadata.st_mode))):
            raise ToolActionError("That result changed or is no longer available. Search again.", status="invalid_parameters")

    @staticmethod
    def _modified_timestamp(metadata: os.stat_result) -> str | None:
        try:
            return datetime.fromtimestamp(metadata.st_mtime).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None

    @staticmethod
    def _public(item: FileItem, identifier: str | None = None) -> dict:
        return {
            "item_id": identifier,
            "name": _safe_label(item.path.name or item.path.drive),
            "location": _safe_label(item.label),
            "relative_path": _safe_label(str(item.path.relative_to(item.scope))),
            "kind": "folder" if item.folder else "file",
            "size_bytes": None if item.folder else item.metadata.st_size,
            "modified": FileDiscovery._modified_timestamp(item.metadata),
        }

    def _walk(self, roots: list[tuple[str, Path]], depth: int, state: dict) -> Iterator[FileItem]:
        deadline = monotonic() + self.seconds
        stack = [(label, root, root, 0) for label, root in reversed(roots)]
        seen: set[Path] = set()
        while stack:
            check_tool_cancellation()
            label, root, directory, level = stack.pop()
            if directory in seen:
                continue
            seen.add(directory)
            try:
                with native.pinned_path(directory) as metadata:
                    if not self._visible(metadata) or not stat.S_ISDIR(metadata.st_mode):
                        state["skipped"] += 1
                        continue
                    with os.scandir(directory) as stream:
                        state["visited"] += 1
                        for entry in stream:
                            check_tool_cancellation()
                            if state["entries"] >= self.entries or monotonic() >= deadline:
                                state["limited"] = True
                                return
                            state["entries"] += 1
                            if _private_name(entry.name):
                                continue
                            path = Path(entry.path)
                            try:
                                metadata = entry.stat(follow_symlinks=False)
                            except OSError:
                                state["skipped"] += 1
                                continue
                            if not self._visible(metadata) or not self._permitted(path):
                                continue
                            folder = stat.S_ISDIR(metadata.st_mode)
                            if folder and level < depth:
                                stack.append((label, root, path, level + 1))
                            if folder or stat.S_ISREG(metadata.st_mode):
                                yield FileItem(path, root, label, metadata, folder)
            except OSError:
                state["skipped"] += 1
            if stack and (state["entries"] >= self.entries or monotonic() >= deadline):
                state["limited"] = True
                return

    def _page(self, roots: list[tuple[str, Path]], *, limit: int, offset: int, depth: int, order: str,
              query: str | None = None, folders: bool | None = None, extensions=(), file_type=None,
              min_bytes=None, max_bytes=None, modified_after=None, modified_before=None, exact_folder_name=False, exact_name=False) -> dict:
        after = date.fromisoformat(modified_after) if modified_after else None
        before = date.fromisoformat(modified_before) if modified_before else None
        suffixes = {suffix.casefold().lstrip(".") for suffix in extensions}
        terms = unicodedata.normalize("NFKC", query or "").casefold().split()
        state = {"entries": 0, "visited": 0, "skipped": 0, "limited": False}
        matches = 0
        newest: FileItem | None = None
        tied_newest = False

        def ranked():
            nonlocal matches, newest, tied_newest
            matched_paths: set[Path] = set()
            for item in self._walk(roots, depth, state):
                if item.path in matched_paths or (folders is not None and item.folder != folders):
                    continue
                name = unicodedata.normalize("NFKC", item.path.name).casefold()
                stem = unicodedata.normalize("NFKC", item.path.stem).casefold()
                if exact_folder_name and name != unicodedata.normalize("NFKC", query or "").casefold():
                    continue
                if exact_name:
                    if spoken_folder_key(name) != spoken_folder_key(query or ""):
                        continue
                elif not all(term in name for term in terms):
                    continue
                suffix = item.path.suffix.casefold().lstrip(".")
                if (suffixes and suffix not in suffixes) or (file_type and suffix not in FILE_TYPES[file_type]):
                    continue
                metadata = item.metadata
                if (min_bytes is not None and metadata.st_size < min_bytes) or (max_bytes is not None and metadata.st_size > max_bytes):
                    continue
                try:
                    modified = datetime.fromtimestamp(metadata.st_mtime).date()
                except (OverflowError, OSError, ValueError):
                    modified = None
                if modified is None and (after is not None or before is not None):
                    state["skipped"] += 1
                    continue
                if (after is not None and modified < after) or (before is not None and modified >= before):
                    continue
                matched_paths.add(item.path)
                matches += 1
                if newest is None or metadata.st_mtime_ns > newest.metadata.st_mtime_ns:
                    newest, tied_newest = item, False
                elif metadata.st_mtime_ns == newest.metadata.st_mtime_ns:
                    tied_newest = True
                query_text = " ".join(terms)
                relevance = 0 if query_text in (name, stem) else 1 if name.startswith(query_text) else 2
                if order == "newest":
                    key = (-metadata.st_mtime_ns, name)
                elif order == "name":
                    key = (name,)
                else:
                    key = (relevance, len(item.path.relative_to(item.scope).parts), -metadata.st_mtime_ns, name)
                yield (*key, str(item.path).casefold()), item

        ranked_items = heapq.nsmallest(offset + limit, ranked(), key=lambda row: row[0])
        if not state["visited"]:
            raise ToolUnsupported("The selected directories could not be read.")
        self.observed = True
        rows = []
        pinned_ids = {}
        incomplete = bool(state["limited"] or state["skipped"])
        for _, item in ranked_items[offset:]:
            check_tool_cancellation()
            pinned = self._pin_result(item)
            if pinned is None:
                incomplete = True
                continue
            identifier = self._remember(pinned)
            pinned_ids[item.path] = identifier
            rows.append(self._public(pinned, identifier))
        newest_id = None
        if newest is not None and not tied_newest and not incomplete:
            check_tool_cancellation()
            newest_id = pinned_ids.get(newest.path)
            if newest_id is None:
                pinned = self._pin_result(newest)
                if pinned is None:
                    incomplete = True
                else:
                    newest_id = self._remember(pinned)
        return {
            "items": rows, "count": matches, "incomplete": incomplete,
            "next_offset": offset + limit if matches > offset + limit and offset + limit <= MAX_OFFSET else None,
            "newest_id": newest_id,
            "newest_kind": ("folder" if newest.folder else "file") if newest is not None else None,
        }

    def search(self, name: str, *, location, next_page, scope_folder=None, **filters):
        if next_page:
            raise ToolActionError("No local continuation was provided.", status="invalid_parameters")
        if name == "get_recent_files":
            filters["order"] = "newest"
            if filters["modified_after"] is None and filters["modified_before"] is None:
                filters["modified_after"] = (date.today() - timedelta(days=14)).isoformat()
        roots = self._roots(location)
        if scope_folder is None:
            return self._page(roots, folders=name == "search_folders", **filters)
        page = self._page(roots, folders=True, query=scope_folder, depth=5, order="relevance", limit=PAGE_LIMIT,
                          offset=0, exact_folder_name=True)
        if page["incomplete"] or page["count"] != 1 or len(page["items"]) != 1:
            raise ToolActionError("Which enclosing folder should I use? Give its full path.",
                                  status="invalid_parameters")
        scope = self._lookup(page["items"][0]["item_id"])
        try:
            with native.pinned_path(scope.path) as metadata:
                self._revalidate(scope, metadata)
                return self._page([(scope.path.name, scope.path)], folders=name == "search_folders", **filters)
        except OSError:
            raise ToolUnsupported("The enclosing folder is no longer accessible.") from None

    def list_directory(self, *, location, selection, item_id, limit, offset, next_page, kind):
        if next_page:
            raise ToolActionError("No local continuation was provided.", status="invalid_parameters")
        if location == "drives":
            return self.list_drives(limit, offset)
        folders = None if kind == "all" else kind == "folder"
        if location is None:
            item = self._lookup(item_id)
            if not item.folder:
                raise ToolActionError("Choose a folder to list.", status="invalid_parameters")
            try:
                with native.pinned_path(item.path) as metadata:
                    self._revalidate(item, metadata)
                    return self._page([(item.path.name, item.path)], limit=limit, offset=offset, depth=0, order="name", folders=folders)
            except OSError:
                raise ToolUnsupported("That folder is no longer accessible.") from None
        return self._page(self._roots(location), limit=limit, offset=offset, depth=0, order="name", folders=folders)

    def list_drives(self, limit: int, offset: int) -> dict:
        self._windows()
        drives = sorted(native.local_drives())
        rows = []
        for drive in drives[offset:offset + limit]:
            check_tool_cancellation()
            try:
                path = Path(drive)
                with native.pinned_path(path) as metadata:
                    item = FileItem(path, path, drive, metadata, True)
                    rows.append(self._public(item, self._remember(item)))
            except OSError:
                continue
        self.observed = self.observed or bool(rows)
        return {"items": rows, "count": len(drives), "incomplete": len(rows) != len(drives[offset:offset + limit]),
                "next_offset": offset + limit if len(drives) > offset + limit else None,
                "newest_id": None, "newest_kind": None}

    def info(self, *, selection, item_id):
        item = self._lookup(item_id)
        try:
            with native.pinned_path(item.path) as metadata:
                self._revalidate(item, metadata)
                self.observed = True
                return {"item": self._public(FileItem(item.path, item.scope, item.label, metadata, item.folder))}
        except OSError:
            raise ToolUnsupported("That result is no longer accessible.") from None

    def open(self, name: str, *, item_id, selection, location=None):
        folder = name == "open_folder"
        item = self._lookup(item_id) if location is None else None
        if item is None:
            label, path = self._roots(location)[0]
        else:
            path = item.path
            if item.folder != folder:
                raise ToolActionError("Choose a matching file or folder result.", status="invalid_parameters")
        if not folder and path.suffix.lstrip(".").casefold() not in OPENABLE_SUFFIXES:
            raise ToolActionError("This file type is outside the document and media opening allowlist.", status="invalid_parameters")
        try:
            with native.pinned_path(path) as metadata:
                if item is not None:
                    self._revalidate(item, metadata)
                elif not stat.S_ISDIR(metadata.st_mode) or not self._visible(metadata):
                    raise ToolUnsupported("The requested folder is unavailable.")
                if not folder:
                    if metadata.st_nlink > 1:
                        raise ToolActionError("Files with multiple hard links are outside the opening scope.", status="invalid_parameters")
                    with path.open("rb") as stream:
                        signature = stream.read(4)
                    if signature.startswith((b"MZ", b"#!", b"\x7fELF", b"PK\x03\x04")) and (
                        signature != b"PK\x03\x04" or path.suffix.casefold() not in {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}
                    ):
                        raise ToolActionError("The file signature does not match an eligible document or media file.",
                                              status="invalid_parameters")
                check_tool_cancellation()
                claim_tool_identity("filesystem_open", str(_identity(metadata)))
                native.shell_open(path, folder)
        except OSError:
            raise ToolActionError("Windows could not accept the opening request.", status="failed") from None
        raise ToolActionError("Windows accepted the opening request. Opening could not be verified.",
                              status="unverified")

    def permission(self, name: str, args: BaseModel, text: str, semantic: bool):
        location = getattr(args, "location", None)
        item_id = getattr(args, "item_id", None)
        if getattr(args, "exact_name", False) and not folder_scope_authorized(getattr(args, "query", None), text):
            return PermissionLevel.BLOCKED, None
        if not folder_scope_authorized(getattr(args, "scope_folder", None), text):
            return PermissionLevel.BLOCKED, None
        if location is not None and item_id is not None:
            return PermissionLevel.BLOCKED, None
        if not location_authorized(location, text, single=name in {"list_directory", "open_folder"},
                                   allow_drives=name == "list_directory"):
            return PermissionLevel.BLOCKED, None
        if name in FILE_OPENS:
            if not semantic or (item_id is None and location is None):
                return PermissionLevel.BLOCKED, None
            return PermissionLevel.LOW_RISK, None
        if name in {"get_file_info", "list_directory"} and not (location or item_id):
            return PermissionLevel.BLOCKED, None
        return PermissionLevel.READ_ONLY, None


def register_file_tools(registry, entries: int, seconds: float) -> FileDiscovery:
    service = FileDiscovery(entries, seconds)
    for name, schema, handler, description in (
        ("search_files", FileSearchArguments, partial(service.search, "search_files"), "Search file names and metadata in bounded local folders."),
        ("search_folders", FolderSearchArguments, partial(service.search, "search_folders"), "Search folder names in bounded local folders."),
        ("list_directory", ListArguments, service.list_directory, "List one known or user-named local directory, or select a recent folder result."),
        ("get_file_info", ItemArguments, service.info, "Read metadata for a result selected by the user from a recent local search."),
        ("get_recent_files", FileSearchArguments, partial(service.search, "get_recent_files"), "Find recently modified local files, newest first."),
        ("open_file", ItemArguments, partial(service.open, "open_file"), "Ask Windows to open a safe document or media file selected from local results."),
        ("open_folder", FolderArguments, partial(service.open, "open_folder"), "Ask Explorer to show a named local directory or selected folder result."),
    ):
        registry.tool(
            name, description, schema, category="filesystem", capabilities=frozenset({"file_discovery"}),
            permission=PermissionLevel.LOW_RISK if name in FILE_OPENS else PermissionLevel.READ_ONLY,
            request_permission=partial(service.permission, name),
            requires_request_evidence=True,
        )(handler)
    return service
