"""Validated Windows power operations and power-plan queries."""

import ctypes
import re
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from neon.desktop.applications.identity import mentions, normalize_name
from neon.desktop.platform import detect_platform
from neon.desktop.terminal import (
    PLAN_GUID, TERMINAL_TOOL, DiagnosticArguments, diagnostic_permission, run_system_utility, run_terminal_diagnostic,
)
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolExecutionCancelled, ToolUnsupported, check_tool_cancellation
from neon.tools.readings import reading_language

POWER_WRITES = frozenset({"lock_workstation", "request_power_action", "set_power_plan"})
UTILITY_TOOLS = POWER_WRITES | {"list_power_plans", "get_active_power_plan", TERMINAL_TOOL}
_OPERATIONS = {
    "lock": r"lock|लॉक",
    "sleep": r"sleep|standby|स्लीप",
    "hibernate": r"hibernate|hibernation|हाइबरनेट",
    "shutdown": r"shut\s*down|power off|band|बंद",
    "restart": r"restart|reboot|रीस्टार्ट|रिस्टार्ट",
    "sign_out": r"(?:sign|log)\s*out|log\s*off|साइन आउट|लॉग आउट|लॉग ऑफ",
}
_POWER_FILLERS = frozenset("""
    please neon can could would you put go to into in the this my me for computer laptop pc workstation
    machine device screen system mode now it session current lock workstation power off of windows
    mera mere meri apna apne ko mein me abhi kar karo kardo do dalo daalo daal dijiye karna band
    मेरा मेरे मेरी अपने को में अभी कर करो दो डाल दो डालो दीजिए कंप्यूटर कम्प्यूटर लैपटॉप पीसी सिस्टम स्क्रीन मोड
""".split())
_SWITCH = re.compile(r"\b(?:switch|set|change|select|activate|karo|kar do|daalo)\b|बदल|करो|चुनो|लगाओ")
_SCHEME = re.compile(rf"(?i)(?<![\w-])(?P<guid>{PLAN_GUID})\s*\((?P<name>[^\r\n]{{1,80}})\)\s*(?P<active>\*)?\s*$")
_PLAN_FILLERS = frozenset("""
    please can could would you switch set change select activate to the my computer laptop pc system windows
    power plan scheme mode now on me karo kar do daalo ko mein par se abhi
    पावर प्लान मोड को पर में बदल दो करो चुनो लगाओ अभी
""".split())
_PLAN_ALIASES = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": ("balanced", "बैलेंस्ड", "संतुलित"),
    "a1841308-3541-4fab-bc81-f71556f20b4a": ("power saver", "पावर सेवर"),
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": ("high performance", "हाई परफॉर्मेंस"),
}
_approved_plan: ContextVar[tuple[str, str] | None] = ContextVar("approved_power_plan", default=None)
_shutdown_privilege_lock = Lock()


class PowerArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["sleep", "hibernate", "shutdown", "restart", "sign_out"]


class PlanArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: str = Field(min_length=1, max_length=80, description="Exact available plan name or plan GUID named by the user.")


def _requested_operation(operation, text):
    from neon.desktop.intents import direct_utility_evidence

    evidence = direct_utility_evidence(text)
    if not evidence:
        return False
    hits = {name: match for name, pattern in _OPERATIONS.items()
            if (match := re.search(rf"(?<!\w)(?:{pattern})(?!\w)", evidence))}
    if set(hits) != {operation}:
        return False
    match = hits[operation]
    remainder = evidence[:match.start()] + " " + evidence[match.end():]
    if set(remainder.split()) - _POWER_FILLERS:
        return False
    before = evidence[:match.start()].strip().split()
    after = evidence[match.end():].split()
    return (all(word in {"please", "neon", "can", "could", "would", "you"} for word in before)
            or bool(set(after) & {"kar", "karo", "kardo", "daal", "daalo", "dalo", "कर", "करो", "डाल", "डालो"}))


def lock_permission(arguments, text, semantic_intent):
    return (PermissionLevel.LOW_RISK if _requested_operation("lock", text) else PermissionLevel.BLOCKED), None


def action_permission(arguments, text, semantic_intent):
    return (PermissionLevel.CONFIRM if _requested_operation(arguments.operation, text) else PermissionLevel.BLOCKED), None


def action_preview(arguments):
    operation = {"sign_out": "Sign out of the current Windows session"}.get(
        arguments.operation, arguments.operation.capitalize() + " this Windows computer",
    )
    return f"{operation}. This can interrupt work. Save unsaved changes before confirming."


