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
    CONFIRM = "confirm"
    BLOCKED = "blocked"


class PermissionPolicy:
    def __init__(
        self, confirm: Callable[[RegisteredTool, BaseModel], bool] | None = None
    ) -> None:
        self._confirm = confirm

    def allows(self, tool: RegisteredTool, arguments: BaseModel) -> bool:
        if tool.permission is PermissionLevel.READ_ONLY:
            return True
        if tool.permission is PermissionLevel.CONFIRM and self._confirm is not None:
            with measure("Typed confirmation"):
                return self._confirm(tool, arguments) is True
        return False
