"""Confirmed and bounded mutations for validated filesystem results."""

from __future__ import annotations

import os
import re
import stat
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from neon.desktop.filesystem import native as native
from neon.desktop.filesystem.discovery import (
    CREATES, FileArguments, FileDiscovery, FileItem, _identity, _inside, _parse_path, _private_name,
    _safe_label, location_authorized,
)
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolExecutionCancelled, check_tool_cancellation, claim_tool_identity

MAX_SELECTION = 8
MAX_TREE_ENTRIES = 1000
MAX_COPY_BYTES = 256 * 1024 * 1024
_TEMP_PREFIX = ".neon-copy-"


def _invalid(message: str) -> ToolActionError:
    return ToolActionError(message, status="invalid_parameters")


def _name(value: str) -> str:
    if not value or value != value.strip() or re.search(r"[\\/]", value) or _private_name(value):
        raise ValueError("Use one safe file or folder name.")
    _parse_path("C:\\" + value)
    return value


def _mentioned(text: str, value: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w|\.\w)", text, re.I))


def destination_authorized(location: str | None, folder_name: str | None, text: str) -> bool:
    if folder_name and not _mentioned(text, folder_name):
        return False
    if location in (None, "personal"):
        return bool(folder_name)
    return location_authorized(location, text, single=True)


def change_arguments_authorized(arguments, text: str) -> bool:
    name = arguments.get("new_name") or arguments.get("name")
    if name and not _mentioned(text, name):
        return False
    if "location" in arguments or "folder_name" in arguments or "name" in arguments:
        if not destination_authorized(arguments.get("location"), arguments.get("folder_name"), text):
            return False
    return not arguments.get("overwrite") or bool(re.search(
        r"\b(?:overwrite|replace|badal)\b|\u092c\u0926\u0932|\u0913\u0935\u0930\u0930\u093e\u0907\u091f", text, re.I
    ))


class Destination(FileArguments):
    location: str | None = Field(default=None, max_length=260, description="Known folder or user's literal absolute destination directory.")
    folder_name: str | None = Field(default=None, max_length=100, description="Exact existing destination folder name from the user, if locating it by name.")

    @model_validator(mode="after")
    def destination(self):
        if self.folder_name is not None:
            _name(self.folder_name)
        if self.location in (None, "personal") and not self.folder_name:
            raise ValueError("A destination directory is required.")
        return self


class CreateArguments(Destination):
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def entry_name(self):
        _name(self.name)
        return self


class SourceArguments(FileArguments):
    selection: Literal["only", "newest", "all"] | int = "only"
    selections: list[int] = Field(default_factory=list, max_length=MAX_SELECTION,
                                  description="Explicit one-based result numbers. Otherwise use selection.")
    source_kind: Literal["file", "folder"] | None = Field(
        default=None, description="Specify when the user explicitly names a file or folder as the source type.",
    )
    item_ids: SkipJsonSchema[list[str]] = Field(default_factory=list, max_length=MAX_SELECTION)

    @model_validator(mode="after")
    def selectors(self):
        numbers = self.selections if self.selections else [self.selection] if type(self.selection) is int else []
        if (len(numbers) != len(set(numbers)) or any(not 1 <= number <= 20 for number in numbers)
                or self.selections and self.selection != "only"):
            raise ValueError("Use distinct result numbers.")
        if (len(set(self.item_ids)) != len(self.item_ids)
                or any(not re.fullmatch(r"fs_[0-9a-f]{32}", identifier) for identifier in self.item_ids)):
            raise ValueError("Invalid local identifiers.")
        return self


class TransferArguments(SourceArguments, Destination):
    pass


class CopyArguments(TransferArguments):
    overwrite: bool = Field(default=False, description="Set only if the user explicitly requested a file replacement. Requires typed confirmation.")


class RenameArguments(SourceArguments):
    new_name: str = Field(min_length=1, max_length=120, description="The complete requested new name including any extension.")

    @model_validator(mode="after")
    def target_name(self):
        _name(self.new_name)
        return self


def _snapshot(metadata: os.stat_result) -> tuple:
    return _identity(metadata), metadata.st_size, metadata.st_mtime_ns, stat.S_IFMT(metadata.st_mode)


@dataclass(frozen=True)
class Change:
    source: FileItem | None
    source_snapshot: tuple | None
    destination: Path | None
    destination_snapshot: tuple | None
    parent_snapshot: tuple | None
    tree: tuple[tuple[Path, tuple], ...]


