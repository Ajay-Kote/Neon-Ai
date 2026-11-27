"""Validate and authorize model requests before invoking local tool handlers."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import JsonValue, TypeAdapter, ValidationError

from neon.llm.base import ProviderError, ToolCall, ToolResult
from neon.security.permissions import PermissionPolicy
from neon.tools.registry import ToolRegistry

Outcome = Literal["unknown", "disabled", "invalid_arguments", "denied", "started", "succeeded", "failed"]
AuditWriter = Callable[..., None]
JSON_VALUE = TypeAdapter(JsonValue)


@dataclass(frozen=True)
class ToolAuditContext:
    turn_id: str
    request_id: str | None
    provider: str | None
    model: str | None
    origin: Literal["provider", "freshness_check"] = "provider"


class JsonlToolAudit:
    def __init__(self, path: Path) -> None:
        self._path = path

    def __call__(
        self, tool_name: str | None, outcome: Outcome, *,
        context: ToolAuditContext | None = None, execution_id: str | None = None,
    ) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool_name,
            "outcome": outcome,
            "execution_id": execution_id,
        }
        if context is not None:
            record.update(asdict(context))
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
        except OSError:
            raise ProviderError("Could not write the tool execution log. Check the logs directory.") from None


class ToolAuditError(ProviderError):
    """An execution outcome exists even though writing the audit failed."""

    def __init__(self, result: ToolResult) -> None:
        super().__init__("Could not write the tool execution outcome.")
        self.result = result


class ToolExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        permissions: PermissionPolicy,
        audit: AuditWriter,
    ) -> None:
        self.registry = registry
        self._permissions = permissions
        self._audit = audit

    def execute(self, call: ToolCall, *, context: ToolAuditContext | None = None) -> ToolResult:
        tool = self.registry.get(call.name)
        execution_id = uuid4().hex

        def audit(outcome: Outcome) -> None:
            name = tool.name if tool else None
            if context is not None or isinstance(self._audit, JsonlToolAudit):
                self._audit(name, outcome, context=context, execution_id=execution_id)
            else:
                self._audit(name, outcome)

        def reject(outcome: Outcome, reason: str) -> ToolResult:
            audit(outcome)
            return ToolResult(name=call.name, id=call.id, ok=False, error=reason)

        if tool is None:
            return reject("unknown", "Unknown tool.")
        if not tool.enabled:
            return reject("disabled", "Tool is disabled.")
        try:
            arguments = tool.argument_schema.model_validate_json(
                json.dumps(call.arguments, allow_nan=False), strict=True, extra="forbid"
            )
        except (ValidationError, TypeError, ValueError, RecursionError):
            return reject("invalid_arguments", "Tool arguments failed schema validation.")
        if not self._permissions.allows(tool, arguments):
            return reject("denied", "Tool execution was not authorized.")

        audit("started")
        try:
            kwargs = {name: getattr(arguments, name) for name in tool.argument_schema.model_fields}
            value = JSON_VALUE.validate_python(tool.handler(**kwargs), strict=True)
            json.dumps(value, allow_nan=False)
        except Exception:
            result = ToolResult(name=call.name, id=call.id, ok=False, error="Tool execution failed.")
        else:
            result = ToolResult(name=call.name, id=call.id, ok=True, value=value)
        try:
            audit("succeeded" if result.ok else "failed")
        except ProviderError:
            raise ToolAuditError(result) from None
        return result
