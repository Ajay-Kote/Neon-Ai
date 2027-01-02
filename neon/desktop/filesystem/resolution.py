"""Conservative recovery for provider-supplied named folder selectors.

A folder name is not a path. Resolve it using the existing bounded discovery
tool before handing a canonical local identity to an open/list operation.
This module never accesses the filesystem or grants additional permissions.
"""
from __future__ import annotations

import re

from neon.desktop.filesystem.discovery import (
    FolderArguments, ListArguments, folder_scope_authorized, location_authorized,
    spoken_folder_key,
)
from neon.llm.base import ToolCall
from pydantic import ValidationError


def _literal_name(value: str, text: str) -> str | None:
    if not folder_scope_authorized(value, value):
        return None
    # Require a whole, contiguous name from this turn, not a guess from prior
    # model output. Separators can differ from the typed or spoken name.
    if folder_scope_authorized(value, text):
        return value
    compact = spoken_folder_key(value)
    if not compact or len(compact) > 100:
        return None
    pattern = r"(?<!\w)" + r"[ _-]*".join(re.escape(char) for char in compact) + r"(?!\w)"
    for match in re.finditer(pattern, text, re.I):
        literal = match.group()
        if spoken_folder_key(literal) == compact and folder_scope_authorized(literal, text):
            return literal
    return None


def expand_named_folder_plan(
    calls: tuple[ToolCall, ...], text: str, advertised: set[str],
) -> tuple[ToolCall, ...]:
    """Insert one search only for a named open/list with a recoverable location.

    Do not expand mixed plans, mutations, explicit paths, numbered selections or
    arbitrary invalid arguments. The caller must validate the resulting plan
    with the standard semantic authorization and executor checks.
    """
    if not calls or len(calls) > 2 or "search_folders" not in advertised:
        return calls
    if tuple(call.name for call in calls) not in (
        ("open_folder",), ("list_directory",), ("open_folder", "list_directory"),
    ):
        return calls
    if any(call.name == "list_directory" for call in calls) and not re.search(
        r"\b(?:list|show|inside|contents?|andar|dikhao)\b|क्या|अंदर|दिखाओ|सूची", text, re.I,
    ):
        return calls
    first = calls[0]
    value = first.arguments.get("location")
    if not isinstance(value, str) or value.casefold() in {"personal", "drives"}:
        return calls
    if location_authorized(value, text, single=True, allow_drives=True):
        return calls
    literal = _literal_name(value, text)
    if literal is None:
        return calls
    roots = [name for name in ("desktop", "downloads", "documents", "pictures", "videos", "music")
             if location_authorized(name, text, single=True)]
    if len(roots) > 1:
        return calls
    rewritten = []
    for call in calls:
        args = call.arguments
        target = args.get("location")
        if (target is not None and (not isinstance(target, str) or spoken_folder_key(target) != spoken_folder_key(value))
                or args.get("selection", "only") != "only" or "item_id" in args or args.get("next_page")):
            return calls
        schema = ListArguments if call.name == "list_directory" else FolderArguments
        try:
            schema.model_validate(args, strict=True, extra="forbid")
        except (ValidationError, TypeError, ValueError):
            return calls
        rewritten.append(call.model_copy(update={"arguments": {k: v for k, v in args.items() if k != "location"}}))
    search = ToolCall(name="search_folders", arguments={
        "query": literal, "location": roots[0] if roots else "personal",
        "exact_name": True, "limit": 20,
    }, intent_evidence=literal)
    return (search, *rewritten)
