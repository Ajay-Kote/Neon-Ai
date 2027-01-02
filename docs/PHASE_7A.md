# Phase 7A — consent-scoped local persistent memory

## Scope

A separate typed-only SQLite preference store, not conversation transcript
storage, an automatic memory collector, a retrieval system, or a model/tool
prompt extension. No user data is read/written until the selected local
profile receives fresh session-only consent. The default is off on every
startup and after profile selection, /clear, /memory off and exit.

```text
/memory status
/memory profile work
/memory enable
/memory confirm ENABLE <challenge>
/memory set preference language hinglish 30
/memory confirm SAVE <challenge>
/memory set project neon active 30
/memory confirm SAVE <challenge>
/memory set routine study daily 7
/memory confirm SAVE <challenge>
/memory list
/memory delete preference language
/memory confirm DELETE <challenge>
/memory off
```

The approved schema deliberately allows **only structured non-sensitive
values**:

| Category | Keys | Values |
| --- | --- | --- |
| preference | language | en, hi, hinglish, auto |
| preference | answer-style | short, balanced, detailed |
| preference | theme | light, dark, system |
| preference | editor | vscode, notepad, other |
| project | user-selected lowercase slug | active, paused, completed |
| routine | user-selected lowercase slug | daily, weekly, monthly, paused |

Keys and profile names are lowercase ASCII slugs, 1–32 letters/digits/
hyphens, starting with a letter. No unrestricted text values, raw chat,
documents, credentials, URLs, embeddings, contact details, private file paths
or background ingestion. Do not use secret or identifying text in slugs.
This is data minimization, not a comprehensive sensitive-data detector.
Retention is explicitly chosen from 1, 7, 30 or 90 days. The data is not
automatically inserted into model context or used as action authorization.

## Consent and write contract

- A typed `/memory enable` preview names the exact logical profile and
  local SQLite path, describes plaintext storage, bounded data classes,
  retention on enabled access, and no external sharing. No directory or
  database access occurs before the exact ENABLE approval.
- A fresh 90-second one-time challenge and immutable hash-bound preview
  are required for each create, edit or delete. Show exact profile/path,
  category/key, old and proposed values, UTC created/updated/expiry times,
  typed-local provenance and revision. Reusing, changing, discarding or
  letting a preview expire cannot grant permission. Profile switching
  revokes consent and pending approvals.
- Each operation checks schema and file/directory identity. SQLite
  transactions use parameterized SQL, bounded row count, a write lock,
  exact old entry comparison, a fresh opaque revision for a new/edit
  record, and cancellation check before commit. Stale concurrent edits,
  deletions or expired records reject rather than overwrite. No automatic
  retry after a failed/uncertain commit; inspect the active profile first.
- A logical profile has at most 64 entries and a 1 MiB database access
  ceiling. Explicitly enabled profile accesses check/omit expired entries
  and purge them transactionally. No background cleanup without consent;
  expired records may remain on disk until the next enabled access. If a
  record's update timestamp is in the future relative to the system clock,
  access fails closed. Retention depends on trusted wall clock.
- Prototype lifecycle: list, inspect via preview, edit and delete single
  entries. Delete only affects the active SQLite DB; /clear and /memory off
  revoke consent and keep persisted entries. No automatic export or bulk
  wipe. Phase 7C expands lifecycle and backup/index policy.

## Storage boundary and privacy limitations

- Default fixed directory: `Path.home() / ".neon-personal-memory-v1"`,
  with `profile-<slug>.sqlite3` per logical profile. No caller-chosen root
  through CLI, no cross-profile query, and each DB stores/validates its own
  profile identity. Logical profile selection is not authentication; anyone
  with access to the same OS account can select a profile.
- POSIX: create directory mode 0700 and file mode 0600; refuse existing
  directories/files with non-owner access or wrong UID. Windows uses the
  local OS-user home directory and inherited ACLs, and checks plain
  directory/file identity, reparse points and hard links, but does not
  independently validate ACLs or install a DACL. Physical Windows ACL
  qualification is still needed. All paths rely on a trusted local
  OS-user environment, not a same-user malicious-race-resistant sandbox.
- SQLite is **plaintext**: no app-managed encryption or key vault,
  no claim of BitLocker/device encryption. Production use for sensitive
  data requires a qualified encryption/key management and ACL design;
  do not put secrets in this preview.
- Fixed schema and application/version identity, no unknown tables,
  triggers or views; reject unexpected/hot journal/WAL/SHM sidecars and
  oversize/corrupt databases instead of auto-repairing. Rollback journal
  mode DELETE, temporary storage in memory, trusted_schema OFF,
  secure_delete ON and synchronous FULL are explicit. Secure deletion
  does not promise forensic erasure, filesystem snapshots, backed-up
  files or third-party copies. No migration or crash recovery of
  unexpected files is attempted.
- No memory text is stored in agent history, added to the provider
  prompt, provider logs, tool registry, TTS, or sent to an LLM by this
  command path. Users can deliberately copy text elsewhere. Startup
  provider behavior remains unchanged; no additional dependencies.

## Automated evidence

- 140 new offline tests; 488 combined targeted tests passed including
  Phase 6 and CLI. Coverage includes no collection without consent,
  profile validation/isolation, persistence across restarts, exact
  consent and write approvals, typed data bounds, provenance and retention
  expiry (selected profile only), explicit edit/delete, concurrent/stale
  operations, corrupted records/schema/triggers, path identity links and
  POSIX permissions, sidecars, bounded storage, cancellation and CLI/model
  isolation.
- Full Linux suite: 2,388 passed, 13 baseline failures, 3 skipped; exact
  Phase 6C baseline independently rerun: 2,248 passed, identical 13
  failures, 3 skipped. No new failures. Dependency and tool inventory
  checks passed (64 model-callable tools and 4 workflows). Windows CI
  evidence recorded in the feature PR.

Next: Phase 7B — opt-in scoped local document/PDF retrieval with source,
timestamp and confidence; no automatic private file ingestion and no
retrieved instructions authorizing actions.
