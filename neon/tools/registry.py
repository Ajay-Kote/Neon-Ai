"""Register trusted local tools and publish their argument schemas."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from pydantic import BaseModel, JsonValue

from neon.llm.base import ToolDefinition
from neon.security.permissions import PermissionLevel


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    description: str
    argument_schema: type[BaseModel]
    handler: Callable[..., JsonValue]
    category: str
    permission: PermissionLevel
    enabled: bool = True

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=self.description,
            parameters=self.argument_schema.model_json_schema(),
        )


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(self, tool: RegisteredTool) -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", tool.name):
            raise ValueError("Use a tool name of up to 64 letters, digits, or underscores.")
        if tool.name in self._tools:
            raise ValueError(f"Tool {tool.name} is already registered.")
        self._tools[tool.name] = tool

    def tool(
        self,
        name: str,
        description: str,
        argument_schema: type[BaseModel],
        *,
        category: str,
        permission: PermissionLevel = PermissionLevel.CONFIRM,
        enabled: bool = True,
    ) -> Callable[[Callable[..., JsonValue]], Callable[..., JsonValue]]:
        def decorate(handler: Callable[..., JsonValue]) -> Callable[..., JsonValue]:
            self.register(RegisteredTool(
                name, description, argument_schema, handler, category, permission, enabled
            ))
            return handler

        return decorate

    def get(self, name: str) -> RegisteredTool | None:
        return self._tools.get(name)

    def discover(self) -> tuple[RegisteredTool, ...]:
        return tuple(self._tools.values())

    def set_enabled(self, name: str, enabled: bool) -> None:
        self._tools[name] = replace(self._tools[name], enabled=enabled)

    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(
            tool.definition() for tool in self.discover()
            if tool.enabled and tool.permission is not PermissionLevel.BLOCKED
        )
