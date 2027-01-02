# NEON development tracker

Updated 2027-01-02. The [master roadmap](DEVELOPMENT_ROADMAP.md) remains the
source of the ten-phase scope. This tracker reports evidence, not a release
claim. Working changes should stay in a feature branch until reviewed.

| Phase | Status | Next acceptance milestone |
| --- | --- | --- |
| 1 · Foundation | Existing implementation | Preserve startup/provider behavior |
| 2 · Voice | Existing implementation | Physical microphone and speaker parity |
| 3 · Windows desktop | Existing implementation (v0.3.0); full manual gate open | Revalidate Windows and existing permission matrix |
| 4 · Vision/computer use | **4A–4D development previews implemented; release gate open** | Qualify physical Windows fixture and earlier desktop gates; second-app extension deferred |
| 5 · Communication/applications | **5A–5C development previews implemented** | Live OAuth/send/calendar and media qualification; Phase 6 read-only research |
| 6 · Browser/internet | **6A–6C development previews implemented; live gate open** | Real browser/download qualification; Phase 7A consent-scoped memory |
| 7 · Personal memory | **7A consent-scoped local store implemented** | 7B scoped local document retrieval and provenance |
| 8 · Coding/autonomous agents | Planned | Scoped read-only code diagnostics, then previewed patches/tests |
| 9 · Proactive intelligence | Planned | Durable local scheduler with cancellation and de-duplication |
| 10 · UI/security/deployment | Planned | Desktop preview, packaging, and Windows release validation |

## Current milestone

[Phase 4A](PHASE_4A.md): 35 new observation tests passed; the
[Windows CI run](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53236413479)
reported 1,368 passed and 1 skipped. Physical Windows qualification is open.

[Phase 4B](PHASE_4B.md): structured Windows UI Automation and optional
bundled-model CPU OCR are implemented as separate, read-only local commands.
64 new Linux tests passed, with one Windows COM smoke test skipped.
The full Linux suite had 1,419 passes and the same 13 baseline failures.
[Windows CI for 4B passed](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53238164931).
Physical Windows acceptance remains pending.

[Phase 4C](PHASE_4C.md): the first explicitly approved local practice-window
button activation and fixed-text edit operations are implemented, reusing the
4A/4B capture and accessibility boundary. All 55 new tests passed. The full
Linux suite: 1,474 passed, the same 13 baseline failures, 2 skipped. The exact
4B baseline was rerun to confirm matching failure identities. The [4C Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53240876870)
passed with 1,488 passes and 1 skip; the maintainer requested deferring
physical Windows qualification so development can continue without their
laptop. External application actions remain disabled.

[Phase 4D](PHASE_4D.md): one bounded, same-window read-only recovery on
a specific local worker timeout, and structured privacy-preserving step
outcomes. Never renew approval or retry delivery, even after cancellation
or uncertainty. 39 new tests passed; targeted vision suite 193 passed and 1
skipped; full Linux suite 1,513 passed, same 13 baseline failures, 2 skipped.
[Windows 4D CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53241839076) passed: 1,527 tests, 1 skipped. The second
application remains a design candidate only until physical fixture parity.
Development can proceed to Phase 5A read-only connector contracts; production
scope and full physical release gates are not waived.

[Phase 5A](PHASE_5A.md): the first official Gmail API connector accepts
a separately authorized short-lived metadata-only grant, verifies the exact
account, and reads up to five inbox header sets after typed approval.
Account switching, expiry, revocation, denied access and untrusted content
are fail-closed. No body, attachment, mailbox write, model tools, or
persistent token storage. 77 new tests passed in the full Linux regression
(1,590 passed, 13 baseline failures, 2 skipped); targeted communication and
CLI tests 79 passed. [Windows 5A CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53248054395)
passed (1,604 passed, one skipped). Real account authorization and live OAuth
eligibility are deferred, not waived.