def _windows(interactive=False):
    platform = detect_platform()
    if not platform.windows_compatible:
        raise ToolUnsupported("Windows power management requires Windows.")
    if interactive and any(probe.status != "available" for probe in (
        platform.interactive_session, platform.interactive_desktop,
    )):
        raise ToolUnsupported("An interactive Windows desktop could not be verified.")


def _native_flag(function, arguments=(), argtypes=(), *, byte=False):
    function.argtypes = argtypes
    function.restype = ctypes.c_ubyte if byte else ctypes.c_int
    return function(*arguments)


@contextmanager
def _existing_shutdown_privilege():
    """Enable only a privilege already assigned to the current Windows token."""
    try:
        import pywintypes
        import win32api
        import win32security as security
    except ImportError:
        raise ToolUnsupported("Windows could not check the existing power permissions.") from None
    with _shutdown_privilege_lock:
        try:
            token = security.OpenProcessToken(win32api.GetCurrentProcess(),
                                              security.TOKEN_QUERY | security.TOKEN_ADJUST_PRIVILEGES)
            try:
                luid = security.LookupPrivilegeValue(None, "SeShutdownPrivilege")
                assigned = dict(security.GetTokenInformation(token, security.TokenPrivileges))
                previous = assigned.get(luid)
                if previous is None:
                    raise ToolActionError("Windows has not assigned this session permission to suspend it.", status="failed")
                enabled = security.SE_PRIVILEGE_ENABLED
                if previous & enabled:
                    yield
                else:
                    security.AdjustTokenPrivileges(token, False, [(luid, enabled)])
                    try:
                        current = dict(security.GetTokenInformation(token, security.TokenPrivileges))
                        if not current.get(luid, 0) & enabled:
                            raise ToolActionError("Windows could not enable the assigned suspend permission.", status="failed")
                        yield
                    finally:
                        security.AdjustTokenPrivileges(token, False, [(luid, previous)])
            finally:
                token.Close()
        except pywintypes.error:
            raise ToolActionError("Windows could not use the existing suspend permission.", status="failed") from None


def _send_power_request(operation):
    _windows(interactive=True)
    check_tool_cancellation()
    if operation in {"shutdown", "restart"}:
        # A zero timeout, with no /f, preserves Windows' unsaved-work safeguards.
        run_system_utility("shutdown.exe", ("/s" if operation == "shutdown" else "/r", "/t", "0"),
                           interruptible=False)
        return
    try:
        if operation in {"sleep", "hibernate"}:
            library = ctypes.WinDLL("powrprof.dll", winmode=0x800)
            hibernate = operation == "hibernate"
            allowed = library.IsPwrHibernateAllowed if hibernate else library.IsPwrSuspendAllowed
            if not _native_flag(allowed, byte=True):
                raise ToolUnsupported("This power state is unsupported or disabled by Windows.")
            with _existing_shutdown_privilege():
                check_tool_cancellation()
                accepted = _native_flag(library.SetSuspendState, (hibernate, False, False), (ctypes.c_ubyte,) * 3, byte=True)
        else:
            user32 = ctypes.WinDLL("user32.dll", winmode=0x800)
            check_tool_cancellation()
            accepted = (_native_flag(user32.LockWorkStation) if operation == "lock" else
                        _native_flag(user32.ExitWindowsEx, (0, 0), (ctypes.c_uint, ctypes.c_uint32)))
    except (AttributeError, OSError):
        raise ToolUnsupported("The required Windows power API is unavailable.") from None
    if not accepted:
        raise ToolActionError("Windows rejected the power request. It may be disabled or require permissions you do not have.",
                              status="failed")


def lock_workstation():
    _send_power_request("lock")
    return {"operation": "lock", "status": "accepted", "completed": None}


def request_power_action(operation):
    if operation not in _OPERATIONS.keys() - {"lock"}:
        raise ToolActionError("Unknown power operation.", status="invalid_parameters")
    _send_power_request(operation)
    return {"operation": operation, "status": "accepted", "completed": None}


def _plans(command):
    _windows()
    output = run_system_utility("powercfg.exe", (command,))
    plans = []
    for line in output.splitlines():
        if match := _SCHEME.search(line):
            name = "".join(char for char in match["name"] if char.isprintable()).strip()
            if name:
                plans.append({"id": match["guid"].lower(), "name": name, "active": bool(match["active"])})
    if not plans:
        raise ToolUnsupported("No Windows power plan could be verified.")
    return plans


def list_power_plans():
    return {"plans": _plans("/list")}


def get_active_power_plan():
    plans = _plans("/getactivescheme")
    if len(plans) != 1:
        raise ToolActionError("Windows did not identify one active power plan.", status="unverified")
    return {"plan": plans[0] | {"active": True}}


