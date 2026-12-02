"""Local selection and presentation for the shared desktop intent runner."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import PureWindowsPath
from time import monotonic

from neon.desktop.filesystem.management import MAX_SELECTION, change_arguments_authorized
from neon.desktop.filesystem.discovery import CREATES, FILE_CHANGES, FILE_OPENS, FILE_SEARCHES, FILE_TOOLS, FILE_TYPES, RESULT_LIFETIME, folder_scope_authorized, location_authorized
from neon.desktop.intents import _QUOTED
from neon.llm.base import ToolCall, ToolResult
from neon.tools.readings import reading_language

_OPEN = re.compile(
    r"\b(?:open|launch|pull up|bring up|take me to|kholo|khol|kholiye|kholna)\b|खोल|खुलवा",
    re.I,
)
_REFER_BACK = re.compile(r"\b(?:it|its|one|that|this|those|result|isko|usko|ise|use|wala|wali)\b|इसे|उसे|वाला|वाली", re.I)
_LATEST = re.compile(r"\b(?:newest|latest|most recent|most recently|last modified|naya|nayi|naveenatam|taza)\b|नवीनतम|सबसे नय|ताज़ा|ताजा", re.I)
_ORDINALS = (
    ("first", "pehla", "pehli", "पहला", "पहली"),
    ("second", "doosra", "dusra", "doosri", "dusri", "दूसरा", "दूसरी"),
    ("third", "teesra", "tisra", "teesri", "तीसरा", "तीसरी"),
    ("fourth", "chautha", "चौथा", "चौथी"),
    ("fifth", "paanchva", "पाँचवाँ", "पांचवां"),
    ("sixth",), ("seventh",), ("eighth",), ("ninth",), ("tenth",),
)
_SHOW = re.compile(r"\b(?:show|dikhao|dikhaiye)\b|\u0926\u093f\u0916\u093e", re.I)
_FOLDER = re.compile(r"\b(?:folder|directory|explorer)\b|\u092b\u093c?\u094b\u0932\u094d\u0921\u0930", re.I)
_FILE = re.compile(r"\bfiles?\b|\u092b\u093c?\u093e\u0907\u0932", re.I)
_TARGET_ACTIONS = FILE_OPENS | (FILE_CHANGES - CREATES) | {"get_file_info", "list_directory"}
_CHANGE_WORDS = {
    "create": r"\b(?:create|make|new|banao|bana|banaye)\b|\u092c\u0928\u093e|\u0928\u092f\u093e|\u0928\u0908",
    "copy": r"\b(?:copy|duplicate|replicate|nakal)\b|\u0915\u0949\u092a\u0940|\u0928\u0915\u0932",
    "move": r"\b(?:move|transfer|relocate|shift|bhejo)\b|\u0938\u094d\u0925\u093e\u0928\u093e\u0902\u0924\u0930|\u092d\u0947\u091c|\u0936\u093f\u092b\u094d\u091f",
    "rename": r"\b(?:rename|name|retitle|naam|nam)\b|\u0928\u093e\u092e",
    "delete": r"\b(?:delete|recycle|trash|remove|hatao|hata|mitao)\b|\u0939\u091f\u093e|\u092e\u093f\u091f\u093e|\u0921\u093f\u0932\u0940\u091f",
}
_EXTENSIONS = frozenset().union(*FILE_TYPES.values())
_GROUP = re.compile(r"\b(?:all|these|those|both|selected|sab|dono|yeh)\b|\u0938\u092d\u0940|\u0907\u0928|\u0926\u094b\u0928\u094b", re.I)



def _words_mention(text: str, phrase: str) -> bool:
    text = unicodedata.normalize("NFKC", text).casefold()
    phrase = unicodedata.normalize("NFKC", phrase).casefold().strip()
    return bool(phrase and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))


def _ordinal_values(text: str) -> set[int]:
    normalized = unicodedata.normalize("NFKC", text)
    numbers = {int(match[1]) for match in re.finditer(
        r"(?<![\w.])(\d{1,2})(?:(?:st|nd|rd|th)\b|(?![\w.%]))", normalized, re.I,
    )}
    ordinals = {index for index, aliases in enumerate(_ORDINALS, 1)
                if any(_words_mention(text, alias) for alias in aliases)}
    return numbers | ordinals


def _ordinal_matches(selection: int, text: str) -> bool:
    return _ordinal_values(text) == {selection}


@dataclass(frozen=True)
class FilePage:
    items: tuple[dict, ...]
    count: int
    incomplete: bool
    newest_id: str | None
    newest_kind: str | None
    next_offset: int | None
    expires_at: float
    request: ToolCall = field(repr=False)
    request_text: str = field(repr=False)
    selected_id: str | None = None

    @classmethod
    def from_result(cls, result: ToolResult, request: ToolCall, request_text: str) -> FilePage | None:
        data = result.value
        if not isinstance(data, dict):
            return None
        if result.name in FILE_CHANGES - {"delete_item"} and data.get("changed"):
            items = tuple(data["changed"])
            return cls(items, len(items), False, None, None, None, monotonic() + RESULT_LIFETIME, request, request_text)
        if result.name not in FILE_SEARCHES or not result.ok or "items" not in data:
            return None
        return cls(tuple(data["items"]), data["count"], data["incomplete"], data["newest_id"],
                   data["newest_kind"], data["next_offset"], monotonic() + RESULT_LIFETIME, request, request_text)

    def select(self, selection: str | int, kind: str | None, *, target_text: str = "") -> str | None:
        if type(selection) is int:
            if selection > len(self.items):
                return None
            item = self.items[selection - 1]
            return item["item_id"] if kind is None or item["kind"] == kind else None
        if self.incomplete:
            return None
        if selection == "newest":
            return self.newest_id if kind is None or self.newest_kind == kind else None
        eligible = [item for item in self.items if kind is None or item["kind"] == kind]
        if target_text and self.count == len(self.items):
            places = {part for item in self.items for part in _item_places(item)
                      if _words_mention(target_text, part)}
            if places:
                eligible = [item for item in eligible if places & _item_places(item)]
            named = [item for item in eligible if _spoken_name_matches(target_text, item)]
            if len(named) == 1:
                return named[0]["item_id"]
            if named:
                return None
            if places:
                return eligible[0]["item_id"] if len(eligible) == 1 and _REFER_BACK.search(target_text) else None
        if selection == "only" and self.selected_id is not None and _REFER_BACK.search(target_text):
            item = next((row for row in self.items if row["item_id"] == self.selected_id), None)
            selected_kind = item["kind"] if item is not None else self.newest_kind if self.selected_id == self.newest_id else None
            if kind is None or selected_kind == kind:
                return self.selected_id
        if self.count == 1 and len(eligible) == 1:
            return eligible[0]["item_id"]
        return None

    def mutation_ids(self, args: dict, text: str, *, contextual: bool) -> list[str]:
        selection = args.get("selection", "only")
        numbers = args.get("selections", ())
        if selection == "all":
            if self.incomplete or self.count != len(self.items) or not 1 <= self.count <= MAX_SELECTION:
                return []
            return [row["item_id"] for row in self.items]
        if numbers:
            selected = [self.select(number, None) for number in numbers]
            return selected if all(selected) else []
        if selection == "only" and contextual and not _REFER_BACK.search(text):
            named = [row["item_id"] for row in self.items if _source_mentioned(text, row)]
            return named if not self.incomplete and self.count == len(self.items) and len(named) == 1 else []
        identifier = self.select(selection, None, target_text=text if contextual else "")
        return [identifier] if identifier else []

    def mentioned(self, text: str, item_id: str) -> bool:
        row = next((item for item in self.items if item["item_id"] == item_id), None)
        return row is not None and (_spoken_name_matches(text, row) or bool(
            _REFER_BACK.search(text) and any(_words_mention(text, part) for part in _item_places(row))
        ))


def _spoken_name_matches(text: str, item: dict) -> bool:
    if _words_mention(text, item["name"]):
        return True
    path = PureWindowsPath(item["name"])
    stem = re.sub(r"[_.-]+", " ", path.stem)
    spoken = re.sub(r"[_.-]+", " ", text)
    if path.suffix and re.search(r"\bdot\s+\w+", spoken, re.I):
        return _words_mention(spoken, f"{stem} dot {path.suffix[1:]}")
    return _words_mention(spoken, stem)


def _item_places(item: dict) -> set[str]:
    return {item.get("location", ""), *PureWindowsPath(item.get("relative_path", ".")).parts[:-1]} - {""}


def _source_mentioned(text: str, item: dict) -> bool:
    return _words_mention(text, item["name"]) or _words_mention(text, PureWindowsPath(item["name"]).stem)


def file_instruction(page: FilePage | None) -> str:
    today = date.today()
    instruction = f"\nFor file date filters, today is {today} and yesterday was {today - timedelta(days=1)}."
    if page is not None and page.items:
        instruction += (f" The previous page has {len(page.items)} numbered results. Filenames stay local. "
                        "Use selection only for a name, location or clear contextual reference without an ordinal.")
    if page is not None and page.next_offset is not None:
        instruction += f" For another page call {page.request.name} with next_page=true and no other arguments."
    return instruction


def validate_file_plan(calls: tuple[ToolCall, ...], text: str, previous: FilePage | None,
                       *, completing_open: bool = False) -> bool:
    """Validate scope and selector provenance before any step of the plan runs."""
    source = previous
    search: ToolCall | None = None
    for call in calls:
        if call.name not in FILE_TOOLS:
            continue
        args = call.arguments
        location = args.get("location")
        if call.name in FILE_CHANGES:
            action = call.name.split("_")[0]
            if ("item_ids" in args or not change_arguments_authorized(args, text)
                    or not (call.name in CREATES and call.intent_evidence or
                            re.search(_CHANGE_WORDS[action], _QUOTED.sub(" ", call.intent_evidence or text), re.I))):
                return False
            if call.name in CREATES:
                search = call
                continue
            if search is None and (source is None or not source.items):
                return False
            selection = args.get("selection", "only")
            numbers = args.get("selections", ())
            action_text = call.intent_evidence or text
            if numbers and set(numbers) != _ordinal_values(action_text):
                return False
            if type(selection) is int and not _ordinal_matches(selection, action_text):
                return False
            if selection == "all" and (not _GROUP.search(action_text) or call.name == "rename_item"):
                return False
            if selection == "newest" and not _LATEST.search(text):
                return False
            if search is not None and search.name in FILE_CHANGES:
                if search.name in {"delete_item", "copy_item"} or not _REFER_BACK.search(action_text):
                    return False
            if search is not None and search.name in FILE_SEARCHES:
                query = search.arguments.get("query")
                extensions = search.arguments.get("extensions", ())
                if not (query and _words_mention(text, query) or extensions and all(
                    re.search(r"(?<!\w)" + re.escape(ext.lstrip(".")) + r"s?(?!\w)", text, re.I)
                    for ext in extensions
                ) or search.name == "list_directory" and (_REFER_BACK.search(text) or numbers or type(selection) is int)):
                    return False
            elif search is None and selection == "only" and not numbers and not (
                _REFER_BACK.search(text) or any(_source_mentioned(text, row) for row in source.items)
            ):
                return False
            elif search is None and selection == "newest" and not _REFER_BACK.search(text):
                return False
            # Later changes can refer to the verified result of this one.
            search = call
            continue
        if args.get("next_page"):
            return (len(calls) == 1 and set(args) == {"next_page"} and previous is not None
                    and call.name == previous.request.name and previous.next_offset is not None
                    and bool(re.search(r"\b(?:more|next|page|agla|agli|aur)\b|\u0905\u0917\u0932|\u0914\u0930", text, re.I)))
        if not folder_scope_authorized(args.get("scope_folder"), text):
            return False
        if "item_id" in args or not location_authorized(
            location, text, single=call.name in {"list_directory", "open_folder"}, allow_drives=call.name == "list_directory",
        ):
            return False
        if call.name in FILE_OPENS:
            action_text = _QUOTED.sub(" ", call.intent_evidence or text)
            show_folder = call.name == "open_folder" and bool(_SHOW.search(action_text) and _FOLDER.search(action_text))
            if not (_OPEN.search(action_text) or show_folder):
                if not call.intent_evidence:
                    return False
                query = search.arguments.get("query") if search is not None else None
                evidence = action_text.casefold().strip(" .?!")
                if not completing_open and (
                    type(args.get("selection")) is int or query and evidence == query.casefold().strip()
                ):
                    return False
        if call.name in _TARGET_ACTIONS and location is None:
            selection = args.get("selection", "only")
            if type(selection) is int and not _ordinal_matches(selection, text):
                return False
            if selection == "newest" and not _LATEST.search(text):
                return False
            if search is None:
                if source is None or not source.items:
                    if call.name in FILE_OPENS and (call.intent_evidence or _OPEN.search(text)):
                        continue
                    return False
                if selection == "only" and not _REFER_BACK.search(text) and not any(
                    source.mentioned(text, item["item_id"]) for item in source.items
                ):
                    return False
                if selection == "newest" and not _REFER_BACK.search(text) and not (
                    source.newest_id and source.mentioned(text, source.newest_id)
                ):
                    return False
            elif call.name in FILE_OPENS:
                # A proposed search-and-open must be anchored to the current
                # user's subject or explicitly requested filter.
                query = search.arguments.get("query")
                if query:
                    if not _words_mention(text, query):
                        return False
                else:
                    extensions = search.arguments.get("extensions", ())
                    extension_filter = bool(extensions) and all(
                        re.search(r"(?<!\w)" + re.escape(ext.lstrip(".")) + r"s?(?!\w)", text, re.I)
                        for ext in extensions
                    )
                    file_type = search.arguments.get("file_type")
                    type_filter = file_type is not None and (
                        _words_mention(text, file_type) or _words_mention(text, file_type + "s")
                    )
                    directory_reference = search.name == "list_directory" and bool(_REFER_BACK.search(text))
                    if not (extension_filter or type_filter or directory_reference):
                        return False
        if call.name in FILE_SEARCHES:
            search = call
    return True


def bind_file_target(call: ToolCall, page: FilePage | None, *, contextual: bool, text: str) -> ToolCall | None:
    if call.name in FILE_CHANGES:
        if call.name in CREATES:
            return call
        if page is None:
            return None
        identifiers = page.mutation_ids(call.arguments, text, contextual=contextual)
        if not identifiers:
            return None
        action_text = _QUOTED.sub(" ", call.intent_evidence or text)
        required_kind = call.arguments.get("source_kind")
        if required_kind is None and call.name in {"rename_item", "delete_item"} and _FOLDER.search(action_text):
            required_kind = "folder"
        if required_kind and any(row["item_id"] in identifiers and row["kind"] != required_kind for row in page.items):
            return None
        suffixes = {suffix for suffix in _EXTENSIONS if re.search(
            r"(?<!\w)" + re.escape(suffix) + r"s?(?!\w)", call.intent_evidence or text, re.I,
        )}
        if suffixes and (call.arguments.get("selection") == "all" or call.arguments.get("selections")) and any(
            row["item_id"] in identifiers and PureWindowsPath(row["name"]).suffix.casefold().lstrip(".") not in suffixes
            for row in page.items
        ):
            return None
        arguments = {key: value for key, value in call.arguments.items() if key not in {"selection", "selections"}}
        if required_kind:
            arguments["source_kind"] = required_kind
        return call.model_copy(update={"arguments": {**arguments, "item_ids": identifiers}})
    if call.arguments.get("next_page") and page is not None:
        return call.model_copy(update={"arguments": {**page.request.arguments, "offset": page.next_offset}})
    if call.name not in _TARGET_ACTIONS or call.arguments.get("location") is not None:
        return call
    if page is None:
        return None
    kind = "file" if call.name == "open_file" else "folder" if call.name in {"open_folder", "list_directory"} else None
    selection = call.arguments.get("selection", "only")
    generic_open = contextual and call.name in FILE_OPENS and not (_FOLDER.search(text) or _FILE.search(text))
    identifier = page.select(selection, None if generic_open else kind, target_text=text if contextual else "")
    if identifier is None:
        return None
    if contextual and selection == "only" and not _REFER_BACK.search(text) and not page.mentioned(text, identifier):
        return None
    # Normalize selectors to the local identity for deduplication.
    paging = {key: call.arguments[key] for key in ("limit", "offset", "kind") if key in call.arguments}
    name = call.name
    if generic_open:
        selected = next((row for row in page.items if row["item_id"] == identifier), None)
        selected_kind = selected["kind"] if selected else page.newest_kind
        if selected_kind in {"file", "folder"}:
            name = f"open_{selected_kind}"
    return call.model_copy(update={"name": name, "arguments": {"item_id": identifier, **paging}})


def format_file_outcomes(results: tuple[ToolResult, ...], prompt: str) -> tuple[str, str] | None:
    choose = reading_language(prompt)
    displayed: list[str] = []
    spoken: list[str] = []
    for result in results:
        if result.name not in FILE_TOOLS or result.status == "duplicate":
            continue
        data = result.value if isinstance(result.value, dict) else {}
        if result.name in FILE_CHANGES:
            changed = data.get("changed", ())
            if changed:
                verb = {"create": "Created", "copy": "Copied", "move": "Moved",
                        "rename": "Renamed", "delete": "Sent to the Recycle Bin"}[result.name.split("_")[0]]
                displayed.append(f"{verb} " + ", ".join(row["name"] for row in changed) + ".")
                if data.get("backups"):
                    displayed.append("Original retained as " + ", ".join(data["backups"]) + ".")
                spoken.append(choose(
                    f"{len(changed)} file or folder changes verified.",
                    f"{len(changed)} ????? ?? ??????? ??????? ?? ?????? ????",
                    f"{len(changed)} file ya folder changes verify hue.",
                ))
            if not result.ok:
                message = result.error or choose(
                    "Select a unique result or give its number.",
                    "?? ????? ????? ?? ???? ???? ??????",
                    "Ek result ya uska number batayein.",
                )
                if data.get("preview"):
                    displayed.append(data["preview"])
                displayed.append(message)
                if result.status == "confirmation_required":
                    spoken.append(choose(
                        "Type the file request in the terminal and confirm it there.",
                        "फ़ाइल का अनुरोध टर्मिनल में टाइप करें और वहीं पुष्टि करें।",
                        "File request terminal mein type karke wahin confirm karein.",
                    ))
                else:
                    spoken.append("File operation needs review in the terminal." if data.get("preview") or result.error else message)
            continue
        if result.ok and "items" in data:
            items = data["items"]
            headline = choose(
                f"{data['count']} local {'match' if data['count'] == 1 else 'matches'}.", f"{data['count']} स्थानीय मिलान मिले।",
                f"{data['count']} local matches mile.",
            )
            if data["incomplete"]:
                headline += choose(" Search coverage was limited.", " खोज सीमित रही।", " Search limited thi.")
            listing = "\n".join(
                f"{index}. {item['location']}" + (f" / {item['relative_path']}" if item["relative_path"] != "." else "")
                + (" [folder]" if item["kind"] == "folder" else "")
                for index, item in enumerate(items, 1)
            )
            more = choose(" More matches are available.", " और मिलान उपलब्ध हैं।", " Aur matches available hain.") if data["next_offset"] is not None else ""
            displayed.append(headline + more + (f"\n{listing}" if listing else ""))
            spoken.append(headline + more)
        elif result.ok and "item" in data:
            item = data["item"]
            details = f"{item['location']} / {item['relative_path']}\nModified {item['modified']}"
            if item["size_bytes"] is not None:
                details += f" · {item['size_bytes']} bytes"
            displayed.append(details)
            spoken.append(choose("I displayed the details in the terminal.", "जानकारी टर्मिनल में दिखाई है।", "Details terminal mein dikha di hain."))
        else:
            if result.status == "unverified":
                message = choose(
                    "Windows accepted the opening request. Opening could not be verified.",
                    "Windows ने खोलने का अनुरोध स्वीकार किया। खुलने की पुष्टि नहीं हुई।",
                    "Windows ne open request accept ki. Khulne ki pushti nahi hui.",
                )
            elif result.error is None:
                message = choose(
                    "Which result did you mean? Give its number or narrow the search.",
                    "कौन सा नतीजा? उसका नंबर बताइए या खोज सीमित करें।",
                    "Kaunsa result? Number batayein ya search narrow karein.",
                )
            else:
                message = result.error
            displayed.append(message)
            spoken.append(message)
    return ("\n".join(displayed), " ".join(spoken)) if displayed else None
