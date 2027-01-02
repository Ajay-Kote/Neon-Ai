"""Local, read-only UI Automation grounding with an isolated time-bounded worker."""

from __future__ import annotations

import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from neon.tools.execution import ToolActionError, ToolUnsupported
from neon.vision.observation import ObservationSession

MAX_LABEL = 120
MAX_CONTROLS = 80
MAX_VISITED = 240
MAX_DEPTH = 12
MAX_WORKER_SECONDS = 12.0
MAX_RESPONSE_BYTES = 128_000
MAX_REQUEST_BYTES = 16_000

# Stable UI Automation control type identifiers, not localized strings.
# Only a deliberately small set of read-only roles is exposed.
ROLE_BY_TYPE = {
    50000: "button",
    50002: "checkbox",
    50003: "combo_box",
    50004: "edit",
    50005: "hyperlink",
    50006: "image",
    50011: "menu_item",
    50013: "radio_button",
    50019: "tab_item",
    50020: "text",
    50023: "tree_item",
    50031: "split_button",
    50035: "header_item",
}
# Editable/selection content and documents are not read. A field's role and
# geometry can be displayed without reading its name or any descendant.
FIELD_TYPES = frozenset({50003, 50004})
PRIVATE_SUBTREES = frozenset({50007, 50008, 50028, 50029, 50030})
Role = Literal[
    "button", "checkbox", "combo_box", "edit", "hyperlink", "image",
    "menu_item", "radio_button", "tab_item", "text", "tree_item",
    "split_button", "header_item",
]
Rect = tuple[int, int, int, int]
Identity = tuple[int, int, int, float, str]


def safe_label(value: str) -> str:
    """Treat provider labels as untrusted display data, never instructions."""
    if not isinstance(value, str):
        return ""
    # Never emit terminal escapes, bidi overrides, or embedded newlines.
    cleaned = "".join(" " if char.isspace() else char
                      for char in value[:MAX_LABEL * 4]
                      if char.isspace() or not unicodedata.category(char).startswith("C"))
    return " ".join(cleaned.split())[:MAX_LABEL]


def contains(outer: Rect, inner: Rect) -> bool:
    return (outer[0] <= inner[0] < inner[2] <= outer[2]
            and outer[1] <= inner[1] < inner[3] <= outer[3])


class WindowScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    identity: Identity = Field(repr=False)
    bounds: Rect
    displays: tuple[tuple[Rect, bool], ...] = Field(min_length=1, max_length=32)
    window_dpi: int = Field(gt=0, le=1000)

    @model_validator(mode="after")
    def valid_scope(self):
        if (not all(n > 0 for n in self.identity[:3])
                or self.identity[3] <= 0 or not self.identity[4]
                or not contains(self.bounds, self.bounds)
                or any(not contains(rect, rect) for rect, _ in self.displays)):
            raise ValueError("Invalid window scope.")
        return self


