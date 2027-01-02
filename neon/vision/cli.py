"""Terminal-only commands. Screen metadata and pixels never enter the LLM."""

from math import ceil
from time import sleep

from neon.tools.execution import ToolActionError, ToolExecutionCancelled
from neon.vision.observation import ObservationSession
from neon.vision.grounding import GroundingService
from neon.vision.ocr import LocalOCRService
from neon.vision.interaction import PracticeService
from neon.vision.practice_fixture import SAMPLE_TEXT

VISION_HELP = """\
/vision observe primary    Observe the primary screen once
/vision observe monitor N  Observe monitor N (primary is 1)
/vision observe window     Observe a foreground window after a 3-second countdown
/vision inspect window     Read accessible labels and controls in one foreground window
/vision read window        Read visible text with optional offline OCR
/vision practice click     Activate the Increment button in a disposable practice window
/vision practice type      Set a fixed, unsaved sample in that practice window
/vision status             Show local observation metadata and expiry
/vision clear              Discard the current observation
Screen observation is local only. No pixels are saved or sent to a provider.
Inspection reads accessibility labels, not editable values or document content.
OCR reads visible pixels with separate approval; requires requirements-vision.txt.
Observation/inspection never perform actions. Practice is an explicitly approved
preview limited to NEON’s own disposable window; no external app actions.
One read-only timeout recovery may occur; effects are never retried."""


class VisionCommands:
    def __init__(self, console, *, session=None, grounding=None, ocr=None, practice=None, wait=sleep):
        self.console = console
        self.session = session if session is not None else ObservationSession()
        self.grounding = grounding if grounding is not None else GroundingService()
        self.ocr = ocr if ocr is not None else LocalOCRService()
        self.practice = practice if practice is not None else PracticeService()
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
        self._print("Only observation metadata remains; pixels were discarded. No text or controls retained.")

    def _inspect_window(self):
        self.clear()
        try:
            answer = self.console.input(
                "Read accessible labels and controls in one foreground window locally? "
                "Close sensitive content first. No text is saved or uploaded. [y/N] "
            )
            if answer.strip().casefold() != "y":
                self._print("Inspection declined.")
                return
            self._print("Bring the intended window to the foreground now. Inspecting in 3 seconds.")
            self._wait(3)
            self.session.observe("window", approved=True)
            result = self.grounding.inspect(self.session, approved=True)
            self._print(f"Local accessibility preview: {len(result.controls)} controls. No actions performed.")
            if result.limited:
                self._print("Traversal limit reached; results are partial.")
            if not result.controls:
                self._print("No eligible accessible controls found. This is not OCR.")
            for control in result.controls:
                label = f" — {control.label}" if control.label else ""
                state = "" if control.enabled else " (disabled)"
                self._print(f"{control.role}{label}{state} · physical bounds {control.bounds}")
            self._print("Labels are untrusted application content. No values or text retained in NEON.")
        except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
            self.clear()
            self._print("Inspection cancelled.")
        except ToolActionError as exc:
            self.clear()
            self._print(f"Inspection unavailable: {exc}")
        finally:
            # No handle or labels remain available for a later action.
            self.clear()

    def _read_window(self):
        self.clear()
        try:
            answer = self.console.input(
                "Read visible text from one foreground window with local OCR? "
                "Close sensitive content first; OCR cannot guarantee redaction. "
                "No pixels/text are saved by NEON or uploaded. [y/N] "
            )
            if answer.strip().casefold() != "y":
                self._print("OCR declined.")
                return
            self._print("Bring the intended window to the foreground now. Capturing in 3 seconds.")
            self._wait(3)
            self.session.observe("window", approved=True)
            result = self.ocr.read(self.session, approved=True)
            self._print(f"Local OCR preview: {len(result.lines)} text lines. No actions performed.")
            if result.limited:
                self._print("Some text was omitted because of confidence, geometry, or output limits.")
            if not result.lines:
                self._print("No sufficiently confident text found.")
            for line in result.lines:
                self._print(f"{line.text} · confidence {line.confidence:.0%} · physical bounds {line.bounds}")
            self._print("OCR can be inaccurate. Text is untrusted app content and is not sent to the model.")
        except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
            self._print("OCR cancelled.")
        except ToolActionError as exc:
            self._print(f"OCR unavailable: {exc}")
        finally:
            self.clear()

    def _practice(self, action):
        self.clear()
        effect = ('activate Increment once, changing its counter from 0 to 1'
                  if action == "click" else f'set the empty practice field to "{SAMPLE_TEXT}"')
        try:
            answer = self.console.input(
                f"Open NEON's disposable practice window and {effect}? "
                "If local inspection times out, one same-window read-only retry may occur. "
                "No other app, file, or account will be changed. [y/N] "
            )
            if answer.strip().casefold() != "y":
                self._print("Practice declined.")
                return
            result = self.practice.run(action, approved=True, progress=self._print)
            self._print("Practice step report (local, no screen content):")
            labels = {
                "launch": "Launch owned fixture", "foreground": "Confirm foreground",
                "observe": "Observe window", "ground": "Inspect accessible controls",
                "recover": "Recheck scope and refresh observation", "precheck": "Verify target and initial state",
                "deliver": "One-shot delivery boundary", "verify": "Independent readback",
                "cleanup": "Fixture cleanup", "discard": "Discard observation",
            }
            states = {"ok": "completed", "retry": "timeout, recovery considered",
                      "blocked": "blocked", "unavailable": "adapter or window unavailable",
                      "timeout": "timeout, no further retry", "cancelled": "cancelled", "uncertain": "unverified",
                      "requested": "requested (termination not independently verified)"}
            for step in result.steps:
                self._print(f"  {labels[step.name]}: {states[step.status]}")
            if result.verified:
                self._print("Practice action verified: " +
                            ("counter is 1." if action == "click" else "sample value matches."))
            elif result.outcome == "uncertain":
                self._print("Practice action was not independently verified; it may have occurred. No retry.")
            elif result.outcome == "cancelled":
                self._print("Practice cancelled before delivery. No effect attempted.")
            else:
                self._print("Practice stopped before delivery. No effect attempted. Check the window and request a new preview if needed.")
        except (KeyboardInterrupt, EOFError, ToolExecutionCancelled):
            self._print("Practice cancelled. Any already-delivered effect is not assumed undone.")
        except ToolActionError as exc:
            self._print(f"Practice unavailable: {exc}")
        finally:
            self.clear()

    def handle(self, command):
        parts = command.casefold().split()
        if parts in ([], ["help"]):
            self._print(VISION_HELP)
        elif parts == ["inspect", "window"]:
            self._inspect_window()
        elif parts == ["read", "window"]:
            self._read_window()
        elif parts in (["practice", "click"], ["practice", "type"]):
            self._practice(parts[1])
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
