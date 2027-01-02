"""Terminal-only commands. Screen metadata and pixels never enter the LLM."""

from math import ceil
from time import sleep

from neon.tools.execution import ToolActionError, ToolExecutionCancelled
from neon.vision.observation import ObservationSession

VISION_HELP = """\
/vision observe primary    Observe the primary screen once
/vision observe monitor N  Observe monitor N (primary is 1)
/vision observe window     Observe a foreground window after a 3-second countdown
/vision status             Show local observation metadata and expiry
/vision clear              Discard the current observation
Screen observation is local only. No pixels are saved or sent to a provider.
This preview does not recognize text or controls, or perform desktop actions."""


class VisionCommands:
    def __init__(self, console, *, session=None, wait=sleep):
        self.console = console
        self.session = session if session is not None else ObservationSession()
        self._wait = wait

    def clear(self):
        self.session.clear()

    def _print(self, text):
        self.console.print(text, markup=False, highlight=False)

    def _status(self):
        observation = self.session.latest()
        if observation is None:
            self._print("No current screen observation.")
            return
        remaining = ceil(self.session.remaining())
        if remaining <= 0:
            self._print("No current screen observation.")
            return
        dpi = f" · window DPI {observation.window_dpi}" if observation.window_dpi else ""
        target = f"monitor {observation.monitor}" if observation.monitor else observation.target
        self._print(
            f"Local observation {observation.id[:8]} · {target} · "
            f"{observation.width} × {observation.height} physical pixels · "
            f"origin {observation.bounds[:2]}{dpi} · "
            f"captured {observation.captured_at.isoformat()} · expires in {remaining}s."
        )
        self._print("Only metadata remains; pixels were discarded. No text or controls recognized.")

    def handle(self, command):
        parts = command.casefold().split()
        if parts in ([], ["help"]):
            self._print(VISION_HELP)
        elif parts == ["status"]:
            self._status()
        elif parts == ["clear"]:
            self.clear()
            self._print("Screen observation cleared.")
        elif parts and parts[0] == "observe":
            self.clear()
            monitor = None
            if parts in (["observe", "primary"], ["observe", "window"]):
                target = parts[1]
            elif (len(parts) == 3 and parts[1] == "monitor" and len(parts[2]) <= 2
                  and parts[2].isascii() and parts[2].isdecimal() and 1 <= int(parts[2]) <= 32):
                target, monitor = "monitor", int(parts[2])
            else:
                self._print(VISION_HELP)
                return
            label = f"monitor {monitor}" if monitor else target
            try:
                answer = self.console.input(
                    f"Capture {label} locally once? Close sensitive content first. "
                    "Nothing will be saved or uploaded. [y/N] "
                )
                if answer.strip().casefold() != "y":
                    self._print("Observation declined.")
                    return
                if target == "window":
                    self._print("Bring the intended window to the foreground now. Capturing in 3 seconds.")
                    self._wait(3)
                self.session.observe(target, monitor, approved=True)
            except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
                self.clear()
                self._print("Observation cancelled.")
            except ToolActionError as exc:
                self.clear()
                self._print(f"Observation unavailable: {exc}")
            else:
                self._status()
        else:
            self._print(VISION_HELP)