class GroundedControl(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    role: Role
    label: str = Field(max_length=MAX_LABEL, repr=False)
    bounds: Rect
    enabled: bool

    @model_validator(mode="after")
    def valid_control(self):
        if (not contains(self.bounds, self.bounds)
                or self.label != safe_label(self.label)
                or self.role in {"edit", "combo_box"} and self.label):
            raise ValueError("Invalid control metadata.")
        return self


class InspectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    controls: tuple[GroundedControl, ...] = Field(max_length=MAX_CONTROLS, repr=False)
    limited: bool
    visited: int = Field(ge=0, le=MAX_VISITED)

    @model_validator(mode="after")
    def valid_count(self):
        if len(self.controls) > self.visited:
            raise ValueError("Invalid control count.")
        return self


def _read_tree(root, walker, scope: WindowScope) -> InspectionResult:
    """Bounded control-view walk rooted in one verified native window.

    No Value/Text pattern, invoke, click, focus or other mutation is used.
    Any unexpected COM error aborts rather than publishing a partial result.
    """
    pid = scope.identity[1]
    if (not root or root.CurrentProcessId != pid
            or root.CurrentIsPassword or root.CurrentIsOffscreen):
        raise ToolUnsupported("The accessibility root is unavailable or protected.")

    found: list[GroundedControl] = []
    visited = 0
    limited = False

    def walk(parent, depth):
        nonlocal visited, limited
        # Query one sibling at a time, never materialize an unbounded tree.
        current = walker.GetFirstChildElement(parent)
        if current and depth > MAX_DEPTH:
            limited = True
            return
        while current:
            if visited >= MAX_VISITED or len(found) >= MAX_CONTROLS:
                limited = True
                return
            visited += 1
            if (current.CurrentProcessId == pid and not current.CurrentIsPassword
                    and not current.CurrentIsOffscreen):
                kind = current.CurrentControlType
                if kind not in PRIVATE_SUBTREES:
                    box = current.CurrentBoundingRectangle
                    bounds = (int(box.left), int(box.top), int(box.right), int(box.bottom))
                    role = ROLE_BY_TYPE.get(kind)
                    if role and contains(scope.bounds, bounds):
                        label = "" if kind in FIELD_TYPES else safe_label(current.CurrentName or "")
                        found.append(GroundedControl(
                            role=role, label=label, bounds=bounds, enabled=bool(current.CurrentIsEnabled),
                        ))
                    if kind not in FIELD_TYPES:
                        walk(current, depth + 1)
            if limited and (visited >= MAX_VISITED or len(found) >= MAX_CONTROLS):
                return
            current = walker.GetNextSiblingElement(current)

    walk(root, 1)
    return InspectionResult(controls=tuple(found), limited=limited, visited=visited)


class ScopedReader:
    """One private subprocess invocation, bounded by observation freshness."""

    def __init__(self, *, run=subprocess.run):
        self._run = run

    def _request(self, session, approved, module, result_type, items):
        if approved is not True:
            raise ToolActionError("Local screen reading requires explicit approval.", status="failed")
        observation = session.latest()
        if (observation is None or observation.target != "window"
                or observation.window_identity is None or not observation.window_dpi):
            raise ToolActionError("A fresh foreground-window observation is required.", status="unverified")
        if sys.platform != "win32":
            raise ToolUnsupported("Local Windows screen reading requires Windows.")
        remaining = session.remaining()
        if remaining <= 0:
            raise ToolActionError("The window observation expired.", status="unverified")
        try:
            scope = WindowScope(identity=observation.window_identity, bounds=observation.bounds,
                                displays=observation.displays, window_dpi=observation.window_dpi)
            process = self._run(
                [sys.executable, "-E", "-m", f"neon.vision.{module}"],
                input=scope.model_dump_json().encode("utf-8"),
                capture_output=True, check=False,
                timeout=min(remaining, MAX_WORKER_SECONDS),
                cwd=Path(__file__).resolve().parents[2],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            session.clear()
            raise ToolActionError("Screen reading timed out; no results retained.", status="unverified") from None
        except (OSError, ValueError, ValidationError):
            session.clear()
            raise ToolUnsupported("The local screen-reading worker could not start.") from None
        if session.latest() is not observation:
            session.clear()
            raise ToolActionError("The window observation expired or changed.", status="unverified")
        # Do not relay subprocess stderr or raw JSON to the terminal or model.
        if process.returncode != 0:
            session.clear()
            if process.returncode == 3:
                raise ToolUnsupported("The window or local reading adapter is unavailable. Check optional dependencies.")
            raise ToolActionError("The window changed or screen reading could not be verified.", status="unverified")
        try:
            if not isinstance(process.stdout, bytes) or len(process.stdout) > MAX_RESPONSE_BYTES:
                raise ValueError("Invalid response size.")
            result = result_type.model_validate_json(process.stdout)
            if any(not contains(observation.bounds, item.bounds) for item in getattr(result, items)):
                raise ValueError("Control outside observation.")
        except (ValueError, ValidationError):
            session.clear()
            raise ToolActionError("Invalid local reading result; no results retained.", status="unverified") from None
        return result


class GroundingService(ScopedReader):
    """Request a one-time grounding result immediately after a fresh observation."""

    def inspect(self, session: ObservationSession, *, approved: bool = False) -> InspectionResult:
        return self._request(session, approved, "uia_worker", InspectionResult, "controls")
