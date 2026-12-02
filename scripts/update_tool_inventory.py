"""Check or explicitly update the offline tool inventory snapshot."""

import argparse
import json
from functools import partial
from pathlib import Path

from neon.core.agent import DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION, RESTORE_PREVIOUS
from neon.desktop.intents import _MUTATING
from neon.desktop.windows.service import WINDOW_PLAN_READS, WINDOW_TOOLS
from neon.intent.router import DEPENDENCIES
from neon.intent.selection import MANAGE_WINDOW_DEPENDENCIES, OPEN_APPLICATION_DEPENDENCIES, PLAN_ACTIONS
from neon.tools.builtin import create_tool_registry


BASELINE = Path(__file__).resolve().parents[1] / "tests" / "tool_inventory.json"


def callable_name(callback):
    if callback is None:
        return None
    if isinstance(callback, partial):
        callback = callback.func
    return f"{callback.__module__}.{callback.__qualname__}"


def build_inventory():
    registry = create_tool_registry()
    entries = registry.discover()
    by_name = {tool.name: tool for tool in entries}

    def workflow(definition, dependencies, targets):
        registered_targets = targets & by_name.keys()
        groups = sorted({group for name in registered_targets for group in by_name[name].capabilities})
        return {
            "definition": definition.model_dump(mode="json"),
            "category": "workflow",
            "capabilities": groups,
            "dependencies": dependencies,
            "authorization": {"policy": "underlying_registered_tools", "targets": sorted(registered_targets)},
        }

    return {
        "format_version": 1,
        "registered": [
            {
                "definition": tool.definition().model_dump(mode="json"),
                "category": tool.category,
                "capabilities": sorted(tool.capabilities),
                "enabled": tool.enabled,
                "permission": tool.permission.value,
                "authorization": {
                    "requires_request_evidence": tool.requires_request_evidence,
                    "request_permission": callable_name(tool.request_permission),
                    "confirmation_label": callable_name(tool.confirmation_label),
                    "allows_low_risk_exception": tool.allows_low_risk_exception,
                },
            }
            for tool in entries
        ],
        "provider_order": [tool.name for tool in registry.definitions()],
        "capability_dependencies": {name: sorted(values) for name, values in DEPENDENCIES.items()},
        "workflows": [
            workflow(OPEN_APPLICATION, {"all_of": sorted(OPEN_APPLICATION_DEPENDENCIES)},
                     OPEN_APPLICATION_DEPENDENCIES),
            workflow(MANAGE_WINDOW, {"all_of": sorted(MANAGE_WINDOW_DEPENDENCIES)},
                     MANAGE_WINDOW_DEPENDENCIES | WINDOW_TOOLS.keys()),
            workflow(DESKTOP_PLAN, {"any_of": sorted(_MUTATING - {RESTORE_PREVIOUS.name})},
                     PLAN_ACTIONS | WINDOW_PLAN_READS | OPEN_APPLICATION_DEPENDENCIES),
            workflow(RESTORE_PREVIOUS, {"requires_verified_context": True},
                     {"restore_window", "set_volume", "set_brightness"}),
        ],
    }


def load_inventory():
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Replace the baseline after an intentional change.")
    args = parser.parse_args()
    inventory = build_inventory()
    if args.write:
        BASELINE.write_text(json.dumps(inventory, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8", newline="\n")
        print(f"Updated {BASELINE.relative_to(BASELINE.parents[1])}. Review the diff before committing.")
    elif not BASELINE.is_file() or load_inventory() != inventory:
        parser.exit(1, "Tool inventory differs. Review the change before regenerating with --write.\n")
    else:
        print(f"Inventory matches ({len(inventory['registered'])} tools, {len(inventory['workflows'])} workflows).")


if __name__ == "__main__":
    main()
