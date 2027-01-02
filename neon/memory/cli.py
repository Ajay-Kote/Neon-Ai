"""Typed-only memory administration. No automatic collection or LLM retrieval."""

from dataclasses import asdict
import json
import sqlite3

from neon.memory.store import MemoryError, MemoryStore, RETENTION_DAYS

HELP = """Local memory (disabled by default; plain-text SQLite on this computer).
/memory status
/memory enable                     Opt in; do not save secrets or sensitive data.
/memory disable                    Stop new writes; existing entries remain.
/memory set KIND KEY VALUE          Save or replace preference, project or routine.
/memory list                       Show existing entries locally.
/memory export                     Print JSON locally; no file upload or TTS.
/memory forget KEY                 Remove one entry.
/memory clear confirm              Delete all entries (not backups).
Entries expire after 90 days when accessed; no automatic capture or AI retrieval."""


def handle_memory_command(text: str, store: MemoryStore) -> str:
    command, _, rest = text.partition(" ")
    if command != "/memory":
        raise ValueError("Not a memory command.")
    action, _, args = rest.strip().partition(" ")
    try:
        if not action or action == "help" and not args:
            return HELP
        if action == "enable" and not args:
            store.enable()
            return "Local memory enabled. Only explicit entries are saved; do not store sensitive data or secrets."
        if action == "disable" and not args:
            store.disable()
            return "Local memory disabled. Existing entries remain available for inspection or deletion."
        if action == "status" and not args:
            return "Local memory " + ("enabled." if store.status() else "disabled.")
        if action in {"list", "export"} and not args:
            entries = store.entries()
            if action == "export":
                return json.dumps([asdict(entry) for entry in entries], ensure_ascii=True, indent=2)
            return "\n".join(f"{entry.kind} · {entry.key}: {entry.value}" for entry in entries) or "No saved entries."
        if action == "set":
            fields = args.split(maxsplit=2)
            if len(fields) == 3:
                store.set(*fields)
                return f"Saved locally for up to {RETENTION_DAYS} days."
        if action == "forget" and args:
            return "Entry forgotten." if store.forget(args.strip()) else "No matching entry."
        if action == "clear":
            if args == "confirm":
                store.clear()
                return "All local memory entries deleted. Backups are not affected."
            return "To delete all entries, type /memory clear confirm."
        return HELP
    except MemoryError as exc:
        return str(exc)
    except (OSError, sqlite3.Error, TypeError, IndexError):
        return "Local memory storage is unavailable. No information was sent to a provider."