def plan_permission(arguments, text, semantic_intent):
    from neon.desktop.intents import direct_utility_evidence

    _approved_plan.set(None)
    evidence = direct_utility_evidence(text)
    if not evidence or not _SWITCH.search(evidence):
        return PermissionLevel.BLOCKED, None
    requested = normalize_name(arguments.plan)
    matches = []
    for item in _plans("/list"):
        labels = {normalize_name(label) for label in (item["name"], item["id"], *_PLAN_ALIASES.get(item["id"], ()))}
        if any(mentions(evidence, label) for label in labels if label):
            matches.append((item, labels))
    if len(matches) != 1 or requested not in matches[0][1]:
        return PermissionLevel.BLOCKED, None
    plan, labels = matches[0]
    normalized = f" {normalize_name(evidence)} "
    if not any(
        f" {label} " in normalized and not (set(normalized.replace(f" {label} ", " ", 1).split()) - _PLAN_FILLERS)
        for label in labels if label
    ):
        return PermissionLevel.BLOCKED, None
    _approved_plan.set((plan["id"], plan["name"]))
    return PermissionLevel.CONFIRM, None


def plan_preview(arguments):
    if approved := _approved_plan.get():
        guid, name = approved
        return f"Activate the Windows power plan {name} ({guid}). This changes power behavior and may interrupt work."
    return None


def set_power_plan(plan):
    approved = _approved_plan.get()
    _approved_plan.set(None)
    if approved is None or not any((row["id"], row["name"]) == approved for row in _plans("/list")):
        raise ToolActionError("The approved power plan is no longer available. Select and confirm it again.",
                              status="invalid_parameters")
    guid, name = approved
    check_tool_cancellation()
    run_system_utility("powercfg.exe", ("/setactive", guid), interruptible=False)
    try:
        current = get_active_power_plan()["plan"]
    except (ToolActionError, ToolExecutionCancelled):
        current = None
    if current is None or current["id"] != guid:
        raise ToolActionError("Windows accepted the request. The active power plan could not be verified.",
                              status="unverified", details={"operation": "set_power_plan", "status": "accepted"})
    return {"operation": "set_power_plan", "plan": name, "status": "verified", "completed": True}


def format_power_outcome(result, prompt):
    choose = reading_language(prompt)
    if result.status == "confirmation_required":
        return choose("Repeat the request in typed chat and confirm it. Save your work first.",
                      "अनुरोध टाइप करके पुष्टि करें। पहले अपना काम सेव करें।",
                      "Request type karke confirm karein. Pehle apna kaam save kar lein.")
    if result.ok and result.value.get("status") == "accepted":
        return choose("Windows accepted the power request. Completion has not been verified.",
                      "Windows ने पावर अनुरोध स्वीकार किया। पूरा होने की पुष्टि नहीं हुई।",
                      "Windows ne power request accept ki. Completion verify nahi hui.")
    if result.ok:
        name = result.value["plan"]
        return choose(f"The active power plan is {name}.", f"सक्रिय पावर प्लान {name} है।",
                      f"Active power plan {name} hai.")
    return result.error or "The Windows power operation did not complete."


def register_utility_tools(registry, empty_schema):
    for name, handler, schema, description, permission, authorizer, label in (
        ("lock_workstation", lock_workstation, empty_schema, "Request locking the current Windows workstation.",
         PermissionLevel.LOW_RISK, lock_permission, None),
        ("request_power_action", request_power_action, PowerArguments,
         "Request sleep, hibernate, shutdown, restart or sign-out with typed confirmation.",
         PermissionLevel.CONFIRM, action_permission, action_preview),
        ("list_power_plans", list_power_plans, empty_schema, "List the available Windows power plans.",
         PermissionLevel.READ_ONLY, None, None),
        ("get_active_power_plan", get_active_power_plan, empty_schema, "Read the active Windows power plan.",
         PermissionLevel.READ_ONLY, None, None),
        ("set_power_plan", set_power_plan, PlanArguments, "Set and verify an available Windows power plan after typed confirmation.",
         PermissionLevel.CONFIRM, plan_permission, plan_preview),
        (TERMINAL_TOOL, run_terminal_diagnostic, DiagnosticArguments, "Run the fixed read-only Windows version diagnostic.",
         PermissionLevel.READ_ONLY, diagnostic_permission, None),
    ):
        registry.tool(
            name, description, schema, category="power" if name in POWER_WRITES else "system",
            capabilities=frozenset({"system"}), permission=permission,
            requires_request_evidence=authorizer is not None, request_permission=authorizer, confirmation_label=label,
        )(handler)
