"""Typed-only local persistent memory commands, intentionally outside model tools."""
from datetime import datetime, timezone

from .persistent import (
    ConsentPreview, MemorySession, PersistentMemoryError, PREFERENCES,
    PROJECT_STATES, ROUTINE_FREQUENCIES, RETENTION_DAYS,
)

HELP = """Persistent local memory (off by default; never sent to your model):
  /memory status                              Show selected profile and consent
  /memory profile work                        Select a local logical profile; revoke previous consent
  /memory enable                              Preview session-only plaintext storage consent
  /memory confirm ENABLE <challenge>          Enable the exact profile once
  /memory list                                Inspect unexpired local entries
  /memory set preference language hinglish 30 Preview a 30-day preference
  /memory set project neon active 30          Preview a project status
  /memory set routine study daily 7           Preview a routine frequency
  /memory delete preference language          Preview deletion of one exact entry
  /memory preview                             Inspect pending approval
  /memory confirm SAVE|DELETE <challenge>     Commit the exact preview once
  /memory discard                             Discard pending approval
  /memory off                                 Revoke consent (keeps database)
Preferences: language, answer-style, theme, editor.
Project/routine keys: lowercase non-sensitive slugs; no free-form notes.
Retention: 1, 7, 30 or 90 days. No automatic collection or cloud sharing.
Profile selection is local logical separation, not authentication.
SQLite is plaintext and OS-user access controls apply. Never store secrets.
Clearing conversation or exiting revokes consent, not persistent entries."""


def _date(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")


class MemoryCommands:
    def __init__(self, console, session=None):
        self.console = console
        self.session = session if session is not None else MemorySession()

    def _print(self, text):
        self.console.print(text, markup=False, highlight=False, emoji=False)

    def clear(self):
        self.session.clear()

    def _entry(self, entry, label="Entry"):
        self._print(f"{label}: {entry.category}/{entry.key} = {entry.value}\n"
                    f"Source: {entry.source} | Created UTC: {_date(entry.created_at)} | "
                    f"Updated UTC: {_date(entry.updated_at)} | Expires UTC: {_date(entry.expires_at)}\n"
                    f"Revision: {entry.revision}")

    def _preview(self, preview):
        self._print(f"Profile: {preview.profile}\nLocal SQLite path: {preview.path}")
        if isinstance(preview, ConsentPreview):
            self._print("Session-only opt-in. Plaintext SQLite under your OS user profile; "
                        "Windows inherited ACLs are not independently verified. "
                        "Only structured non-sensitive values. Expired entries are deleted on "
                        "enabled profile access. No model, automatic collection, or background sync.")
        else:
            self._print(f"Action: {preview.action} {preview.category}/{preview.key}")
            if preview.previous is not None:
                self._entry(preview.previous, "Previous")
            if preview.replacement is not None:
                self._entry(preview.replacement, "Proposed")
            else:
                self._print("Proposed: delete this entry from the active database; backups are not erased.")
        self._print(f"Approve once within 90 seconds of staging: /memory confirm {preview.confirmation}")

    def handle(self, command):
        verb, _, rest = command.partition(" ")
        try:
            if verb in {"", "help"} and not rest:
                self._print(HELP)
                for name, values in PREFERENCES.items():
                    self._print(f"preference {name}: {', '.join(values)}")
                self._print("project: " + ", ".join(PROJECT_STATES))
                self._print("routine: " + ", ".join(ROUTINE_FREQUENCIES))
            elif verb == "profile":
                chosen = self.session.select(rest)
                self._print(f"Profile selected: {chosen}. Consent off; no database access.")
            elif verb == "enable" and not rest:
                self._preview(self.session.enable_preview())
            elif verb == "confirm":
                outcome = self.session.confirm(rest)
                if isinstance(outcome, ConsentPreview):
                    self._print(f"Local memory enabled for {outcome.profile} for this session only.")
                elif outcome is None:
                    self._print("Approved entry deleted from the active local database.")
                else:
                    self._entry(outcome, "Saved")
            elif verb == "status" and not rest:
                pending = self.session.preview()
                self._print(f"Local profile: {self.session.profile} | Consent: "
                            f"{'on' if self.session.enabled else 'off'} | "
                            f"Pending preview: {'yes' if pending else 'no'}")
            elif verb == "list" and not rest:
                rows = self.session.entries()
                if not rows:
                    self._print("No current unexpired entries in this profile.")
                for row in rows:
                    self._entry(row)
            elif verb == "set":
                fields = rest.split(" ")
                if len(fields) != 4:
                    raise PersistentMemoryError("entry")
                category, key, value, ttl = fields
                if ttl not in tuple(str(x) for x in RETENTION_DAYS):
                    raise PersistentMemoryError("retention")
                self._preview(self.session.stage_set(category, key, value, int(ttl)))
            elif verb == "delete":
                fields = rest.split(" ")
                if len(fields) != 2:
                    raise PersistentMemoryError("entry")
                self._preview(self.session.stage_delete(*fields))
            elif verb == "preview" and not rest:
                preview = self.session.preview()
                if preview is None:
                    raise PersistentMemoryError("missing")
                self._preview(preview)
            elif verb == "discard" and not rest:
                self.session.discard()
                self._print("Memory preview discarded.")
            elif verb == "off" and not rest:
                self.clear()
                self._print("Memory consent revoked. Existing local data retained.")
            else:
                self._print(HELP)
        except PersistentMemoryError as exc:
            self._print(str(exc))
