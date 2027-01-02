# Phase 5C2 — Local synthetic invitations and event editing

Development preview; isolated from the real read-only Google Calendar session.
Base: Phase 5C1 corrected commit `9dc10f5c06f2d6cbc3471fe9fac0efd2f532e8f1`
([PR #25](https://github.com/Ajay-Kote/Neon-Ai/pull/25);
[Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53285822550),
1,811 passed, one skipped). No new OAuth scope, real calendar writes,
participant notifications, media mutations, model tools, or network adapter.

## Try it locally

Use the existing optional `requirements-communications.txt` (including
pinned tzdata). Start NEON and type these commands directly into its terminal;
do not enter real personal event data or recipients. No Google account is
required for practice.

- `/comm calendar practice list`: inspect the synthetic calendar, seeded with
  `practice-event` (Jan 6, 2027, 18:00–19:00 Asia/Kolkata) and
  `practice-series` (three Friday occurrences beginning Jan 8, 2027,
  18:00–18:30 Asia/Kolkata). Each record has an exact ID and revision.
- `/comm calendar practice invite`: select one or both exact guest addresses
  from `guest-one@practice.invalid`, `guest-two@practice.invalid` (separate
  with a comma), then enter a title, IANA timezone, start and end in local
  ISO 8601 with seconds and explicit offset. For example, timezone
  `Asia/Kolkata`, start `2027-01-09T10:00:00+05:30`, end
  `2027-01-09T11:00:00+05:30`. Choose 1 for a single event or 2–4 for
  weekly occurrences. The command stages only.
- `/comm calendar practice edit`: select an exact existing fixture event ID
  and `event` (single) or `series` (all occurrences). Supply the complete
  replacement guests, title, timezone and start/end; recurrence count is
  preserved. Single-occurrence edits, recurrence-rule changes and deletion
  are not supported. Inspect the before/after participant lists and dates.
- `/comm calendar practice preview`: redisplay the same staged change,
  including the exact owner, calendar/target IDs, revision, scope, title,
  guests, timezone, each local and UTC occurrence, SHA-256 digest and expiry.
  Redisplay does not extend expiry.
- `/comm calendar practice apply`: review the exact preview again and type
  its unique `SIMULATE <12 hex characters>` challenge to apply once
  to the synthetic fixture. No external invitation is sent.
- `/comm calendar practice status`, `reconcile`, `discard`: check the
  outcome, verify only the exact receipt after uncertainty, or discard a
  staged change. An uncertain attempt cannot be discarded or retried.
- `/clear` and `/exit` reset this disposable fixture. The real Google
  Calendar session and Gmail practice are separate; disconnecting a Google
  account does not mutate the synthetic calendar.

## Acceptance and boundaries

- One exact fixture calendar/owner, two literal synthetic guest addresses
  (no fuzzy match, real address, alias, duplicates or external invitations).
  Titles are bounded to 160 UTF-8 bytes with no control characters.
- Inputs are explicitly offset-bearing local timestamps, years 2000–2100,
  with correct offsets for the selected pinned IANA timezone. Single events
  may disambiguate a repeated local hour with an explicit offset. Weekly
  repeats preserve wall time, expand at most four occurrences, and reject
  any nonexistent or ambiguous local boundary rather than guessing.
  Every occurrence must have positive elapsed duration up to 12 hours.
  No all-day changes, custom recurrence rule, single occurrence edits or
  recurrence-count edits. Changes that overlap any other fixture event
  (including a later occurrence and cross-timezone conflicts) are rejected;
  adjacent intervals are allowed. This is only a synthetic owner conflict
  check, not real participant availability.
- Existing edits bind the exact displayed event record, ID, revision,
  recurrence scope and old content. The preview binds the complete current
  synthetic calendar revision and snapshot digest, exact before/after
  event and every expanded local/UTC occurrence. The confirmed preview is
  one-use, expires at 90 seconds, and is invalidated if the state changes.
  Explicit edit of an entire series preserves the number of occurrences
  and previews all replacements.
- Mark the operation attempted and uncertain before the possibly-effectful
  fixture call; the lock-protected fixture validates the complete change,
  checks its digest and revision, detects conflicts and publishes event
  state and a receipt together. Reject duplicate operation/identical change,
  and compare the receipt against the expected operation, event/revisions,
  and digest. No retry after cancellation or timeout; use receipt-only
  reconciliation. Missing/mismatched receipts cannot prove non-application.
  New changes are blocked while a receipt is uncertain.
- Up to 32 fixture events and 32 attempts per session. State, receipt ledger
  and approval are in memory only; no account tokens, storage, notification,
  network connection or LLM/TTS data flow. Terminal scrollback may retain
  user-entered synthetic data. Clearing or restarting resets this test
  fixture; it is not a durable external idempotency journal.

## Automated evidence

| Check | Result |
| --- | --- |
| New 5C2 tests | 106 passed |
| Targeted communication/CLI regression | 391 passed, 1 skipped |
| Full Linux regression | 1,902 passed, 13 failed, 3 skipped |
| Exact 5C1 Linux baseline | 1,796 passed, 13 failed, 3 skipped |
| Failure identity comparison | Identical 13 existing Windows-sensitive failures |
| Tool inventory and dependency checks | Passed |

Windows CI evidence is recorded in the feature PR.

Tests cover exact synthetic participants, Unicode and control rejection,
offset/timezone matching, historical DST gap/overlap, weekly expansion,
overlapping later occurrences, adjacent events, single and entire-series
edits, stale revision and scope/content mismatches, tampering, concurrent
confirmation, cancellation and timeout before/after acceptance, receipt
lookup, fixture reset, no network, and typed CLI/model isolation.

## Release gates and next phase

Phase 5A–5C development previews are implemented. Real Gmail or Calendar
external mutation, file upload, real account eligibility/verification and
physical Windows desktop/media qualification remain open. Live Calendar
invites and edits would need separate eligible least-privilege write
authorization, exact event/attendee identity and revision checks, a
durable protected journal, provider-supported receipt reconciliation, and
deliberate live-test approval; neither the 5C1 read-only scope nor this
local fixture enables those actions. Media remains read-only status.

Next: Phase 6 — Browser & Internet Agent, starting with isolated read-only
research and provenance, with website data treated as untrusted.
