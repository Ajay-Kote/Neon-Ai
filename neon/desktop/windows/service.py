"""Private window identifiers, explicit request checks, and window tools."""

from __future__ import annotations

import re
import unicodedata
from collections import deque
from dataclasses import dataclass
from functools import partial
from pathlib import PureWindowsPath
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from neon.desktop.applications.catalog import ApplicationCatalog
from neon.desktop.applications.identity import KNOWN_NAMES, application_aliases, normalize_name
from neon.desktop.platform import detect_platform
from neon.desktop.windows.native import MAX_HANDLES, Window, WindowUnavailable, WindowsBackend
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported

WINDOW_TOOLS = {f"{action}_window": action for action in ("focus", "minimize", "maximize", "restore", "close")}
WINDOW_TOOLS["show_desktop"] = "desktop"
WINDOW_PLAN_READS = frozenset({"list_open_windows", "get_active_window"})
_VERBS = {"switch to": "focus", "switch focus to": "focus", "bring up": "focus", "focus": "focus",
          "focus on": "focus", "activate": "focus", "minimize": "minimize", "minimise": "minimize",
          "maximize": "maximize", "maximise": "maximize", "restore": "restore", "close": "close"}
_DIRECT = re.compile(r"(" + "|".join(sorted(_VERBS, key=len, reverse=True)) + r") (.+)")
_EQUIVALENTS = (
    ("focus", re.compile(r"(?:bring|put) (.+?) (?:to|in|into) (?:the )?(?:front|foreground)")),
    ("minimize", re.compile(r"(?:send|reduce) (.+?) to (?:the )?taskbar")),
    ("maximize", re.compile(r"make (.+?) (?:full size|as large as possible)")),
    ("restore", re.compile(r"restore (?:the )?(?:normal )?(?:window )?size (?:of|for) (.+)")),
    ("restore", re.compile(r"(?:restore|return|set) (.+?) (?:back )?to (?:its )?normal (?:window )?size")),
)
_HINGLISH = re.compile(r"(.+?) (?:ko )?(focus|minimize|maximize|restore|close)(?: kar do| karo| kijiye)")
_HINDI = re.compile(r"(.+?) (?:को )?(छोटा करो|बड़ा करो|बंद करो|सामने लाओ|बहाल करो)")
_HINDI_ACTIONS = dict(zip(("छोटा करो", "बड़ा करो", "बंद करो", "सामने लाओ", "बहाल करो"),
                          ("minimize", "maximize", "close", "focus", "restore"), strict=True))
_REPEAT = re.compile(r"do the same for (.+?)[.!]?", re.I)
_NAMED_RESTORE = re.compile(r"(?:please )?restore (?:that|this) (.+?) window[.!]?", re.I)


@dataclass(frozen=True)
class WindowRequest:
    action: str
    target: str = ""
    ordinal: int | None = None


def named_contextual_restore(text: str, verified_name: str) -> bool:
    normalized = " ".join(unicodedata.normalize("NFKC", text).strip().split())
    match = _NAMED_RESTORE.fullmatch(normalized)
    return bool(match and re.fullmatch(r"[\w\u0900-\u097f .+()\-]+", match[1])
                and normalize_name(match[1]) in application_aliases(verified_name))


def repeated_window(text: str, verified_action: str | None) -> WindowRequest | None:
    """Bind an explicit repeat request to a recent verified resize action."""
    match = _REPEAT.fullmatch(unicodedata.normalize("NFKC", text.strip()))
    if verified_action in {"minimize", "maximize"} and match and "?" not in match[1]:
        request = requested_window(f"{verified_action} {match[1]}")
        if request and request.target not in {"it", "this", "that", "active window"} and not request.target.startswith("win_"):
            return request
    return None


