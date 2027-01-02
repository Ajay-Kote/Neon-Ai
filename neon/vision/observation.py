"""Phase 4A: bounded, read-only capture metadata for future local grounding.

Pixels are checked in the capture call and then discarded. Handles are metadata
only; they must never be treated as permission to interact with the desktop.
"""

from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from time import monotonic
from typing import Literal
from uuid import uuid4

from neon.desktop.screenshots import ScreenshotService
from neon.tools.execution import ToolActionError

OBSERVATION_TTL = 15.0
MAX_OBSERVATION_PIXELS = 16_000_000
Target = Literal["primary", "monitor", "window"]


@dataclass(frozen=True)
class ScreenObservation:
    id: str
    target: Target
    monitor: int | None
    bounds: tuple[int, int, int, int]
    displays: tuple[tuple[tuple[int, int, int, int], bool], ...]
    captured_at: datetime
    coordinate_space: str
    dpi_context: str
    window_dpi: int | None
    expires_at: float = field(repr=False)
    window_identity: tuple[int, int, int, float, str] | None = field(repr=False)

    @property
    def width(self) -> int:
        return self.bounds[2] - self.bounds[0]

    @property
    def height(self) -> int:
        return self.bounds[3] - self.bounds[1]


class ObservationSession:
    """One local metadata handle, scoped to the lifetime of this session."""

    def __init__(self, *, capture=None, clock=monotonic):
        self._capture = capture if capture is not None else ScreenshotService(None, None)
        self._clock = clock
        self._latest: ScreenObservation | None = None

    def clear(self) -> None:
        self._latest = None

    def latest(self) -> ScreenObservation | None:
        if self._latest is not None and self._clock() >= self._latest.expires_at:
            self.clear()
        return self._latest

    def remaining(self) -> float:
        observation = self.latest()
        return max(0.0, observation.expires_at - self._clock()) if observation else 0.0

    def observe(self, target: Target, monitor: int | None = None, *, approved: bool = False,
                expected_window_identity=None, expires_no_later_than: float | None = None) -> ScreenObservation:
        # A new attempt must not reuse previous evidence, even on failure.
        self.clear()
        if approved is not True:
            raise ToolActionError("Screen observation requires explicit local approval.", status="failed")
        if target not in {"primary", "monitor", "window"} or (
            target == "monitor" and (type(monitor) is not int or not 1 <= monitor <= 32)
            or target != "monitor" and monitor is not None
        ):
            raise ToolActionError("Invalid screen observation target.", status="invalid_parameters")
        if expected_window_identity is not None and target != "window":
            raise ToolActionError("An expected identity requires a window target.", status="invalid_parameters")
        # Recovery cannot extend the original approval/evidence lifetime.
        # An expiry cap is only valid for a specific, already-bound window.
        if expires_no_later_than is not None:
            if (target != "window" or expected_window_identity is None
                    or type(expires_no_later_than) not in (int, float)
                    or not isfinite(expires_no_later_than)
                    or self._clock() >= expires_no_later_than):
                raise ToolActionError("The recovery window observation expired or is not scoped.",
                                      status="unverified")
        expected = ({"expected_window_identity": expected_window_identity}
                    if expected_window_identity is not None else {})
        frame = self._capture.capture_frame(
            target, monitor, max_pixels=MAX_OBSERVATION_PIXELS,
            measure_window_dpi=target == "window", **expected,
        )
        if (frame.width <= 0 or frame.height <= 0
                or frame.width * frame.height > MAX_OBSERVATION_PIXELS
                or len(frame.pixels) != frame.width * frame.height * 4
                or frame.coordinate_space != "physical_pixels"
                or frame.dpi_context != "per_monitor_v2"
                or target == "window" and (frame.window_identity is None or not frame.window_dpi)
                or expected_window_identity is not None and frame.window_identity != expected_window_identity):
            raise ToolActionError("The capture metadata could not be verified.", status="unverified")
        # Black output can indicate a protected or unreadable capture. Do not
        # claim visibility or retry automatically; a truly black screen is also
        # conservatively rejected. The unused fourth DIB byte is ignored.
        if all(not any(frame.pixels[channel::4]) for channel in range(3)):
            raise ToolActionError("The capture was blank or unreadable.", status="unverified")
        now = self._clock()
        expires = now + OBSERVATION_TTL
        if expires_no_later_than is not None:
            if now >= expires_no_later_than:
                raise ToolActionError("The recovery window observation expired.", status="unverified")
            expires = min(expires, expires_no_later_than)
        observation = ScreenObservation(
            id=uuid4().hex, target=target, monitor=monitor, bounds=frame.bounds,
            displays=frame.displays, captured_at=frame.captured_at,
            coordinate_space=frame.coordinate_space, dpi_context=frame.dpi_context,
            window_dpi=frame.window_dpi, expires_at=expires,
            window_identity=frame.window_identity,
        )
        self._latest = observation
        return observation