[Phase 5B](PHASE_5B.md): a separate local-only draft/send practice workflow
uses exact fixture recipients, a generated sample attachment, a bounded
immutable MIME preview, one-time typed approval, duplicate prevention, and
receipt-only reconciliation if acceptance is uncertain. 79 new tests passed;
158 targeted tests passed; full Linux suite 1,669 passed, the exact same
13 baseline failures, 2 skipped. [Windows 5B CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53250182623) passed (1,683 passed, 1 skipped).
There is no live mail send, real file upload or additional OAuth scope.
[Phase 5C1](PHASE_5C1.md) adds separate exact Calendar read-only scopes,
verified primary-calendar identity/timezone, an approved seven-day event
preview, recurrence and DST handling, and one local Windows media status
reader. No attendees, links, media content, playback control or external
mutations. 127 new Linux tests passed (one Windows binding smoke skipped); full Linux
suite 1,796 passed, identical 13 baseline failures, 3 skipped. [Corrected Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53285822550)
passed (1,811 passed, 1 skipped), including the WinRT binding smoke.

[Phase 5C2](PHASE_5C2.md): synthetic local calendar invitation and exact
single-event/whole-series edit previews bind owner, participant, all expanded
local/UTC occurrences, snapshot/event revisions, and one-shot confirmation.
Conflicts, invalid DST boundaries, altered previews, duplicate changes and
ambiguous receipts are handled without real invitations or calendar writes.
106 new tests passed; 391 targeted tests passed (one Windows-only skip),
full Linux suite 1,902 passed, the same 13 baseline failures, 3 skipped.
[Windows 5C2 CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53290117968)
passed (1,917 passed, 1 skipped). All live-account and physical Windows release
gates remain open.

[Phase 6A](PHASE_6A.md): anonymous static HTTPS reader in a disposable
worker, exact one-shot URL approval, validated public IPv4 pinning, bounded
untrusted text and local source-bound extractive reports. No scripts,
redirects, authenticated browser, search API, model tool or external writes.
111 new offline tests passed; 113 targeted tests passed; full Linux suite
2,013 passed, identical 13 baseline failures, 3 skipped. [Windows 6A CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53304474710)
passed (2,028 passed, one skipped). Live public site and physical validation
are not qualified.

[Phase 6B](PHASE_6B.md): synthetic, local-only HTML form inspection and
exact origin/destination, method, encoding, value and document revision
preview. One-time typed approval, atomic fixture reinspection, duplicate
prevention, cancellation and receipt-only reconciliation. 123 new offline
tests passed, 236 targeted passed, full Linux suite 2,136 passed, identical
13 baseline failures, 3 skipped. [Windows 6B CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53312374297)
passed (2,151 passed, 1 skipped). No live submissions, sensitive fields,
browser control or network access.

[Phase 6C](PHASE_6C.md): exact synthetic text/CSV source and destination
preview, bounded local staging and no-overwrite publication, SHA-256 and
file identity verification, one-time typed approval, receipt-only
reconciliation and separate inert-text opening approval. 112 new offline
tests passed; 348 targeted passed; full Linux suite 2,248 passed, identical
13 baseline failures, 3 skipped. [Windows 6C CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53313972168)
passed (2,263 passed, 1 skipped). No real download, executable/app launch
or hardened live browser sandbox. Phase 6 development previews complete.

[Phase 7A](PHASE_7A.md): typed opt-in session consent, separate per-profile
SQLite stores, bounded structured preferences/project status/routine
frequency, exact one-shot create/edit/delete approvals, provenance,
retention expiry, stale revision checks and cancellation. 140 new offline
tests passed; 488 targeted passed; full Linux suite 2,388 passed, identical
13 baseline failures, 3 skipped. Windows CI evidence is in the feature PR.
Plaintext, POSIX owner permissions, Windows inherited ACL qualification
open; no automatic collection, provider sharing, arbitrary text or
production secret storage. Next: Phase 7B scoped document retrieval.

## Delivery approach

- Iterate in small, reviewable slices. Preserve the current provider, voice,
  permission and tool architecture instead of rewriting it.
- Reuse existing native adapters and evaluate open-source libraries for clearly
  identified gaps (Windows UI Automation / pywinauto, Playwright for browser
  work, SQLite for memory, and bounded scheduling libraries as appropriate).
  Do not introduce a dependency merely to increase the feature count.
- Each subphase records source changes, automated evidence, physical
  Windows checks, blockers, and the next milestone.
- Estimates are milestone-based rather than a promised calendar date:
  Phase 4 release acceptance needs physical validation; phases 5–10
  depend on provider/platform eligibility and Windows release gates.
  Full release completion cannot be estimated reliably until the physical gates are qualified.
