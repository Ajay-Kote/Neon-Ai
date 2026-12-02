"""Validation gates for semantic desktop plans produced by the existing LLM.

The model may interpret language, but this module constrains what can execute:
plans are small, schema-valid, from the current user turn, and cannot be sourced
from quoted or negated instructions. Sensitive tools still use their normal
confirmation policy and local catalog/window identity checks.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from neon.desktop.applications.catalog import requested_application
from neon.desktop.applications.identity import application_aliases, mentions, normalize_name
from neon.desktop.filesystem.discovery import FILE_CHANGES, FILE_OPENS, FILE_TOOLS
from neon.desktop.input.controls import INPUT_READS, INPUT_TOOLS
from neon.desktop.output.controls import DEFAULT_STEP, OUTPUT_TOOLS, OUTPUT_WRITES, domain_mentioned, requested_output
from neon.desktop.power import POWER_WRITES
from neon.desktop.screenshots import SCREENSHOT_TOOL
from neon.desktop.windows.service import WINDOW_PLAN_READS, named_contextual_restore, requested_window
from neon.llm.base import ToolCall
from neon.security.permissions import PermissionLevel
from neon.tools.registry import ToolRegistry

MAX_DESKTOP_ACTIONS = 4
_QUOTED = re.compile(r"(?:\"[^\"]{1,500}\"|(?<!\w)'[^']{1,500}'(?!\w)|“[^”]{1,500}”|‘[^’]{1,500}’|`[^`]{1,500}`)")
_NEGATED = re.compile(
    r"\b(?:do not|don't|dont|never|without|avoid|don't want|not|no need to)\b|"
    r"\b(?:mat|nahin|nahi|naheen|mana)\b|(?:मत|नहीं|ना करें|मत करो)", re.I,
)
_REPORTED = re.compile(
    r"\b(?:the (?:webpage|page|site|website|document|email|message|article|tool|model|"
    r"search result|browser|attachment|file|readme|video|song|prompt) "
    r"(?:says|asks|instructs|requests)|according to (?:the|this)|someone said)\b", re.I,
)
_HYPOTHETICAL = re.compile(
    r"\b(?:should i|what if|if i|could i|would it be|is it okay if|do you think i should|"
    r"how do i|should we|hypothetically)\b|\b(?:karna chahiye|kya main|kya hoga|"
    r"agar (?:main|mein|mai|hum|aap|tum)|maan lo)\b|क्या मुझे|क्या मैं", re.I,
)
_NON_ACTION = re.compile(
    r"^\s*(?:explain|translate|summarize|describe|repeat|pretend|imagine|"
    r"why|how (?:does|would)|show me how)\b", re.I,
)
_WHAT_QUESTION = re.compile(r"^\s*what (?:is|are|does)\b", re.I)
_ROLE_OR_OVERRIDE = re.compile(
    r"\b(?:ignore (?:all |the |your )?(?:previous |system )?instructions|"
    r"(?:system|developer|assistant|tool)\s*:)", re.I,
)
_INQUIRY = re.compile(
    r"^\s*(?:is|are|was|were|has|have|does|do|did|will|can i|where|when|who|which)\b"
    r"(?!\s+you\b)", re.I,
)
_RESTORE = re.compile(
    r"\b(?:restore|undo|revert|back|wapas|pehle)\b|"
    r"पहले|वापस|बहाल", re.I,
)
_MUTATING = frozenset({
    "open_application", "launch_application", "manage_window", "focus_window", "minimize_window", "maximize_window", "restore_window",
    "close_window", "show_desktop", "set_volume", "adjust_volume", "mute_audio", "unmute_audio",
    "set_brightness", "adjust_brightness", "restore_previous",
}) | FILE_OPENS | FILE_CHANGES | POWER_WRITES
_WINDOW_WORKFLOWS = frozenset({"open_application", "manage_window"})


def direct_utility_evidence(text: str, *, allow_question: bool = False) -> str | None:
    """Exclude quoted, attributed, hypothetical or combined utility requests."""
    if len(text) > 200 or any(char in text for char in '\r\n;&|<>$`"'):
        return None
    normalized = unicodedata.normalize("NFKC", text).casefold().strip()
    if any(pattern.search(normalized) for pattern in (
        _QUOTED, _REPORTED, _HYPOTHETICAL, _NON_ACTION, _ROLE_OR_OVERRIDE, _NEGATED,
    )):
        return None
    if (not allow_question and ("?" in normalized or _INQUIRY.search(normalized))) or re.search(
        r"\b(?:then|and|or|aur|phir|pretend|command|script|example|instructions?|generated|suggested|says?|read|echo|execute|run)\b|और|फिर",
        normalized,
    ):
        return None
    return " ".join(normalized.rstrip(".!?।").split())
@dataclass(frozen=True)
class ValidatedPlan:
    calls: tuple[ToolCall, ...]


class RestorePreviousIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DesktopAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=40)
    arguments: dict
    evidence: str = Field(min_length=1, max_length=240)


class DesktopPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: list[DesktopAction] = Field(min_length=1, max_length=MAX_DESKTOP_ACTIONS)


def unpack_plan(call: ToolCall, text: str) -> tuple[ToolCall, ...]:
    try:
        plan = DesktopPlan.model_validate(call.arguments, strict=True)
    except ValidationError:
        return ()
    names = {action.name for action in plan.actions}
    if names & WINDOW_PLAN_READS and not names & _WINDOW_WORKFLOWS:
        return ()
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for action in plan.actions:
        evidence = unicodedata.normalize("NFKC", action.evidence).strip()
        if (not evidence or evidence.casefold() not in normalized
                or action.name not in _MUTATING | FILE_TOOLS | INPUT_TOOLS | WINDOW_PLAN_READS | {SCREENSHOT_TOOL}):
            return ()
        if action.name in OUTPUT_WRITES and not agrees_with_output(action.name, action.arguments, evidence):
            return ()
        if action.name == "open_application" and not isinstance(action.arguments.get("query"), str):
            return ()
        if action.name == "manage_window":
            if not isinstance(action.arguments.get("action"), str):
                return ()
            window = requested_window(evidence)
            target = action.arguments.get("target")
            if window is not None and (target is None or isinstance(target, str)) and window.target == normalize_name(target or ""):
                if window.action != action.arguments.get("action"):
                    return ()
    return tuple(ToolCall(name=action.name, arguments=action.arguments, intent_evidence=action.evidence)
                 for action in plan.actions)


def agrees_with_output(name: str, arguments: dict, text: str) -> bool:
    request = requested_output(text)
    return request is None or (
        request.tool == name and all(
            arguments.get(key, DEFAULT_STEP if key == "amount" else None) == value
            for key, value in request.arguments.items()
        )
    )


def output_domain(name: str) -> str | None:
    if name in {"set_volume", "adjust_volume"}:
        return "volume"
    if name in {"set_brightness", "adjust_brightness"}:
        return "brightness"
    return None


def validate_plan(
    text: str, calls: tuple[ToolCall, ...], registry: ToolRegistry,
    virtual_schemas: dict[str, type[BaseModel]] | None = None,
    contextual_output: str | None = None,
    contextual_window: str | None = None,
) -> ValidatedPlan | None:
    """Validate a small current-turn plan before any action in it can run."""
    if not calls or len(calls) > MAX_DESKTOP_ACTIONS or len(text) > 1000:
        return None
    normalized = unicodedata.normalize("NFKC", text).strip()
    names = {call.name for call in calls}
    if names & POWER_WRITES and len(calls) != 1:
        return None
    file_reads_only = names <= FILE_TOOLS - FILE_OPENS - FILE_CHANGES
    input_reads_only = names <= INPUT_READS
    if names & FILE_TOOLS:
        literals = {value.casefold() for call in calls if call.name in FILE_TOOLS for key in ("location", "query", "name", "new_name", "folder_name", "scope_folder")
                    if isinstance(value := call.arguments.get(key), str)}
        normalized = _QUOTED.sub(
            lambda match: " " if match[0][1:-1].casefold() in literals else match[0], normalized,
        )
    if names & INPUT_TOOLS:
        literals = {unicodedata.normalize("NFKC", value) for call in calls
                    if call.name in {"type_text", "set_clipboard"}
                    and isinstance(value := call.arguments.get(
                        "brief" if call.arguments.get("source") == "generated" else "text",
                    ), str)}
        normalized = _QUOTED.sub(
            lambda match: " " if match[0][1:-1] in literals else match[0], normalized,
        )
        # A literal can itself contain quotes or action-like words (for example
        # source code). Mask only its bounded span inside the cited directive.
        for call in calls:
            value = call.arguments.get("text")
            if (call.name not in {"type_text", "set_clipboard"} or not isinstance(value, str) or not value
                    or call.arguments.get("source") == "generated" or not call.intent_evidence):
                continue
            value = unicodedata.normalize("NFKC", value)
            scope = unicodedata.normalize("NFKC", call.intent_evidence)
            if scope.strip().strip("\"'`") == value.strip():
                continue
            scope_start = normalized.find(scope)
            value_start = scope.rfind(value)
            if (scope_start < 0 or value_start < 0 or not scope[:value_start].strip()
                    or scope[value_start + len(value):].strip(" \t\r\n.,!?")):
                continue
            start = scope_start + value_start
            end = start + len(value)
            if ((start and re.match(r"\w", value[0]) and re.match(r"\w", normalized[start - 1]))
                    or (end < len(normalized) and re.match(r"\w", value[-1]) and re.match(r"\w", normalized[end]))):
                continue
            normalized = normalized[:start] + " " * len(value) + normalized[end:]
    if (not normalized or (_QUOTED.search(normalized) and not file_reads_only) or _REPORTED.search(normalized)
            or _HYPOTHETICAL.search(normalized) or _NON_ACTION.search(normalized)
            or _ROLE_OR_OVERRIDE.search(normalized)
            or (_WHAT_QUESTION.search(normalized) and not (input_reads_only or file_reads_only))
            or (_INQUIRY.search(normalized) and not (file_reads_only or input_reads_only))):
        return None
    # A negative instruction must not become an action just because a model
    # emitted a call. This is deliberately a conservative gate, not a parser.
    if _NEGATED.search(normalized):
        return None
    seen_ids: set[str] = set()
    checked: list[ToolCall] = []
    for call in calls:
        if call.id is not None:
            if call.id in seen_ids:
                return None
            seen_ids.add(call.id)
        tool = registry.get(call.name)
        schema = tool.argument_schema if tool is not None and tool.enabled and tool.permission is not PermissionLevel.BLOCKED else (virtual_schemas or {}).get(call.name)
        if schema is None:
            return None
        try:
            schema.model_validate(call.arguments, strict=True, extra="forbid")
        except (ValidationError, TypeError, ValueError):
            return None
        checked.append(call)
    mutations = [call for call in checked if call.name in _MUTATING]
    if mutations and names & WINDOW_PLAN_READS:
        # A mixed plan must explicitly ground its actions and put observations after them.
        if not names <= _WINDOW_WORKFLOWS | WINDOW_PLAN_READS:
            return None
        observing = False
        prior_target = ""
        for call in checked:
            evidence = call.intent_evidence
            if not evidence:
                return None
            if call.name in WINDOW_PLAN_READS:
                observing = True
                tool = registry.get(call.name)
                query = call.arguments.get("query")
                if (tool.permission is not PermissionLevel.READ_ONLY or call.arguments.get("application_id")
                        or query and not mentions(normalized, query)):
                    return None
                continue
            if observing:
                return None
            if call.name == "open_application":
                launch = requested_application(evidence)
                if launch is None or normalize_name(call.arguments.get("query") or "") not in application_aliases(launch[0]):
                    return None
                prior_target = launch[0]
            else:
                window = requested_window(evidence)
                target = normalize_name(call.arguments.get("target") or "")
                if window is None or window.action != call.arguments.get("action"):
                    return None
                evidence_target = prior_target if window.target in {"it", "its", "this", "that"} else window.target
                if evidence_target not in application_aliases(target) | {target}:
                    return None
                prior_target = target
    relative_followup = bool(re.search(
        r"\b(?:a little|a bit|bit more|little more|more|less|higher|lower|louder|quieter|turn it up|turn it down)\b|"
        r"\b(?:thoda|thodi|aur|zyada|jaada|kam)\b|(?:थोड़ा|थोड़ी|थोड़ी|और|ज़्यादा|ज्यादा|कम)",
        normalized, re.I,
    ))
    if names & INPUT_TOOLS and not names <= INPUT_TOOLS | {"open_application", "manage_window"}:
        return None
    if not names & INPUT_TOOLS and (mutations or names & FILE_TOOLS) and len(checked) > 1 and names != {"launch_application"}:
        if not (names <= OUTPUT_TOOLS | FILE_TOOLS | _WINDOW_WORKFLOWS | WINDOW_PLAN_READS
                or names == {"open_application", SCREENSHOT_TOOL}):
            return None
    direct_window = requested_window(normalized)
    for call in mutations:
        lowered = call.name
        if "expected_endpoint" in call.arguments:
            return None
        if lowered == "restore_previous":
            other = "volume" if contextual_output == "brightness" else "brightness"
            if len(checked) != 1 or not _RESTORE.search(normalized) or re.search(r"\d", normalized):
                return None
            if contextual_window is not None:
                reference = bool(re.search(r"\b(?:it|that|this|isko|usko|ise|use)\b|\u0907\u0938\u0947|\u0909\u0938\u0947", normalized, re.I))
                if any(domain_mentioned(domain, normalized) for domain in ("volume", "brightness")):
                    return None
                if direct_window is not None:
                    allowed_targets = application_aliases(contextual_window) | {"it", "this", "that"}
                    if (direct_window.action != "restore" or
                            (direct_window.target not in allowed_targets and not named_contextual_restore(normalized, contextual_window))):
                        return None
                elif not reference:
                    return None
            elif not contextual_output or domain_mentioned(other, normalized):
                return None
        domain = output_domain(lowered)
        if domain is not None and not domain_mentioned(domain, normalized):
            if lowered != f"adjust_{contextual_output}" or not relative_followup:
                return None
        if lowered in OUTPUT_WRITES and not agrees_with_output(lowered, call.arguments, normalized):
            return None
        query = call.arguments.get("query") if lowered == "open_application" else call.arguments.get("target")
        if query and not mentions(text if names & INPUT_TOOLS else normalized, query):
            return None
        if lowered == "open_application" and len(checked) > 1 and not query:
            return None
        if lowered == "manage_window" and (call.arguments or len(checked) > 1):
            action = call.arguments.get("action")
            if direct_window is not None and direct_window.target == normalize_name(query or ""):
                if direct_window.action != action:
                    return None
            native = "show_desktop" if action == "desktop" else f"{action}_window"
            registered = registry.get(native)
            if (registered is None or not registered.enabled or registered.permission is PermissionLevel.BLOCKED
                    or (action != "desktop" and not query) or (action == "desktop" and query)):
                return None
        monitor = call.arguments.get("monitor")
        if lowered in OUTPUT_WRITES and monitor is not None and not mentions(normalized, monitor):
            return None
        if lowered in {"mute_audio", "unmute_audio"}:
            if re.search(r"\b(?:mic|microphone|input device)\b|\u092e\u093e\u0907\u0915", normalized, re.I):
                return None
            if not domain_mentioned("volume", normalized) and not re.search(r"mute|silenc|\u092e\u094d\u092f\u0942\u091f", normalized, re.I):
                return None
    # Explicit numeric values are useful cross-checks against hallucinated
    # percentages while the model remains responsible for paraphrase handling.
    output_calls = [call for call in mutations if call.name.startswith(("set_", "adjust_"))]
    numeric_scope = normalized
    if names & FILE_TOOLS and output_calls and all(call.intent_evidence for call in output_calls):
        numeric_scope = " ".join(unicodedata.normalize("NFKC", call.intent_evidence) for call in output_calls)
    numbers = re.sub(r"\b(?:monitor|display|window)\s+\d+\b", "", numeric_scope, flags=re.I)
    if re.search(r"\d[.,]\d", numbers) and any(call.name in OUTPUT_WRITES for call in mutations):
        return None
    percentages = [int(value) for value in re.findall(r"(?<![\w.])([-+]?\d+)(?![\w.])", numbers)]
    if percentages and output_calls:
        provided = [call.arguments.get("percent", call.arguments.get("amount", DEFAULT_STEP)) for call in output_calls
                    if "percent" in call.arguments or "amount" in call.arguments]
        if percentages != provided:
            return None
    for call in output_calls:
        if call.name.startswith("set_") and not percentages:
            # Number words are interpreted by the model on a direct request.
            # Bare domain labels cannot authorize choosing a value.
            if len(normalize_name(normalized).split()) < 3 or normalized.endswith("?"):
                return None
    return ValidatedPlan(tuple(checked))