def requested_window(text: str) -> WindowRequest | None:
    if len(text) > 140 or any(char in text for char in '\n\r;"'):
        return None
    text = " ".join(unicodedata.normalize("NFKC", text).casefold().strip().rstrip(".?!।").split())
    text = re.sub(r"^(?:hey )?neon[, ]+\s*", "", text)
    text = re.sub(r"^(?:(?:could|would|can) you |please )+", "", text)
    if text in ("show desktop", "show the desktop", "desktop dikhao", "डेस्कटॉप दिखाओ"):
        return WindowRequest("desktop")
    equivalent = next(((operation, match[1]) for operation, pattern in _EQUIVALENTS
                       if (match := pattern.fullmatch(text))), None)
    if equivalent is not None:
        action, target = equivalent
    elif match := _DIRECT.fullmatch(text):
        verb, target = match.groups()
        action = _VERBS[verb]
    elif match := _HINGLISH.fullmatch(text):
        target, action = match.groups()
    elif match := _HINDI.fullmatch(text):
        target, verb = match.groups()
        action = _HINDI_ACTIONS[verb]
    else:
        return None
    target = target.removeprefix("the ")
    target = re.sub(r"^window (?:for|of) (?:the )?", "", target)
    if re.search(r'[^\w\u0900-\u097f .+()\-]', target):
        return None
    if target in {"active window", "current window", "foreground window"}:
        return WindowRequest(action, "active window")
    if re.fullmatch(r"window win_[0-9a-f]{32}", target):
        return WindowRequest(action, target.removeprefix("window "))
    match = re.fullmatch(r"(.+?) window(?: ([1-9][0-9]?))?", target)
    if match:
        return WindowRequest(action, normalize_name(match[1]), int(match[2]) if match[2] else None)
    normalized = normalize_name(target)
    return WindowRequest(action, normalized) if normalized else None


def window_name(window: Window) -> str:
    filename = PureWindowsPath(window.executable).name
    if window.package:
        product = window.package.split("_", 1)[0].casefold()
        if product in {"microsoft.windowsnotepad", "microsoft.windowscalculator", "5319275a.whatsappdesktop",
                       "spotifyab.spotifymusic"}:
            return {"microsoft.windowsnotepad": "Notepad", "microsoft.windowscalculator": "Calculator",
                    "5319275a.whatsappdesktop": "WhatsApp", "spotifyab.spotifymusic": "Spotify"}[product]
    label = KNOWN_NAMES.get(filename.casefold(), PureWindowsPath(filename).stem)
    return "".join(char for char in label if not unicodedata.category(char).startswith("C"))[:100]


@dataclass(frozen=True)
class WindowChoice:
    window_id: str
    request_text: str


@dataclass(frozen=True)
class WindowClarification:
    choices: tuple[WindowChoice, ...]
    expires_at: float

    def select(self, text: str) -> WindowChoice | None:
        text = " ".join(text.strip().casefold().rstrip(".?!।").split())
        labels = {"first": 1, "second": 2, "third": 3, "fourth": 4,
                  "pehla": 1, "doosra": 2, "पहला": 1, "दूसरा": 2}
        number = labels.get(text)
        if match := re.fullmatch(r"(?:window )?([1-9])", text):
            number = int(match[1])
        return self.choices[number - 1] if number is not None and number <= len(self.choices) else None


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WindowQuery(EmptyArguments):
    query: str | None = Field(default=None, min_length=1, max_length=100)
    limit: int = Field(default=8, ge=1, le=12)


class WindowTarget(EmptyArguments):
    window_id: str = Field(pattern=r"^win_[0-9a-f]{32}$")


class WindowListQuery(WindowQuery):
    application_id: str | None = Field(default=None, pattern=r"^app_[0-9a-f]{32}$")
    offset: int = Field(default=0, ge=0, lt=MAX_HANDLES)


