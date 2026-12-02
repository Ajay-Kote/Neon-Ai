"""Register trusted local tools and publish their argument schemas."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import RLock

from pydantic import BaseModel, JsonValue

from neon.intent.router import TOOL_CAPABILITIES
from neon.llm.base import ToolDefinition
from neon.security.permissions import PermissionLevel

_WORKFLOW_NAMES = frozenset({"open_application", "manage_window", "desktop_plan", "restore_previous"})


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    description: str
    argument_schema: type[BaseModel]
    handler: Callable[..., JsonValue]
    category: str
    permission: PermissionLevel
    enabled: bool = True
    confirmation_label: Callable[[BaseModel], str | None] | None = None
    request_permission: Callable[..., tuple[PermissionLevel, str | None]] | None = None
    capabilities: frozenset[str] = frozenset()
    requires_request_evidence: bool = False
    allows_low_risk_exception: bool = False

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=self.description,
            parameters=self.argument_schema.model_json_schema(),
        )


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}
        self._definitions: dict[str, ToolDefinition] = {}
        self._visible_definitions: tuple[ToolDefinition, ...] | None = None
        self._lock = RLock()

    @staticmethod
    def _visible(tool: RegisteredTool) -> bool:
        return tool.enabled and tool.permission is not PermissionLevel.BLOCKED

    def _validate_capabilities(self, tool: RegisteredTool) -> None:
        if not isinstance(tool.capabilities, frozenset) or not tool.capabilities <= TOOL_CAPABILITIES:
            raise ValueError(f"Tool {tool.name} has invalid capability mappings.")
        if self._visible(tool) and not tool.capabilities:
            raise ValueError(f"Provider-visible tool {tool.name} requires a capability mapping.")

    def register(self, tool: RegisteredTool) -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", tool.name):
            raise ValueError("Use a tool name of up to 64 letters, digits, or underscores.")
        if tool.name in _WORKFLOW_NAMES:
            raise ValueError(f"Tool name {tool.name} is reserved for a workflow.")
        with self._lock:
            if tool.name in self._tools:
                raise ValueError(f"Tool {tool.name} is already registered.")
            self._validate_capabilities(tool)
            self._tools[tool.name] = tool
            self._visible_definitions = None

    def tool(
        self,
        name: str,
        description: str,
        argument_schema: type[BaseModel],
        *,
        category: str,
        permission: PermissionLevel = PermissionLevel.CONFIRM,
        enabled: bool = True,
        confirmation_label: Callable[[BaseModel], str | None] | None = None,
        request_permission: Callable[..., tuple[PermissionLevel, str | None]] | None = None,
        capabilities: frozenset[str] = frozenset(),
        requires_request_evidence: bool = False,
        allows_low_risk_exception: bool = False,
    ) -> Callable[[Callable[..., JsonValue]], Callable[..., JsonValue]]:
        def decorate(handler: Callable[..., JsonValue]) -> Callable[..., JsonValue]:
            self.register(RegisteredTool(
                name, description, argument_schema, handler, category, permission, enabled,
                confirmation_label, request_permission, capabilities,
                requires_request_evidence, allows_low_risk_exception,
            ))
            return handler

        return decorate

    def get(self, name: str) -> RegisteredTool | None:
        with self._lock:
            return self._tools.get(name)

    def discover(self) -> tuple[RegisteredTool, ...]:
        with self._lock:
            return tuple(self._tools.values())

    def set_enabled(self, name: str, enabled: bool) -> None:
        with self._lock:
            current = self._tools[name]
            if current.enabled == enabled:
                return
            updated = replace(current, enabled=enabled)
            self._validate_capabilities(updated)
            self._tools[name] = updated
            self._visible_definitions = None

    def definitions(self) -> tuple[ToolDefinition, ...]:
        with self._lock:
            if self._visible_definitions is None:
                visible = []
                for tool in self._tools.values():
                    if self._visible(tool):
                        if tool.name not in self._definitions:
                            self._definitions[tool.name] = tool.definition().model_copy(deep=True)
                        visible.append(self._definitions[tool.name])
                self._visible_definitions = tuple(visible)
            snapshot = self._visible_definitions
        # A frozen ToolDefinition still contains mutable dictionaries and lists.
        return tuple(tool.model_copy(deep=True) for tool in snapshot)
