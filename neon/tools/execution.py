"""Validate and authorize model requests before invoking local tool handlers."""

import json
from collections.abc import Callable
from contextvars import ContextVar, copy_context
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import JsonValue, TypeAdapter, ValidationError

from neon.llm.base import ProviderError, ToolCall, ToolResult
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.registry import ToolRegistry
from neon.utils.timing import measure, note

Outcome = Literal[
    "unknown", "disabled", "invalid_arguments", "denied", "duplicate", "started", "succeeded",
    "failed", "unsupported", "cancelled", "unverified",
]
AuditWriter = Callable[..., None]
JSON_VALUE = TypeAdapter(JsonValue)
_cancellation: ContextVar[Callable[[], None] | None] = ContextVar("tool_cancellation", default=None)
_attempted: ContextVar[set[tuple[str, str]] | None] = ContextVar("tool_attempted_actions", default=None)


class ToolExecutionCancelled(Exception):
    def __init__(self, details: JsonValue = None) -> None:
        super().__init__("Tool execution was cancelled.")
        self.details = details


def check_tool_cancellation() -> None:
    if (check := _cancellation.get()) is not None:
        try:
            check()
        except Exception as exc:
            raise ToolExecutionCancelled from exc


def claim_tool_identity(namespace: str, identity: str) -> None:
    """Reject a repeated side effect after a handler resolves its canonical target."""
    attempts = _attempted.get()
    if attempts is not None:
        key = namespace, identity
        if key in attempts:
            raise ToolActionError("This target was already attempted in the current turn.", status="duplicate")
        attempts.add(key)


@dataclass(frozen=True)
class ToolAuditContext:
    turn_id: str
    request_id: str | None
    provider: str | None
    model: str | None
    origin: Literal["provider", "freshness_check", "application_clarification", "contextual_restore", "local_observation"] = "provider"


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