class WindowService:
    def __init__(self, catalog: ApplicationCatalog | None = None) -> None:
        self._catalog = catalog
        self._ids: dict[int, tuple[str, Window]] = {}
        self._verified_resizes: deque[tuple[str, Window]] = deque(maxlen=16)
        self._observed = False

    @property
    def observed(self) -> bool:
        return self._observed

    def backend(self) -> WindowsBackend:
        try:
            return WindowsBackend()
        except WindowUnavailable as exc:
            raise ToolUnsupported(str(exc)) from None

    def _publish(self, window: Window) -> dict:
        entry = self._ids.get(window.hwnd)
        identifier = entry[0] if entry is not None and entry[1].identity == window.identity else "win_" + uuid4().hex
        self._ids[window.hwnd] = identifier, window
        return {"window_id": identifier, "application": self._name(window), "state": window.state,
                "foreground": window.foreground}

    def _name(self, window: Window) -> str:
        app = self._catalog.cached_application(window.executable, window.package) if self._catalog is not None else None
        return app.name if app is not None else window_name(window)

    def _matches_name(self, window: Window, normalized: str) -> bool:
        app = self._catalog.cached_application(window.executable, window.package) if self._catalog is not None else None
        return normalized in application_aliases(window_name(window)) or (
            app is not None and normalized in app.names()
        )

    def _lookup(self, window_id: str, *, restore: bool = False) -> Window | None:
        saved = next((window for identifier, window in self._ids.values() if identifier == window_id), None)
        if saved is None and restore:
            saved = next((window for identifier, window in reversed(self._verified_resizes) if identifier == window_id), None)
        return saved

    def _windows(self, query: str | None = None) -> tuple[tuple[Window, ...], bool]:
        backend = self.backend()
        if query is not None and re.fullmatch(r"win_[0-9a-f]{32}", query):
            saved = self._lookup(query, restore=True)
            current = backend.inspect(saved.hwnd) if saved is not None else None
            matches = current is not None and saved is not None and current.identity == saved.identity
            return ((current,) if matches else ()), bool(matches)
        if query == "active window":
            window = backend.active()
            return ((window,) if window is not None else ()), window is not None
        try:
            snapshot = backend.snapshot()
        except WindowUnavailable as exc:
            raise ToolUnsupported(str(exc)) from None
        self._observed = self._observed or snapshot.complete or bool(snapshot.windows)
        current_handles = {w.hwnd for w in snapshot.windows}
        self._ids = {hwnd: entry for hwnd, entry in self._ids.items() if hwnd in current_handles}
        if query is None:
            return snapshot.windows, snapshot.complete
        normalized = normalize_name(query)
        selected = tuple(w for w in snapshot.windows if self._matches_name(w, normalized))
        return tuple(sorted(selected, key=lambda w: (self._name(w).casefold(), w.hwnd))), snapshot.complete

    def list_windows(self, query: str | None, limit: int, application_id: str | None = None, offset: int = 0) -> dict:
        windows, complete = self._windows(query)
        if application_id is not None:
            app = self._catalog.get(application_id) if self._catalog is not None else None
            windows = tuple(w for w in windows if app is not None and (
                (w.package or "").casefold() == app.target.casefold() if app.kind == "packaged" else
                PureWindowsPath(w.executable) == PureWindowsPath(app.target)
            ))
            windows = tuple(sorted(windows, key=lambda w: w.hwnd))
        elif query is None:
            groups: dict[str, deque[Window]] = {}
            for window in sorted(windows, key=lambda w: not w.foreground):
                groups.setdefault(self._name(window).casefold(), deque()).append(window)
            queues = deque(groups.values())
            ordered = []
            while queues:
                group = queues.popleft()
                ordered.append(group.popleft())
                if group:
                    queues.append(group)
            windows = tuple(ordered)
        end = offset + limit
        return {"windows": [self._publish(w) for w in windows[offset:end]], "more_windows": len(windows) > end,
                "total_windows": len(windows), "next_offset": end if len(windows) > end else None, "complete": complete}

    def list_apps(self, query: str | None, limit: int) -> dict:
        installed = self._catalog.snapshot(False)[0] if self._catalog is not None else ()
        windows, complete = self._windows(query)
        apps: dict[str, int] = {}
        for window in windows:
            name = self._name(window)
            apps[name] = apps.get(name, 0) + 1
        if installed:
            images, packages = self.backend().running_apps()
            for app in installed:
                if (app.is_user_facing() and (query is None or normalize_name(query) in app.names())
                        and (PureWindowsPath(app.target) in images if app.kind == "win32" else
                             app.target.casefold() in packages)):
                    apps.setdefault(app.name, 0)
        return {"applications": [{"name": name, "window_count": apps[name]} for name in list(apps)[:limit]],
                "more_applications": len(apps) > limit, "window_discovery_complete": complete}

    def active(self) -> dict:
        window = self.backend().active()
        if window is not None:
            self._observed = True
        return {"window": self._publish(window) if window is not None else None}

    def permission(self, action: str, arguments: BaseModel, text: str, semantic_intent: bool = False):
        request = requested_window(text)
        if request is None and semantic_intent and action != "close":
            window = self._lookup(arguments.window_id)
            if window is None or normalize_name(self._name(window)) not in normalize_name(text):
                return PermissionLevel.BLOCKED, None
            return PermissionLevel.LOW_RISK, self._name(window)
        if request is None or request.action != action:
            return PermissionLevel.BLOCKED, None
        if action == "desktop":
            return PermissionLevel.LOW_RISK, "desktop"
        window = self._lookup(arguments.window_id, restore=action == "restore")
        if window is None:
            return PermissionLevel.BLOCKED, None
        matches, _ = self._windows(request.target)
        if request.ordinal is not None:
            matches = matches[request.ordinal - 1:request.ordinal]
        if len(matches) != 1 or matches[0].identity != window.identity:
            return PermissionLevel.BLOCKED, None
        return (PermissionLevel.CONFIRM if action == "close" else PermissionLevel.LOW_RISK), self._name(window)

    def confirm_label(self, arguments: BaseModel) -> str | None:
        window = self._lookup(arguments.window_id)
        if window is None:
            return None
        name = self._name(window)
        candidates, _ = self._windows(name)
        return next((f"{name} window {index}" for index, candidate in enumerate(candidates, 1)
                     if candidate.identity == window.identity), None)

    def perform(self, action: str, window_id: str | None = None) -> dict:
        backend = self.backend()
        platform = detect_platform()
        if any(probe.status != "available" for probe in (platform.interactive_session, platform.interactive_desktop)):
            raise ToolUnsupported("An interactive Windows desktop could not be verified.")
        if action == "desktop":
            observation = backend.show_desktop()
            name = "desktop"
        else:
            window = self._lookup(window_id, restore=action == "restore") if window_id is not None else None
            if window is None:
                raise ToolActionError("Window ID is stale or unknown. Discover the window again.", status="invalid_parameters")
            observation = backend.perform(window, action)
            name = self._name(window)
        result = {"application": {"name": name}, "action": action, "verification": observation.evidence}
        if window_id is not None and observation.status == "verified":
            result["window_id"] = window_id
            if action in {"minimize", "maximize"}:
                self._verified_resizes.append((window_id, window))
            if action == "focus":
                from neon.desktop.input.controls import note_launched_window

                note_launched_window(window.identity)
        if observation.status != "verified":
            raise ToolActionError("Windows did not verify the requested window action.", status=observation.status, details=result)
        return result


