"""Bounded discovery, name resolution and launch of local Windows apps."""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import PureWindowsPath
from threading import Lock
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported
from neon.tools.registry import ToolRegistry
from neon.utils.timing import mark, measure

from neon.desktop.applications import native as windows_apps
from neon.desktop.applications.identity import (
    Application, ApplicationKind, DiscoverySource, application_aliases, mentions, normalize_name,
)

APP_LIMIT = 8
CACHE_SECONDS = 300
CLARIFICATION_SECONDS = 20
BROWSER_REQUESTS = frozenset({"browser", "web browser", "ब्राउज़र", "ब्राउजर"})
_SPELLED = re.compile(r"[a-z](?:[- ]+[a-z]){2,25}")
_NEW_WINDOW = re.compile(r"(?P<verb>(?:(?:could|can|would) you |please )*(?:open|launch|start)) (?:a )?new (.+) window")
_LAUNCH_PREFIX = re.compile(
    r"(?:(?:could|can|would) you |please )*(?:open|launch|start) "
    r"(?:the (?:app(?:lication)? )?)?(.+?)(?: for me)?(?:,? please)?"
)
_LAUNCH_SUFFIX = re.compile(
    r"(.+?) (?:ko |को )?(?:(?:open|launch|start) (?:kar do|karo|kijiye)|khol do|kholo|kholiye|"
    r"खोलो|खोल दो|खोलिए|खोल दीजिए|चालू करो)(?: please)?"
)


def requested_application(text: str) -> tuple[str, str | None, str | None] | None:
    """Recognize consent from the current user's direct request, independently of the model."""
    if len(text) > 160 or any(unicodedata.category(char).startswith("C") for char in text):
        return None
    text = unicodedata.normalize("NFKC", text).casefold().strip().rstrip(" .!?।")
    text = re.sub(r"^(?:(?:hey )?neon|कृपया)[, ]+\s*", "", text)
    text = " ".join(text.split())
    if new := _NEW_WINDOW.fullmatch(text):
        text = f"{new[1]} {new[2]}"
    first, separator, spelling = text.partition(". ")
    if separator:
        if not _SPELLED.fullmatch(spelling):
            return None
        base = requested_application(first)
        spelled = re.sub(r"[- ]", "", spelling)
        if base is None or spelled not in {alias.replace(" ", "") for alias in application_aliases(base[0])}:
            return None
        return base
    match = _LAUNCH_PREFIX.fullmatch(text) or _LAUNCH_SUFFIX.fullmatch(text)
    if match is None:
        return None
    target = match[1].strip()
    kind = next((kind for kind in ("win32", "packaged") if target.startswith(kind + " ")), None)
    if kind is not None:
        target = target[len(kind) + 1:]
    source = next((source for source in (
        "Windows AppsFolder", "Start Menu", "App Paths", "Windows registration", "Known installation location",
    ) if target.endswith(" from " + source.casefold())), None)
    if source is not None:
        target = target[:-(len(source) + len(" from "))]
    if re.search(r'[^\w\u0900-\u097f .+()\-]', target):
        return None
    if _SPELLED.fullmatch(target):
        target = re.sub(r"[- ]", "", target)
    return normalize_name(target), kind, source


def requested_new_window(text: str) -> bool:
    text = " ".join(text.strip().casefold().rstrip(" .?!।").split())
    text = re.sub(r"^(?:hey )?neon[, ]+\s*", "", text)
    return _NEW_WINDOW.fullmatch(text) is not None


def requested_terminal(name: str) -> str | None:
    return next((terminal for terminal in ("command prompt", "powershell", "windows terminal")
                 if normalize_name(name) in application_aliases(terminal)), None)


@dataclass(frozen=True)
class ApplicationChoice:
    app_id: str
    name: str
    kind: str
    source: str
    new_window: bool = False

    def request(self) -> str:
        target = f"{self.kind} {normalize_name(self.name)} from {self.source}"
        return f"Open new {target} window" if self.new_window else f"Open {target}"


@dataclass(frozen=True)
class ApplicationClarification:
    choices: tuple[ApplicationChoice, ...]
    accepts_yes: bool
    expires_at: float

    def select(self, text: str) -> ApplicationChoice | None:
        raw = text.strip().rstrip(".!?।")
        if len(raw) > 100 or any(unicodedata.category(char).startswith("C") for char in raw):
            return None
        answer = " ".join(raw.casefold().split())
        if self.accepts_yes and answer in {"yes", "yes please", "haan", "han", "हाँ", "हां", "जी हाँ", "जी हां"}:
            return self.choices[0]
        parsed = requested_application("Open " + raw)
        if parsed is None:
            return None
        name, kind, source = parsed
        matches = [choice for choice in self.choices if name in application_aliases(choice.name)
                   and (kind is None or kind == choice.kind) and (source is None or source == choice.source)]
        return matches[0] if len(matches) == 1 else None


