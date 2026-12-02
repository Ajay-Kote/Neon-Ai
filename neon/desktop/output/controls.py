"""Validated playback and display actions for the shared tool executor."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import partial
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from neon.desktop.output.audio import playback_endpoint
from neon.desktop.output.brightness import Display, displays
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported, check_tool_cancellation

VOLUME_TOOLS = {"get_volume", "set_volume", "adjust_volume", "get_mute_status", "mute_audio", "unmute_audio"}
BRIGHTNESS_TOOLS = {"get_brightness", "set_brightness", "adjust_brightness"}
OUTPUT_TOOLS = VOLUME_TOOLS | BRIGHTNESS_TOOLS
OUTPUT_WRITES = OUTPUT_TOOLS - {"get_volume", "get_mute_status", "get_brightness"}
DEFAULT_STEP = 10
_DOMAINS = {"volume": "volume", "brightness": "brightness", "वॉल्यूम": "volume", "आवाज़": "volume",
            "आवाज": "volume", "चमक": "brightness", "ब्राइटनेस": "brightness"}
_DOMAINS.update(dict.fromkeys(("awaaz", "awaz", "aawaz", "aawaaz", "avaz", "avaaz", "avaas", "awaas", "aavaaz"), "volume"))
_DOMAIN = "(?:" + "|".join(_DOMAINS) + ")"
_AMOUNT_WORD = r"(?:thoda|thodi|thora|thori|zara|थोड़ा|थोड़ी|ज़रा)"
_MONITOR = r"(?:internal|external|monitor [1-8]|display_[0-9a-f]{16})"
_NUMBERS = {
    word: number for number, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_TENS = {word: number * 10 for number, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2
)}


@dataclass(frozen=True)
class OutputRequest:
    tool: str
    arguments: dict


def domain_mentioned(domain: str, text: str) -> bool:
    hints = (("audio", "sound", "playback", "speakers?", "music", "ध्वनि") if domain == "volume"
             else ("screen", "display", "monitor", "स्क्रीन"))
    names = "|".join((*[name for name, group in _DOMAINS.items() if group == domain], *hints))
    return bool(re.search(rf"(?<!\w)(?:{names})(?!\w)", unicodedata.normalize("NFKC", text), re.I))


def _points(text: str) -> int | None:
    text = re.sub(r"\s*(?:%|percent(?:age points?)?|प्रतिशत)$", "", text).strip()
    if re.fullmatch(r"\d{1,3}", text):
        return int(text)
    if text in _NUMBERS:
        return _NUMBERS[text]
    if text in {"one hundred", "a hundred", "hundred"}:
        return 100
    words = text.replace("-", " ").split()
    if words and words[0] in _TENS:
        if len(words) == 1:
            return _TENS[words[0]]
        if len(words) == 2 and 0 < _NUMBERS.get(words[1], 0) < 10:
            return _TENS[words[0]] + _NUMBERS[words[1]]
    return None


def requested_output(text: str) -> OutputRequest | None:
    if len(text) > 140 or any(unicodedata.category(char).startswith("C") for char in text):
        return None
    text = " ".join(unicodedata.normalize("NFKC", text).casefold().strip().rstrip(".!?।").split())
    text = re.sub(r"^(?:hey )?neon[, ]+\s*", "", text)
    text = re.sub(r"^(?:(?:could|would|can) you |please )+", "", text)
    text = re.sub(r"(?:,? please)$", "", text)
    mute = re.fullmatch(r"(mute|unmute)(?: (?:the )?(?:laptop|audio|playback|speakers|sound|volume))?", text)
    if mute is None:
        mute = re.fullmatch(r"(?:laptop|audio|sound|volume) (mute|unmute) (?:kar do|karo|kijiye)", text)
    if mute is not None:
        return OutputRequest(f"{mute[1]}_audio", {})
    if text in {"आवाज़ बंद करो", "आवाज बंद करो", "लैपटॉप म्यूट करो", "आवाज चालू करो",
                "आवाज़ चालू करो", "लैपटॉप अनम्यूट करो"}:
        return OutputRequest("unmute_audio" if "चालू" in text or "अनम्यूट" in text else "mute_audio", {})

    monitor = None
    if match := re.search(rf" on (?:the )?({_MONITOR})(?: display| monitor)?$", text):
        monitor = match[1]
        text = text[:match.start()]
    relative = re.fullmatch(rf"(increase|decrease|raise|lower|turn up|turn down) (?:the )?({_DOMAIN})(?: by (.+))?", text)
    if relative:
        verb, domain, value = relative.groups()
        direction = "increase" if verb in ("increase", "raise", "turn up") else "decrease"
    elif relative := re.fullmatch(
        rf"(?:{_AMOUNT_WORD} )?({_DOMAIN})(?: ko| को)? (?:{_AMOUNT_WORD} )?"
        r"(badhao|badha do|k[au]m (?:karo|kro|kar do|kr do|krdo)|बढ़ाओ|बढ़ा दो|कम करो)(?: by (.+))?",
        text,
    ):
        domain, verb, value = relative.groups()
        direction = "decrease" if verb.startswith(("kam", "kum", "कम")) else "increase"
    else:
        explicit = re.fullmatch(rf"(?:set|change) (?:the )?({_DOMAIN}) to (.+)", text)
        if explicit is None:
            explicit = re.fullmatch(rf"({_DOMAIN})(?: ko| को)? (.+?) (?:karo|kar do|rakho|करो|कर दो|रखो)", text)
        if explicit is None:
            return None
        domain, value = explicit.groups()
        direction = None
    domain = _DOMAINS[domain]
    if monitor is not None and domain != "brightness":
        return None
    amount = DEFAULT_STEP if value is None else _points(value)
    if amount is None:
        return None
    arguments = {"percent": amount} if direction is None else {"direction": direction, "amount": amount}
    if monitor:
        arguments["monitor"] = monitor
    return OutputRequest(f"{'set' if direction is None else 'adjust'}_{domain}", arguments)


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Percentage(EmptyArguments):
    percent: int = Field(ge=0, le=100)


class VolumePercentage(Percentage):
    expected_endpoint: SkipJsonSchema[str | None] = Field(default=None, max_length=128)


class Adjustment(EmptyArguments):
    direction: Literal["increase", "decrease"]
    amount: int = Field(default=DEFAULT_STEP, ge=0, le=100)


class VolumeAdjustment(Adjustment):
    expected_endpoint: SkipJsonSchema[str | None] = Field(default=None, max_length=128)


class MonitorTarget(EmptyArguments):
    monitor: str | None = Field(default=None, pattern=rf"^{_MONITOR}$")


class BrightnessPercentage(Percentage, MonitorTarget):
    pass


class BrightnessAdjustment(Adjustment, MonitorTarget):
    pass


def _authorize(name: str, arguments: BaseModel, text: str, semantic_intent: bool = False):
    request = requested_output(text)
    if request is not None:
        if request.tool != name or request.arguments != arguments.model_dump(exclude_none=True):
            return PermissionLevel.BLOCKED, None
    elif not semantic_intent:
        return PermissionLevel.BLOCKED, None
        # Semantic interpretation is accepted only for low-risk local playback
        # and brightness controls. Schema and plan validation ran before this
        # permission callback; target validation remains in OutputControl.
    return PermissionLevel.LOW_RISK, "brightness" if name in BRIGHTNESS_TOOLS else "playback"


def _clamp(value: int, minimum: int = 0) -> int:
    return max(minimum, min(100, value))


def _adjust(current: int, direction: str, amount: int) -> int:
    return current + (amount if direction == "increase" else -amount)


class OutputControl:
    def __init__(self, minimum_brightness: int = 10) -> None:
        self.minimum_brightness = minimum_brightness
        self.audio_available: bool | None = None
        self.brightness_available: bool | None = None
        self._advertised_monitors: dict[str, str] = {}

    def audio(self, name: str, *, percent: int | None = None, direction: str | None = None, amount: int = DEFAULT_STEP,
              expected_endpoint: str | None = None):
        attempted = False
        try:
            with playback_endpoint() as endpoint:
                endpoint_id = getattr(endpoint, "identifier", None)
                if expected_endpoint is not None and endpoint_id != expected_endpoint:
                    raise ToolActionError("The default playback device changed.", status="failed")
                if name in {"get_mute_status", "mute_audio", "unmute_audio"}:
                    if name != "get_mute_status":
                        wanted = name == "mute_audio"
                        if not endpoint.is_current():
                            raise ToolActionError("Default playback device changed before dispatch.", status="failed")
                        check_tool_cancellation()
                        attempted = True
                        endpoint.set_muted(wanted)
                    actual = endpoint.muted()
                    result = {"muted": actual}
                    verified = name == "get_mute_status" or actual == wanted
                else:
                    if name != "get_volume":
                        previous = endpoint.volume()
                        wanted = _clamp(percent if percent is not None else _adjust(previous, direction, amount))
                        if not endpoint.is_current():
                            raise ToolActionError("Default playback device changed before dispatch.", status="failed")
                        check_tool_cancellation()
                        attempted = True
                        endpoint.set_volume(wanted)
                    actual = endpoint.volume()
                    result = {"percent": actual}
                    verified = name == "get_volume" or actual == wanted
                if not endpoint.is_current():
                    raise ToolActionError("Default playback device changed during the request.",
                                          status="unverified" if attempted else "failed")
                self.audio_available = True
                if not verified:
                    raise ToolActionError("Windows reported a different playback value.", status="unverified", details=result)
                if verified and name in {"set_volume", "adjust_volume"}:
                    result["previous_percent"] = previous
                    if isinstance(endpoint_id, str):
                        result["endpoint_id"] = endpoint_id
                return result
        except (OSError, AttributeError, ImportError):
            if attempted:
                raise ToolActionError("Playback change could not be verified. It was not retried.", status="unverified") from None
            self.audio_available = False
            raise ToolUnsupported("The default Windows playback device is unavailable.") from None

    @staticmethod
    def _public(display: Display, index: int) -> dict:
        return {"monitor": f"monitor {index}", "display_id": display.identifier, "kind": display.kind,
                "supported": display.read is not None, "adjustable": display.write is not None}

    def brightness(self, name: str, *, monitor: str | None = None, percent: int | None = None,
                   direction: str | None = None, amount: int = DEFAULT_STEP):
        attempted = False
        try:
            with displays() as available:
                choices = [(display, self._public(display, index)) for index, display in enumerate(available, 1)]
                ids = {label["monitor"]: display.identifier for display, label in choices}
                if name != "get_brightness" and monitor in self._advertised_monitors:
                    if self._advertised_monitors[monitor] != ids.get(monitor):
                        raise ToolActionError("The monitor order changed. Read brightness before choosing a monitor again.",
                                              status="failed")
                matched = [(display, label) for display, label in choices
                           if monitor is None or monitor in (display.identifier, display.kind, label["monitor"])]
                if not matched:
                    if monitor is None:
                        self.brightness_available = False
                    raise ToolUnsupported("No matching Windows display is available.")
                if name == "get_brightness":
                    self._advertised_monitors = ids
                    reports = []
                    for display, label in matched:
                        try:
                            value = display.read() if display.read is not None else None
                        except OSError:
                            value = None
                        reports.append({**label, "percent": value})
                    if not any(report["percent"] is not None for report in reports):
                        if monitor is None:
                            self.brightness_available = False
                        raise ToolUnsupported("Windows could not read brightness on the selected displays.", {"displays": reports})
                    self.brightness_available = True
                    return {"displays": reports}
                adjustable = [(display, label) for display, label in matched if display.write is not None]
                if not adjustable:
                    raise ToolUnsupported("Brightness adjustment is unsupported on the selected display.",
                                          {"displays": [label for _, label in matched]})
                if len(matched) != 1:
                    self._advertised_monitors = ids
                    raise ToolActionError("Choose one monitor and repeat the brightness request.",
                                          status="invalid_parameters",
                                          details={"reason": "ambiguous_display",
                                                   "displays": [label for _, label in adjustable]})
                display, label = adjustable[0]
                if display.read is None or display.write is None:
                    raise ToolUnsupported("The selected display does not support brightness control.")
                previous = display.read()
                requested = percent if percent is not None else _adjust(previous, direction, amount)
                capped = _clamp(requested, self.minimum_brightness)
                check_tool_cancellation()
                attempted = True
                expected = display.write(capped, self.minimum_brightness)
                actual = display.read()
                result = {"percent": actual, "display": label, "minimum": self.minimum_brightness,
                          "clamped": requested != capped, "requested_percent": requested, "previous_percent": previous}
                self.brightness_available = True
                if actual != expected or actual < self.minimum_brightness:
                    raise ToolActionError("Windows reported a different brightness value.", status="unverified", details=result)
                return result
        except (OSError, AttributeError, ImportError):
            if attempted:
                raise ToolActionError("Brightness change could not be verified. It was not retried.", status="unverified") from None
            if monitor is None:
                self.brightness_available = False
            raise ToolUnsupported("Windows display brightness is unavailable.") from None


def register_output_tools(registry, minimum_brightness: int = 10) -> OutputControl:
    service = OutputControl(minimum_brightness)
    specs = (
        ("get_volume", "Read default playback volume percent.", EmptyArguments),
        ("set_volume", "Set explicitly requested playback volume percent.", VolumePercentage),
        ("adjust_volume", "Adjust default playback volume by percentage points.", VolumeAdjustment),
        ("get_mute_status", "Read default playback mute status.", EmptyArguments),
        ("mute_audio", "Mute the default playback device.", EmptyArguments),
        ("unmute_audio", "Unmute the default playback device.", EmptyArguments),
        ("get_brightness", "Read supported Windows display brightness percentages.", MonitorTarget),
        ("set_brightness", "Set brightness on one selected display.", BrightnessPercentage),
        ("adjust_brightness", "Adjust brightness on one display by percentage points.", BrightnessAdjustment),
    )
    for name, description, schema in specs:
        write = name in OUTPUT_WRITES
        registry.tool(
            name, description, schema, category="desktop",
            capabilities=frozenset({"brightness" if name in BRIGHTNESS_TOOLS else "audio"}),
            permission=PermissionLevel.LOW_RISK if write else PermissionLevel.READ_ONLY,
            request_permission=partial(_authorize, name) if write else None,
            requires_request_evidence=write,
        )(partial(service.brightness if name in BRIGHTNESS_TOOLS else service.audio, name))
    return service