class FileManagement:
    def __init__(self, discovery: FileDiscovery) -> None:
        self.discovery = discovery
        self._approved: ContextVar[tuple[Change, ...]] = ContextVar("prepared_file_changes", default=())

    def _folder(self, location: str | None, folder_name: str | None) -> Path:
        roots = self.discovery._roots(location or "personal")
        if folder_name:
            page = self.discovery._page(roots, query=folder_name, folders=True, depth=5,
                                        order="relevance", limit=20, offset=0)
            exact = [item for item in page["items"] if item["name"].casefold() == folder_name.casefold()]
            if page["incomplete"] or page["next_offset"] is not None or len(exact) != 1:
                raise _invalid("Choose a unique existing destination folder.")
            root = self.discovery._lookup(exact[0]["item_id"]).path
        else:
            root = roots[0][1]
        if root == Path(root.anchor):
            raise _invalid("Choose a directory below the drive root.")
        return root

    def _safe_metadata(self, metadata: os.stat_result) -> bool:
        return (self.discovery._visible(metadata) and bool(metadata.st_ino)
                and (stat.S_ISDIR(metadata.st_mode) or stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1))

    def _prepare(self, tool: str, args: dict) -> tuple[Change, ...]:
        destination = self._folder(args.get("location"), args.get("folder_name")) if tool in CREATES | {"copy_item", "move_item"} else None
        sources = [self.discovery._lookup(identifier) for identifier in args.get("item_ids", ())]
        if tool in CREATES:
            sources = [None]
        if not sources or tool == "rename_item" and len(sources) != 1:
            raise _invalid("Select an unambiguous source from local search results.")
        changes = []
        targets: set[Path] = set()
        for source in sources:
            current = None
            tree = ()
            if source is not None:
                kind = args.get("source_kind")
                if kind is not None and source.folder != (kind == "folder"):
                    raise _invalid("The selected item is a different type than requested.")
                if source.path == source.scope or source.path == Path(source.path.anchor):
                    raise _invalid("The discovery root itself is outside the mutation scope.")
                with native.pinned_path(source.path) as metadata:
                    self.discovery._revalidate(source, metadata)
                    if not self._safe_metadata(metadata):
                        raise _invalid("The source is protected or has multiple hard links.")
                    current = _snapshot(metadata)
                tree = self._tree(source.path)
            target = None
            old = None
            parent = None
            if tool != "delete_item":
                if tool in CREATES:
                    target = destination / args["name"]
                elif tool == "rename_item":
                    target = source.path.with_name(args["new_name"])
                else:
                    target = destination / source.path.name
                if not self.discovery._permitted(target) or target in targets:
                    raise _invalid("A destination is protected or occurs more than once.")
                if source is not None:
                    if _inside(target, source.path):
                        raise _invalid("The destination overlaps the source.")
                    if tool == "move_item" and target.anchor.casefold() != source.path.anchor.casefold():
                        raise _invalid("Moves are supported only within the same volume.")
                with native.pinned_path(target.parent) as metadata:
                    if not self._safe_metadata(metadata) or not stat.S_ISDIR(metadata.st_mode):
                        raise _invalid("The destination directory is unavailable.")
                    parent = _identity(metadata)
                    try:
                        target.lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        if tool != "copy_item" or not args.get("overwrite") or source.folder:
                            raise _invalid("A destination already exists. No existing item was replaced.")
                        with native.pinned_path(target) as existing:
                            if not self._safe_metadata(existing) or not stat.S_ISREG(existing.st_mode):
                                raise _invalid("Only a verified ordinary file can be replaced.")
                            old = _snapshot(existing)
                targets.add(target)
            changes.append(Change(source, current, target, old, parent, tree))
        source_paths = [change.source.path for change in changes if change.source is not None]
        if any(a != b and _inside(a, b) for a in source_paths for b in source_paths):
            raise _invalid("Select sources that do not contain one another.")
        if any(target in source_paths for target in targets):
            raise _invalid("A destination overlaps another selected source.")
        return tuple(changes)

    @staticmethod
    def _preview(tool: str, changes: tuple[Change, ...]) -> str:
        rows = []
        for change in changes:
            source = _safe_label(str(change.source.path)) if change.source else ""
            target = _safe_label(str(change.destination)) if change.destination else ""
            if tool == "delete_item":
                rows.append(f"Recycle {source}")
            elif change.destination_snapshot is not None:
                rows.append(f"Copy {source} over {target} and retain a backup of the existing file.")
            else:
                rows.append(f"{tool.split('_')[0].capitalize()} {source} to {target}")
        return "\n".join(rows)

    def permission(self, tool, arguments, text, semantic):
        self._approved.set(())
        args = arguments.model_dump(exclude_none=True)
        if not semantic or not change_arguments_authorized(args, text):
            return PermissionLevel.BLOCKED, None
        try:
            changes = self._prepare(tool, args)
        except OSError:
            raise _invalid("A source or destination is unavailable or inaccessible.") from None
        self._approved.set(changes)
        sensitive = tool in {"rename_item", "move_item", "delete_item"} or any(
            change.destination_snapshot is not None for change in changes
        )
        return (PermissionLevel.CONFIRM, self._preview(tool, changes)) if sensitive else (PermissionLevel.LOW_RISK, None)

    def confirmation(self, tool, arguments):
        changes = self._approved.get()
        return self._preview(tool, changes) if changes else None

    def _tree(self, root: Path) -> tuple[tuple[Path, tuple], ...]:
        entries = []
        stack = [root]
        deadline = monotonic() + 5
        while stack:
            check_tool_cancellation()
            if len(entries) + len(stack) > MAX_TREE_ENTRIES or monotonic() >= deadline:
                raise _invalid("The folder exceeds the bounded operation limit.")
            path = stack.pop()
            if not self.discovery._permitted(path):
                raise _invalid("The folder contains a protected entry.")
            with native.pinned_path(path) as metadata:
                if not self._safe_metadata(metadata):
                    raise _invalid("The folder contains an unsupported or protected entry.")
                entries.append((path.relative_to(root), _snapshot(metadata)))
                if stat.S_ISDIR(metadata.st_mode):
                    with os.scandir(path) as stream:
                        for entry in stream:
                            check_tool_cancellation()
                            if len(entries) + len(stack) >= MAX_TREE_ENTRIES or monotonic() >= deadline:
                                raise _invalid("The folder exceeds the bounded operation limit.")
                            stack.append(Path(entry.path))
        return tuple(sorted(entries))

    @staticmethod
    def _assert_snapshot(metadata, expected):
        if _snapshot(metadata) != expected:
            raise _invalid("An item changed after preview. Review and request the operation again.")

    def _rename(self, source: Path, target: Path, expected: tuple, *, cancellable: bool = True) -> None:
        with native.pinned_path(source, access=0x10080, include_handle=True) as (metadata, handle):
            self._assert_snapshot(metadata, expected)
            if cancellable:
                check_tool_cancellation()
            native.rename_handle(handle, target)
        try:
            with native.pinned_path(target) as metadata:
                verified = _identity(metadata) == expected[0]
        except OSError:
            verified = False
        if not verified:
            raise ToolActionError("The move was issued, but the destination identity could not be verified.", status="unverified")

    def _copy(self, change: Change, tree) -> str | None:
        source, destination = change.source.path, change.destination
        if sum(snapshot[1] for _, snapshot in tree if snapshot[3] == stat.S_IFREG) > MAX_COPY_BYTES:
            raise _invalid("The selected item exceeds the copy size limit.")
        with TemporaryDirectory(prefix=_TEMP_PREFIX, dir=destination.parent) as temporary:
            staging = Path(temporary) / "payload"
            for relative, expected in tree:
                check_tool_cancellation()
                target = staging / relative
                with native.pinned_path(source / relative) as metadata:
                    self._assert_snapshot(metadata, expected)
                    if stat.S_ISDIR(metadata.st_mode):
                        target.mkdir()
                    else:
                        remaining = metadata.st_size
                        with (source / relative).open("rb") as stream, target.open("xb") as output:
                            while remaining:
                                check_tool_cancellation()
                                data = stream.read(min(1024 * 1024, remaining))
                                if not data:
                                    raise OSError("Source became shorter during copy.")
                                output.write(data)
                                remaining -= len(data)
                        if target.stat().st_size != metadata.st_size:
                            raise OSError("Copied size did not verify.")
            if self._tree(source) != tree:
                raise _invalid("The source changed during copying.")
            backup = None
            try:
                if change.destination_snapshot is not None:
                    backup = destination.with_name(f"NEON backup {uuid4().hex[:12]} - {destination.name}"[:230])
                    self._rename(destination, backup, change.destination_snapshot)
                self._rename(staging, destination, _snapshot(staging.lstat()), cancellable=backup is None)
            except (OSError, ToolActionError) as exc:
                if backup is not None and os.path.lexists(backup):
                    raise ToolActionError(
                        "Replacement could not be verified. The original file was retained as "
                        + _safe_label(backup.name) + ".", status="unverified",
                    ) from exc
                raise
            return _safe_label(backup.name) if backup is not None else None

    def _apply(self, tool: str, change: Change) -> tuple[dict, str | None]:
        source, target = change.source, change.destination
        if source is not None:
            tree = self._tree(source.path)
            root_snapshot = next(snapshot for path, snapshot in tree if path == Path("."))
            if root_snapshot != change.source_snapshot or tree != change.tree:
                raise _invalid("The source changed after preview.")
            identity = str(source.identity)
        else:
            tree = ()
            identity = str(target).casefold()
        claim_tool_identity(tool, identity + "|" + str(target).casefold())
        if tool == "delete_item":
            with native.pinned_path(source.path, sharing=5) as metadata:
                self._assert_snapshot(metadata, change.source_snapshot)
                check_tool_cancellation()
                native.recycle(source.path)
            try:
                source.path.lstat()
            except FileNotFoundError:
                return {"name": _safe_label(source.path.name)}, None
            except OSError:
                raise ToolActionError("Windows reported completion, but the original location could not be checked.",
                                      status="unverified") from None
            raise ToolActionError("Windows reported completion, but the original location is still occupied.",
                                  status="unverified")

        backup = None
        with native.pinned_path(target.parent) as parent:
            if _identity(parent) != change.parent_snapshot:
                raise _invalid("The destination directory changed after preview.")
            check_tool_cancellation()
            created_file = None
            if tool == "create_folder":
                target.mkdir()
            elif tool == "create_file":
                with target.open("xb") as stream:
                    created_file = _identity(os.fstat(stream.fileno()))
            elif tool == "copy_item":
                backup = self._copy(change, tree)
            else:
                self._rename(source.path, target, change.source_snapshot)
            try:
                with native.pinned_path(target) as metadata:
                    folder = tool == "create_folder" if source is None else source.folder
                    if (not self._safe_metadata(metadata) or stat.S_ISDIR(metadata.st_mode) != folder
                            or created_file is not None and (created_file != _identity(metadata) or metadata.st_size != 0)):
                        raise ToolActionError("The resulting item could not be verified.", status="unverified")
                    item = FileItem(target, target.parent, target.parent.name, metadata, folder)
                    return self.discovery._public(item, self.discovery._remember(item)), backup
            except OSError:
                raise ToolActionError("Windows accepted the change, but the resulting item could not be checked.",
                                      status="unverified") from None

    def run(self, tool: str, **arguments):
        changes = self._approved.get()
        self._approved.set(())
        if not changes:
            raise _invalid("No validated operation is available.")
        items, backups = [], []
        try:
            for change in changes:
                check_tool_cancellation()
                item, backup = self._apply(tool, change)
                items.append(item)
                if backup:
                    backups.append(backup)
            self.discovery.management_observed = True
            return {"changed": items, "backups": backups}
        except ToolExecutionCancelled:
            raise ToolExecutionCancelled({"changed": items, "backups": backups}) from None
        except (OSError, ToolActionError) as exc:
            error = str(exc) if isinstance(exc, ToolActionError) else "Windows refused the operation or its result could not be verified."
            status = exc.status if isinstance(exc, ToolActionError) else "failed"
            if items:
                error = f"{len(items)} of {len(changes)} items completed. {error}"
            raise ToolActionError(error, status=status, details={"changed": items, "backups": backups}) from None


def register_management_tools(registry, discovery: FileDiscovery) -> None:
    service = FileManagement(discovery)
    for name, schema, description in (
        ("create_file", CreateArguments, "Create one empty file in an explicitly requested directory."),
        ("create_folder", CreateArguments, "Create one folder in an explicitly requested directory."),
        ("copy_item", CopyArguments, "Copy selected files or folders. Replacing one existing file requires typed confirmation."),
        ("move_item", TransferArguments, "Move selected files or folders on the same volume after typed confirmation."),
        ("rename_item", RenameArguments, "Rename one selected file or folder after typed confirmation."),
        ("delete_item", SourceArguments, "Send selected files or folders to the Windows Recycle Bin after typed confirmation."),
    ):
        registry.tool(
            name, description, schema, category="filesystem", capabilities=frozenset({"file_management"}), permission=PermissionLevel.LOW_RISK,
            request_permission=partial(service.permission, name),
            requires_request_evidence=True,
            confirmation_label=partial(service.confirmation, name),
        )(partial(service.run, name))