class ApplicationCatalog:
    def __init__(self) -> None:
        self._lock = Lock()
        self._apps: dict[str, Application] = {}
        self._resolved_ids: set[str] = set()
        self._source_notes: tuple[str, ...] = ()
        self._refresh_after = 0.0
        self._verified_launch = False

    def snapshot(self, refresh: bool) -> tuple[tuple[Application, ...], tuple[str, ...]]:
        if sys.platform != "win32":
            raise ToolUnsupported("Windows application discovery requires Windows.")
        with self._lock:
            if refresh or monotonic() >= self._refresh_after:
                with measure("Windows application inventory"):
                    apps, notes = windows_apps.discover()
                entries: dict[str, Application] = {}
                for app in apps:
                    previous = entries.get(app.id)
                    if previous is None:
                        entries[app.id] = app
                    else:
                        entries[app.id] = replace(
                            previous, alternate_names=(*previous.alternate_names, app.name, *app.alternate_names),
                            registered_browser=previous.registered_browser or app.registered_browser,
                            machine_browser=previous.machine_browser or app.machine_browser,
                        )
                self._apps = entries
                self._resolved_ids.intersection_update(entries)
                self._source_notes = notes
                self._refresh_after = monotonic() + CACHE_SECONDS
            return tuple(sorted(self._apps.values(), key=lambda app: (normalize_name(app.name), app.id))), self._source_notes

    def get(self, app_id: str) -> Application | None:
        with self._lock:
            return self._apps.get(app_id) if app_id in self._resolved_ids else None

    def capability_evidence(self) -> tuple[bool, bool]:
        with self._lock:
            return bool(self._apps), self._verified_launch

    def cached_application(self, executable: str, package: str | None) -> Application | None:
        with self._lock:
            if package:
                packaged = next((app for app in self._apps.values()
                                 if app.kind == "packaged" and app.target.casefold() == package.casefold()), None)
                if packaged is not None:
                    return packaged
            image = PureWindowsPath(executable)
            return next((app for app in self._apps.values()
                         if app.kind == "win32" and PureWindowsPath(app.target) == image), None)

    def list(self, limit: int, refresh: bool) -> dict[str, JsonValue]:
        apps, notes = self.snapshot(refresh)
        return {"applications": [app.public() for app in apps[:limit]], "more_available": len(apps) > limit,
                "source_notes": list(notes)}

    def find(
        self, query: str, refresh: bool, kind: ApplicationKind | None, source: DiscoverySource | None,
    ) -> dict[str, JsonValue]:
        normalized = normalize_name(query)
        if not normalized:
            raise ToolActionError("Enter an application name.", status="invalid_parameters")
        apps, notes = self.snapshot(refresh)
        apps = tuple(app for app in apps if (kind is None or app.kind == kind) and (source is None or app.source == source))
        if normalized in BROWSER_REQUESTS:
            browsers = sorted(
                (app for app in apps if app.is_browser() and app.is_user_facing()),
                key=lambda app: (not app.registered_browser, not app.machine_browser, app.name.casefold(), app.id),
            )
            return {"match_status": "category", "applications": [app.public() for app in browsers[:3]],
                    "more_matches": len(browsers) > 3, "source_notes": list(notes)}
        if terminal := requested_terminal(normalized):
            apps = tuple(app for app in apps if windows_apps.terminal_name(app) == terminal)
        exact = []
        partial = []
        for app in apps:
            names = app.names()
            if normalized in names:
                exact.append(app)
            elif any(normalized in name for name in names):
                partial.append(app)
        matches = exact or partial
        status = "ambiguous" if len(matches) > 1 else "found" if matches else "not_found"
        with self._lock:
            if status == "found" and matches[0].id in self._apps:
                self._resolved_ids.add(matches[0].id)
            elif status == "ambiguous":
                self._resolved_ids.difference_update(app.id for app in matches)
        return {"match_status": status, "applications": [app.public() for app in matches[:APP_LIMIT]],
                "match_quality": "exact" if exact else "partial" if partial else None,
                "suggestions": self.suggest(normalized, apps) if not exact else [],
                "more_matches": len(matches) > APP_LIMIT, "source_notes": list(notes)}

    @staticmethod
    def suggest(query: str, apps: tuple[Application, ...]) -> list[dict[str, str]]:
        if not 4 <= len(query) <= 35 or len(query.split()) > 4:
            return []
        ranked = []
        for app in apps:
            if not app.is_user_facing():
                continue
            score = max(SequenceMatcher(None, query, name).ratio() for name in app.names())
            if score >= 0.76:
                ranked.append((score, app))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].name.casefold(), pair[1].id))
        return [app.public() for _, app in ranked[:3]]

    def confirmation_label(self, arguments: BaseModel) -> str | None:
        app = self.get(arguments.app_id)
        if app is None:
            return None
        return f"{app.name} ({app.kind}, {app.source}, {app.id})"

    def request_permission(self, arguments: BaseModel, text: str, semantic_intent: bool = False) -> tuple[PermissionLevel, str | None]:
        requested = requested_application(text)
        with self._lock:
            if requested is not None and (terminal := requested_terminal(requested[0])):
                direct = [app for app in self._apps.values() if windows_apps.terminal_name(app) == terminal
                          and (requested[1] is None or app.kind == requested[1])
                          and (requested[2] is None or app.source == requested[2])]
                if (len(direct) != 1 or direct[0].id != arguments.app_id
                        or arguments.app_id not in self._resolved_ids or arguments.new_window):
                    return PermissionLevel.BLOCKED, None
                return PermissionLevel.CONFIRM, direct[0].name
            if semantic_intent and requested is not None:
                name, kind, source = requested
                matches = [app for app in self._apps.values() if name in app.names()
                           and (kind is None or app.kind == kind) and (source is None or app.source == source)]
                if len(matches) != 1 or matches[0].id != arguments.app_id:
                    mentioned = {app.id: app for app in self._apps.values()
                                 if any(mentions(text, alias) for alias in app.names())}
                    matches = [mentioned[arguments.app_id]] if (
                        arguments.app_id in mentioned and len(mentioned) == 1
                    ) else []
                if arguments.new_window != requested_new_window(text):
                    return PermissionLevel.BLOCKED, None
            elif semantic_intent:
                mentioned = {app.id: app for app in self._apps.values()
                             if any(mentions(text, alias) for alias in app.names())}
                matches = [mentioned[arguments.app_id]] if arguments.app_id in mentioned and len(mentioned) == 1 else []
                if arguments.new_window:
                    if requested is None or arguments.new_window != requested_new_window(text):
                        return PermissionLevel.BLOCKED, None
                    name, kind, source = requested
                    matches = [app for app in self._apps.values() if name in app.names()
                               and (kind is None or app.kind == kind) and (source is None or app.source == source)]
            elif requested is None:
                return PermissionLevel.BLOCKED, None
            else:
                name, kind, source = requested
                matches = [
                    app for app in self._apps.values() if name in app.names()
                    and (kind is None or app.kind == kind) and (source is None or app.source == source)
                ]
                if arguments.new_window != requested_new_window(text):
                    return PermissionLevel.BLOCKED, None
            eligible = arguments.app_id in self._resolved_ids
        if len(matches) != 1 or matches[0].id != arguments.app_id or not eligible:
            return PermissionLevel.BLOCKED, None
        app = matches[0]
        if windows_apps.is_terminal(app):
            return PermissionLevel.BLOCKED, None
        return (PermissionLevel.LOW_RISK if windows_apps.is_low_risk(app) else PermissionLevel.CONFIRM), app.name

    def launch(self, app_id: str, new_window: bool = False) -> dict[str, JsonValue]:
        if sys.platform != "win32":
            raise ToolUnsupported("Windows application launch requires Windows.")
        app = self.get(app_id)
        if app is None:
            raise ToolActionError("Find a unique application match before launching.", status="invalid_parameters")
        from neon.desktop.input.controls import active_input, note_launched_window

        launch_options = {}
        if new_window:
            launch_options["new_window"] = True
        if active_input.get() is not None:
            launch_options["require_foreground"] = True
        with measure("Application dispatch and verification"):
            mark("Application launch handler entered")
            observation = windows_apps.launch(app, **launch_options)
        result = {
            "application": app.public(), "launch_status": observation.status,
            "launch_requested": observation.requested,
            "new_window": new_window,
            "verification": observation.evidence,
            "message": observation.message,
        }
        if observation.status != "verified":
            raise ToolActionError(observation.message, status=observation.status, details=result)
        with self._lock:
            self._verified_launch = True
        note_launched_window(observation.foreground_identity)
        return result


