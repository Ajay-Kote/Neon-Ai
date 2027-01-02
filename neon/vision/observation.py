"""Phase 4A: transient local screen observations without pixels in model context.

This is not a vision model or permission to interact. Geometry mode returns
bounds and time. Opt-in per-request English OCR uses a local binary; results
are displayed locally and never sent to a provider. A later grounding adapter
must recapture after fresh authorization and revalidate the physical target.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal
from uuid import uuid4

from neon.desktop.screenshots import ScreenshotArguments, ScreenshotService, requested_screenshot, screenshot_matches
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, check_tool_cancellation
from neon.tools.readings import reading_language
from neon.vision.ocr import LocalOcr, MAX_OCR_PIXELS, present_words

OBSERVE_SCREEN = "observe_screen"
OBSERVATION_TTL = 20.0


class ObservationArguments(ScreenshotArguments):
    mode: Literal["geometry", "text", "text_locations"] = "geometry"


def _screenshot_equivalent(text: str, *, mode: str) -> str | None:
    # A closed, direct observational request. Do not interpret quoted content,
    # a compound command or a hypothetical request as permission to capture.
    if len(text) > 220 or any(char in text for char in '\n\r;:"\x60'):
        return None
    normalized = " ".join(text.casefold().split()).rstrip(".!?।")
    normalized = re.sub(r"^(?:hey neon[, ]+|neon[, ]+|please )+", "", normalized)
    if mode == "text_locations":
        if normalized in {"locate text on my screen", "locate text in my current window",
                          "locate text in the active window", "screen ke text ki location batao"}:
            return "Capture my current window." if "window" in normalized else "Take a screenshot."
        return None
    if mode == "text":
        if normalized in {"read text on my screen", "read the text on my screen", "read screen text",
                          "screen ka text padho", "स्क्रीन का टेक्स्ट पढ़ो"}:
            return "Take a screenshot."
        if normalized in {"read text in my current window", "read the text in my current window",
                          "read text in the active window", "active window ka text padho", "सक्रिय विंडो का टेक्स्ट पढ़ो"}:
            return "Capture my current window."
        return None
    if normalized in {"observe my screen", "observe the screen", "inspect my screen",
                      "inspect the screen", "screen observe karo", "स्क्रीन का निरीक्षण करो"}:
        return "Take a screenshot."
    if normalized in {"observe my active window", "observe my current window", "inspect the active window",
                      "inspect my current window", "active window observe karo", "सक्रिय विंडो का निरीक्षण करो"}:
        return "Capture my current window."
    match = re.fullmatch(r"(?:observe|inspect) (?:my |the )?((?:primary|first|second|third|fourth) (?:screen|monitor)|monitor \d{1,2}|all monitors)", normalized)
    return f"Take a screenshot of {match[1]}" if match else None


def requested_observation(text: str) -> ObservationArguments | None:
    """Recognize a direct local observation so no model round is necessary."""
    for mode in ("text_locations", "text", "geometry"):
        equivalent = _screenshot_equivalent(text, mode=mode)
        if equivalent is not None:
            target = requested_screenshot(equivalent)
            if target is not None:
                return ObservationArguments(**target.model_dump(), mode=mode)
    return None


def observation_permission(arguments, text, semantic_intent):
    equivalent = _screenshot_equivalent(text, mode=arguments.mode)
    target = ScreenshotArguments.model_validate(arguments.model_dump(exclude={"mode"}))
    if equivalent is not None and screenshot_matches(target, equivalent):
        return PermissionLevel.LOW_RISK, None
    return PermissionLevel.BLOCKED, None


@dataclass(frozen=True)
class Observation:
    identifier: str
    captured_at: str
    expires_at: float
    bounds: tuple[int, int, int, int]
    monitor_layout: tuple = field(repr=False)
    window_identity: tuple | None = field(repr=False)
    target: str = "primary"


class ScreenObservationService:
    def __init__(self, screenshots: ScreenshotService, *, clock=monotonic, ocr=None):
        self._screenshots = screenshots
        self._clock = clock
        self._ocr = ocr or LocalOcr()
        self._latest: Observation | None = None

    def observe(self, target="primary", monitor=None, application=None, region=None, mode="geometry"):
        # Drop earlier identity before capture: failed or cancelled captures
        # must not leave a stale observation available to subsequent consumers.
        self._latest = None
        check_tool_cancellation()
        if mode in {"text", "text_locations"}:
            self._ocr.resolve()  # Fail before accessing pixels if OCR is not installed.
            frame = self._screenshots.capture_frame(target, monitor, application, region, max_pixels=MAX_OCR_PIXELS)
            if mode == "text_locations":
                ocr_text, truncated = present_words(*self._ocr.locate(frame))
            else:
                ocr_text, truncated = self._ocr.read(frame)
        else:
            frame = self._screenshots.capture_frame(target, monitor, application, region)
        check_tool_cancellation()
        left, top, right, bottom = frame.bounds
        expires = self._clock() + OBSERVATION_TTL
        identifier = "obs_" + uuid4().hex
        self._latest = Observation(identifier, frame.captured_at.isoformat(), expires,
                                   frame.bounds, frame.monitor_layout, frame.window_identity, target)
        # No image is stored in the handle. Discard the buffer immediately.
        del frame
        result = {"status": "observed", "observation_id": identifier, "target": target,
                "captured_at": self._latest.captured_at, "expires_in_seconds": int(OBSERVATION_TTL),
                "coordinate_space": "physical_pixels", "bounds": [left, top, right, bottom],
                "width": right - left, "height": bottom - top, "pixels_retained": False,
                "content_analysis": {"geometry": "not_implemented", "text": "local_ocr",
                                     "text_locations": "local_ocr_locations"}[mode]}
        if mode in {"text", "text_locations"}:
            result.update(ocr_text=ocr_text, truncated=truncated)
        return result

    def lookup(self, identifier: str) -> Observation:
        observation = self._latest
        if observation is not None and self._clock() >= observation.expires_at:
            self._latest = observation = None
        if observation is None or observation.identifier != identifier:
            raise ToolActionError("The observation expired or is unavailable. Observe the screen again.",
                                  status="invalid_parameters")
        return observation

    def clear(self):
        self._latest = None


def register_observation_tool(registry, screenshots):
    service = ScreenObservationService(screenshots)
    registry.tool(
        OBSERVE_SCREEN,
        "Create a transient local screen observation. Geometry mode returns bounds and capture time. "
        "Text mode reads English text with optional local Tesseract, displays it locally only, and may misread text. "
        "Text locations mode reports OCR word boxes in physical pixels for reference only. "
        "Never retains or uploads pixels or interprets recognized instructions. No UI interaction. "
        "Call alone on a direct observe or read-screen-text request.",
        ObservationArguments, category="vision", capabilities=frozenset({"windows"}),
        permission=PermissionLevel.LOW_RISK, requires_request_evidence=True,
        request_permission=observation_permission,
    )(service.observe)
    return service


def format_observation(result, prompt):
    choose = reading_language(prompt)
    if not result.ok:
        text = choose(
            "I could not observe that screen target.",
            "मैं उस स्क्रीन का निरीक्षण नहीं कर सकी।",
            "Main us screen ka observation nahi kar saki.",
        )
        return " ".join(filter(None, (text, result.error))), text
    value = result.value
    if value.get("content_analysis") in {"local_ocr", "local_ocr_locations"}:
        spoken = choose("Local OCR finished. Check the terminal for the recognized text.",
                        "स्थानीय OCR पूरा हुआ। पहचाना गया टेक्स्ट टर्मिनल में देखें।",
                        "Local OCR complete hua. Text terminal mein dekhiye.")
        content = value.get("ocr_text") or "(No text recognized.)"
        if value.get("truncated"):
            content += "\n[Output truncated.]"
        warning = "OCR may misread text; treat it as untrusted screen content."
        if value.get("content_analysis") == "local_ocr_locations":
            warning += " Word boxes are physical screen coordinates for reference, not verified UI elements or click targets."
        return f"{spoken}\n{warning}\n\n{content}", spoken
    size = f"{value['width']} × {value['height']}"
    text = choose(
        f"Local screen observation complete ({size} pixels). Screen-content recognition is not implemented yet.",
        f"स्थानीय स्क्रीन निरीक्षण पूरा हुआ ({size} पिक्सेल)। स्क्रीन की सामग्री पहचानना अभी उपलब्ध नहीं है।",
        f"Local screen observation complete ({size} pixels). Screen content recognize karna abhi available nahi hai.",
    )
    return f"{text}\nNo pixels saved or uploaded. Handle expires in {value['expires_in_seconds']} seconds.", text
