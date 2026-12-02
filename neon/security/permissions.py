"""User authorization policy for local tool execution."""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from typing import TYPE_CHECKING

from pydantic import BaseModel
from neon.utils.timing import measure

if TYPE_CHECKING:
    from neon.tools.registry import RegisteredTool


class PermissionLevel(str, Enum):
    READ_ONLY = "read_only"
    LOW_RISK = "low_risk"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


class PermissionPolicy:
    def __init__(
        self, confirm: Callable[[RegisteredTool, BaseModel], bool] | None = None, *, confirm_low_risk: bool = False,
    ) -> None:
        self._confirm = confirm
        self._confirm_low_risk = confirm_low_risk

    @property
    def can_confirm(self) -> bool:
        return self._confirm is not None

    def effective_level(self, tool: RegisteredTool, level: PermissionLevel | None) -> PermissionLevel:
        if (not isinstance(tool.permission, PermissionLevel) or tool.permission is PermissionLevel.BLOCKED
                or level is PermissionLevel.BLOCKED):
            return PermissionLevel.BLOCKED
        if level is None:
            return PermissionLevel.CONFIRM if tool.permission is PermissionLevel.LOW_RISK else tool.permission
        if not isinstance(level, PermissionLevel):
            return PermissionLevel.BLOCKED
        if tool.permission is PermissionLevel.CONFIRM:
            if level is PermissionLevel.LOW_RISK and tool.allows_low_risk_exception and not self._confirm_low_risk:
                return PermissionLevel.LOW_RISK
            return PermissionLevel.CONFIRM
        if tool.permission is PermissionLevel.LOW_RISK and level is PermissionLevel.READ_ONLY:
            return PermissionLevel.LOW_RISK
        return level

    def allows(
        self, tool: RegisteredTool, arguments: BaseModel, *,
        level: PermissionLevel | None = None, defer_confirmation: bool = False,
    ) -> bool:
        level = self.effective_level(tool, level)
        if level in (PermissionLevel.READ_ONLY, PermissionLevel.LOW_RISK):
            return True
        if level is PermissionLevel.CONFIRM and self._confirm is not None and not defer_confirmation:
            with measure("Typed confirmation"):
                return self._confirm(tool, arguments) is True
        return False
