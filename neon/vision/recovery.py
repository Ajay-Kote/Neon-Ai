"""Privacy-preserving step outcomes for the owned practice preview.

No arbitrary app data, exception text, handles, pixels, or model instructions
are retained. A delivery boundary is conservative: once entered, an effect
may have happened even if the native adapter rejects or times out.
"""

from dataclasses import dataclass
from typing import Literal

from neon.tools.execution import ToolActionError

Step = Literal["launch", "foreground", "observe", "ground", "recover", "precheck",
               "deliver", "verify", "cleanup", "discard"]
StepStatus = Literal["ok", "retry", "blocked", "unavailable", "timeout", "cancelled", "uncertain", "requested"]
Outcome = Literal["verified", "not_delivered", "cancelled", "uncertain"]


class ReadingTimeout(ToolActionError):
    """Only an actual isolated read-worker deadline is eligible for recovery."""

    def __init__(self):
        super().__init__("Screen reading timed out; no results retained.", status="unverified")


@dataclass(frozen=True)
class PracticeStep:
    name: Step
    status: StepStatus


@dataclass(frozen=True)
class PracticeResult:
    action: Literal["click", "type"]
    outcome: Outcome
    steps: tuple[PracticeStep, ...]

    @property
    def verified(self) -> bool:
        return self.outcome == "verified"