class ToolActionError(Exception):
    """A tool could not complete or verify its action, with display-safe details."""

    def __init__(
        self, message: str, *, status: Literal["failed", "unverified", "invalid_parameters", "unsupported", "duplicate"],
        details: JsonValue = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.details = details


class ToolUnsupported(ToolActionError):
    def __init__(self, message: str, details: JsonValue = None) -> None:
        super().__init__(message, status="unsupported", details=details)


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

    def audit_rejected_plan(self, calls: tuple[ToolCall, ...], *, context: ToolAuditContext | None = None) -> None:
        """Record a plan rejected before dispatch, without persisting its arguments."""
        for call in calls:
            execution_id = uuid4().hex
            if context is not None or isinstance(self._audit, JsonlToolAudit):
                self._audit(call.name, "denied", context=context, execution_id=execution_id)
            else:
                self._audit(call.name, "denied")

    def execute(self, call: ToolCall, *, context: ToolAuditContext | None = None,
                attempted_actions: set[tuple[str, str]] | None = None,
                check_cancelled: Callable[[], None] | None = None,
                request_text: str | None = None, voice_turn: bool = False,
                on_authorized: Callable[[str], None] | None = None,
                semantic_intent: bool = False) -> ToolResult:
        with measure("Tool call"):
            start = perf_counter()
            # Keep prepared authorization state local to this execution, including during nested calls.
            return copy_context().run(self._execute, call, context, attempted_actions, check_cancelled, start,
                                      request_text, voice_turn, on_authorized, semantic_intent)

    def _execute(self, call: ToolCall, context: ToolAuditContext | None,
                 attempted_actions: set[tuple[str, str]] | None,
                 check_cancelled: Callable[[], None] | None, start: float,
                 request_text: str | None, voice_turn: bool, on_authorized: Callable[[str], None] | None,
                 semantic_intent: bool) -> ToolResult:
        tool = self.registry.get(call.name)
        execution_id = uuid4().hex

        def audit(outcome: Outcome) -> None:
            if outcome != "started":
                note("Tool outcome", outcome)
            name = tool.name if tool else None
            if context is not None or isinstance(self._audit, JsonlToolAudit):
                self._audit(name, outcome, context=context, execution_id=execution_id)
            else:
                self._audit(name, outcome)

        def reject(outcome: Outcome, reason: str, *, status="failed", value=None) -> ToolResult:
            audit(outcome)
            return ToolResult(
                name=call.name, id=call.id, ok=False, error=reason, status=status, value=value,
                duration_ms=(perf_counter() - start) * 1000,
            )

        def checkpoint() -> ToolResult | None:
            if check_cancelled is not None:
                try:
                    check_cancelled()
                except Exception:
                    return reject("cancelled", "Tool execution was cancelled.", status="cancelled")
            return None

        if tool is None:
            return reject("unknown", "Unknown tool.")
        if not tool.enabled:
            return reject("disabled", "Tool is disabled.")
        if not isinstance(tool.permission, PermissionLevel) or tool.permission is PermissionLevel.BLOCKED:
            return reject("denied", "Tool execution was not authorized.", status="permission_denied")
        try:
            arguments = tool.argument_schema.model_validate_json(
                json.dumps(call.arguments, allow_nan=False), strict=True, extra="forbid"
            )
        except (ValidationError, TypeError, ValueError, RecursionError):
            return reject("invalid_arguments", "Tool arguments failed schema validation.", status="invalid_parameters")
        if (cancelled := checkpoint()) is not None:
            return cancelled
        action = None
        tracks_attempt = tool.permission in (PermissionLevel.CONFIRM, PermissionLevel.LOW_RISK)
        if attempted_actions is not None:
            action = (tool.name, json.dumps(arguments.model_dump(mode="json"), sort_keys=True, ensure_ascii=False))
            if tracks_attempt and action in attempted_actions:
                return reject("duplicate", "This action was already attempted in the current turn. It was not repeated.",
                              status="duplicate")
        requires_evidence = tool.requires_request_evidence or tool.request_permission is not None
        if (type(voice_turn) is not bool or type(semantic_intent) is not bool
                or (requires_evidence and (
                    not isinstance(request_text, str) or not request_text.strip()
                    or not callable(tool.request_permission)
                ))):
            return reject("denied", "Required authorization evidence or context is unavailable.",
                          status="permission_denied")

        dynamic_level = None
        action_name = None
        defer = voice_turn
        with measure("Permission check", tool.name):
            permission_token = _cancellation.set(check_cancelled)
            try:
                permission_arguments = arguments.model_copy(deep=True)
                if requires_evidence:
                    decision = tool.request_permission(permission_arguments, request_text, semantic_intent)
                    if not isinstance(decision, tuple) or len(decision) != 2:
                        raise ValueError("Invalid permission decision.")
                    dynamic_level, action_name = decision
                    if (not isinstance(dynamic_level, PermissionLevel)
                            or (action_name is not None and not isinstance(action_name, str))
                            or permission_arguments != arguments):
                        raise ValueError("Invalid permission decision.")
                level = self._permissions.effective_level(tool, dynamic_level)
                tracks_attempt = tracks_attempt or level in (PermissionLevel.CONFIRM, PermissionLevel.LOW_RISK)
                duplicate = tracks_attempt and action is not None and action in attempted_actions
                allowed = not duplicate and self._permissions.allows(
                    tool, permission_arguments, level=dynamic_level, defer_confirmation=defer,
                )
                if permission_arguments != arguments:
                    raise ValueError("Confirmation changed the authorized arguments.")
            except ToolExecutionCancelled as exc:
                return reject("cancelled", str(exc), status="cancelled", value=exc.details)
            except ToolActionError as exc:
                outcome = "invalid_arguments" if exc.status == "invalid_parameters" else exc.status
                return reject(outcome, str(exc), status=exc.status, value=exc.details)
            except Exception:
                return reject("denied", "Tool authorization failed.", status="permission_denied")
            finally:
                _cancellation.reset(permission_token)
        if (cancelled := checkpoint()) is not None:
            return cancelled
        if duplicate:
            return reject("duplicate", "This action was already attempted in the current turn. It was not repeated.",
                          status="duplicate")
        if not allowed:
            if level is PermissionLevel.CONFIRM and (defer or not self._permissions.can_confirm):
                value = None
                if action_name:
                    value = {"preview": action_name} if tool.category == "filesystem" else {"application": {"name": action_name}}
                return reject("denied", "Tool execution requires explicit typed confirmation.",
                              status="confirmation_required", value=value)
            if tool.request_permission is not None and level is PermissionLevel.BLOCKED:
                reason = {
                    "filesystem": "The current request did not authorize this file or directory.",
                    "input": "The current request did not authorize this input operation.",
                    "power": "The current request did not authorize this power operation.",
                }.get(tool.category, "The current request did not authorize this exact action and target.")
                return reject("denied", reason,
                              status="permission_denied", value={"reason": "request_mismatch"})
            return reject("denied", "Tool execution was not authorized.", status="permission_denied")

        audit("started")
        if (cancelled := checkpoint()) is not None:
            return cancelled
        if on_authorized is not None:
            try:
                on_authorized(action_name or tool.name)
            except Exception:
                note("Action announcement", "Feedback unavailable", failed=True)
            if (cancelled := checkpoint()) is not None:
                return cancelled
        if self.registry.get(tool.name) is not tool:
            return reject("denied", "Tool availability changed during authorization.", status="permission_denied")
        if tracks_attempt and action is not None:
            if action in attempted_actions:
                return reject("duplicate", "This action was already attempted in the current turn. It was not repeated.",
                              status="duplicate")
            attempted_actions.add(action)
        try:
            try:
                kwargs = {name: getattr(arguments, name) for name in tool.argument_schema.model_fields}
                token = _cancellation.set(check_cancelled)
                attempts_token = _attempted.set(attempted_actions)
                try:
                    with measure("Tool handler"):
                        raw_value = tool.handler(**kwargs)
                finally:
                    _attempted.reset(attempts_token)
                    _cancellation.reset(token)
            except ToolExecutionCancelled as exc:
                raw_value, error = exc.details, str(exc)
                status, outcome = "cancelled", "cancelled"
            except ToolActionError as exc:
                raw_value = exc.details
                error = str(exc)
                status = exc.status
                outcome = "invalid_arguments" if status == "invalid_parameters" else status
            else:
                error = None
                status, outcome = "success", "succeeded"
            value = JSON_VALUE.validate_python(raw_value, strict=True)
            json.dumps(value, allow_nan=False)
        except Exception:
            value, error = None, "Tool execution failed."
            status, outcome = "failed", "failed"
        result = ToolResult(
            name=call.name, id=call.id, ok=status == "success", value=value, error=error, status=status,
            duration_ms=(perf_counter() - start) * 1000,
        )
        try:
            audit(outcome)
        except Exception:
            raise ToolAuditError(result) from None
        return result