def register_window_tools(registry, catalog: ApplicationCatalog | None = None) -> WindowService:
    service = WindowService(catalog)
    registry.tool("list_running_apps", "List running user-facing apps and their visible window counts.", WindowQuery,
                  category="desktop", capabilities=frozenset({"windows"}), permission=PermissionLevel.READ_ONLY)(service.list_apps)
    registry.tool("list_open_windows", "List window IDs and states, optionally by exact app name or catalog ID.", WindowListQuery,
                  category="desktop", capabilities=frozenset({"windows"}), permission=PermissionLevel.READ_ONLY)(service.list_windows)
    registry.tool("get_active_window", "Read the current foreground app window.", EmptyArguments,
                  category="desktop", capabilities=frozenset({"windows"}), permission=PermissionLevel.READ_ONLY)(service.active)
    for tool, action in WINDOW_TOOLS.items():
        registry.tool(
            tool, f"{action.capitalize()} the explicitly requested window." if action != "desktop" else
            "Show the desktop by minimizing discoverable application windows.",
            EmptyArguments if action == "desktop" else WindowTarget, category="desktop", capabilities=frozenset({"windows"}),
            permission=PermissionLevel.CONFIRM if action == "close" else PermissionLevel.LOW_RISK,
            confirmation_label=service.confirm_label if action == "close" else None,
            request_permission=partial(service.permission, action),
            requires_request_evidence=True,
        )(partial(service.perform, action))
    return service
