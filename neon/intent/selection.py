"""Map local capability decisions to the provider-facing tool declarations."""

from copy import deepcopy

from neon.desktop.intents import _MUTATING
from neon.desktop.filesystem.discovery import FILE_TOOLS
from neon.desktop.input.controls import INPUT_TOOLS
from neon.desktop.screenshots import SCREENSHOT_TOOL
from neon.intent.router import Decision, expand_groups

PLAN_ACTIONS = _MUTATING | FILE_TOOLS | INPUT_TOOLS | {SCREENSHOT_TOOL}
OPEN_APPLICATION_DEPENDENCIES = frozenset({"find_application", "launch_application"})
MANAGE_WINDOW_DEPENDENCIES = frozenset({"list_open_windows"})


def select_tools(tools, registry, decision: Decision, *, required=(), context=(), restore_name=None):
    if decision.uncertain:
        return tools
    groups = expand_groups(decision.groups | frozenset(context))
    selected = set(required) | {
        tool.name for tool in registry.discover() if tool.capabilities & groups
    }
    available = {tool.name for tool in tools}
    selected &= available
    if "open_application" in available and OPEN_APPLICATION_DEPENDENCIES <= selected:
        selected.add("open_application")
    if "manage_window" in available and MANAGE_WINDOW_DEPENDENCIES <= selected:
        selected.add("manage_window")
    if restore_name in selected and "restore_previous" in available:
        selected.add("restore_previous")
    actions = sorted(selected & PLAN_ACTIONS)
    output = []
    for tool in tools:
        if tool.name in selected:
            output.append(tool)
        elif tool.name == "desktop_plan" and actions:
            parameters = deepcopy(tool.parameters)
            parameters["$defs"]["DesktopAction"]["properties"]["name"]["enum"] = actions
            output.append(tool.model_copy(update={"parameters": parameters}))
    return tuple(output)