class ListApplications(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=5, ge=1, le=APP_LIMIT)
    refresh: bool = False


class FindApplication(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=100, description="Application name or common alias.")
    refresh: bool = False
    kind: ApplicationKind | None = Field(default=None, description="Use when the user chooses a match by type.")
    source: DiscoverySource | None = Field(default=None, description="Use when the user chooses a match by source.")


class LaunchApplication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(pattern=r"^app_[0-9a-f]{32}$", description="Exact ID from a unique find_application match.")
    new_window: bool = False


def register_application_tools(registry: ToolRegistry) -> ApplicationCatalog:
    catalog = ApplicationCatalog()
    registry.tool(
        "list_installed_apps", "List a small sample of installed Windows apps only when the user asks for a list.",
        ListApplications, category="desktop", capabilities=frozenset({"applications"}), permission=PermissionLevel.READ_ONLY,
    )(catalog.list)
    registry.tool(
        "find_application", "Find a Windows app by name before launching it. Ask the user to choose if ambiguous.",
        FindApplication, category="desktop", capabilities=frozenset({"applications"}), permission=PermissionLevel.READ_ONLY,
    )(catalog.find)
    registry.tool(
        "launch_application", "Open one Windows app by discovery ID on an explicit user request. Some apps require typed confirmation.",
        LaunchApplication, category="desktop", capabilities=frozenset({"applications"}), permission=PermissionLevel.CONFIRM,
        confirmation_label=catalog.confirmation_label,
        request_permission=catalog.request_permission,
        requires_request_evidence=True,
        allows_low_risk_exception=True,
    )(catalog.launch)
    return catalog
