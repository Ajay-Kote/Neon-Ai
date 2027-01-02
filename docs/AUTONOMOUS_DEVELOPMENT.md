# NEON development continuation and acceptance ledger

## Scope and working contract

The source of truth is [the existing ten-phase master roadmap](DEVELOPMENT_ROADMAP.md);
its historical release claims remain intact. This continuation starts from
`main` at `7958876a95395f280b6190fb66fc8f44d4cbae3e`. The post-release
local Prompt 26.1–26.3 work described in the maintainer's earlier conversation
was not found in that Git history; this branch implements its own narrower,
tested recovery rather than claiming to have imported unpushed changes.

Keep the current release and main branch intact. Develop and qualify changes
on the dedicated development branch, review diffs, keep the inventory snapshot
in sync, and use a pull request. Do not commit credentials, local user data,
private screen captures, or real provider traces. No paid providers, live
account mutations, general command execution, or unattended external side
effects are needed for offline development. Preserve the existing typed
confirmation, cancellation, exact-target and provider isolation contracts.

**Status definitions:** implemented = code exists; offline verified = defined
automated tests passed; live verified = tested on the actual device/provider;
blocked = the missing dependency or evidence is recorded; planned = not built.
Passing mocks alone do not establish a Windows hardware or live-provider result.

## Execution order and gates

| Phase | Authoritative scope | Next deliverable / acceptance gate | Status |
| --- | --- | --- | --- |
| 1 | AI Brain & Foundation | Re-run existing provider, quota, schema and cancellation regressions; keep cloud/local boundaries. | Released v0.1.0; existing offline coverage retained. |
| 2 | Voice Assistant | Preserve wake, STT/TTS, multilingual conversation and permission behavior. Verify microphone and actual speech on supported Windows hardware when available. | Released v0.2.0; physical/live acceptance open. |
| 3 | Windows System Control (incl. 3.1–3.3) | Fix conversational file discovery; run reproducible Windows and Linux offline CI; qualify live speech/provider/device tests; update user docs. | Released v0.3.0; stabilization in progress. |
| 4A | Vision & Computer Use — observation | Capture locally using verified Windows bounds, physical pixels and window identity. Expiring metadata handle; no raw image retention, upload or side effects. | Local observation implemented and fixture-tested. Interactive Windows/DPI qualification pending. |
| 4B | Vision — grounding | Optional local OCR, then accessibility element identity with ambiguous/stale target checks; separate upload consent before any cloud vision. | English OCR and read-only word-location preview implemented; real engine fixture tested. Accessibility identity and full visual understanding planned. |
| 4C–D | Vision — guarded interaction and recovery | Implement single-app UI fixture using verified identity, preview and existing permission gate; independently verify outcomes and fail closed on focus drift. | Planned; do not enable arbitrary coordinate clicks. |
| 5 | Communication & Applications | Start with one read-only official connector and explicit account scope; draft preview then exact recipient-bound typed approval, idempotency and reconciliation. Test fixtures with expired credentials, wrong account and duplicate requests. Add calendar/media independently. | Planned; real account setup not available in this environment. |
| 6 | Browser & Internet Agent | Isolated read-only browser research with source provenance; hostile content cannot grant authority. Preview forms, enforce origin and destination, protect submissions and downloads with approval. | Planned. |
| 7 | Personal Memory | Consent-scoped local SQLite preferences first; separate retrieval/data provenance, explicit export/correction/deletion and retention; optional document/RAG ingestion after privacy tests. | Explicit consent-scoped store and typed administration implemented (Phase 7A preview); AI retrieval and document ingestion planned. |
| 8 | Coding & Autonomous Agents | Read-only selected workspace review; isolated patch/test workflow, command allowlists, cancellation and Git diff; bound external writes and delegation. | Planned. |
| 9 | Proactive Intelligence | Durable dry-run scheduled jobs with timezone, restart and duplicate safeguards; add opted-in notifications then safe read-only integrations. | Planned. |
| 10 | UI, Security & Deployment | Accessible Windows shell/tray, visible approvals and emergency stop; packaging/installer, secure credential storage, upgrades/rollback and release qualification. Android companion is optional, separate scope. | Planned. |

Before a new write-capable domain is enabled, implement a read-only fixture and
a negative security suite, then a single guarded effect with independently
verified outcomes. No phase is complete merely because its package exists.
Continue independent offline development while hardware or account tests are
blocked, but do not mark a release qualified while required gates are open.

## Implemented in this continuation

### Phase 3 stabilization

- Named folder requests in provider-generated `open_folder` and
  `list_directory` calls can be converted into one bounded whole-name
  `search_folders` step, then resolved by the existing local ID binder.
  Spoken spacing, underscores and hyphens can differ from the real folder.
  The name must occur in the user's current turn; the trusted validator
  and executor still authorize each step. A named root restricts discovery.
- Ambiguous, incomplete, missing, protected or unmentioned names are not
  silently opened. No mutation target or arbitrary path is guessed. An
  ambiguous open can use the existing local result selection on a later turn;
  automatic resumption of a complete dependent plan is not claimed.
- Known-folder names are normalized for case. Unrepresentable filesystem
  timestamps become unavailable rather than crashing a listing.
- The existing 64 tools and four workflows are preserved. Phase 4 adds one
  new observation tool; review the regenerated snapshot.
- Mocked Windows flags are injected in portable tests; three path tests
  need real Windows drive-letter paths and skip only on other OSes.
  CI runs offline regression, inventory validation and dependency checks
  on both Windows and Linux. A hosted Windows runner is not proof of a
  real interactive desktop or physical device test.

### Phase 4A/4B preview: local observation and OCR

Examples:
- "Observe my screen."
- "Inspect my current window."
- "Observe monitor 2."
- "Read text on my screen."
- "Read text in my current window."
- "Screen ka text padho."
- "Locate text on my screen."
- "Locate text in my current window."

`observe_screen` uses the same native screenshot target, protected-window,
physical-coordinate and cancellation checks as the existing screenshot tool.
Geometry mode keeps only the latest private metadata handle for at most 20
seconds of valid lookup; pixels are discarded after capture and never saved
to disk or sent to a provider. The handle grants no click, keyboard, upload
or other action authority. A later adapter must revalidate the target and
recapture under fresh consent. There is no persistent screen monitoring.

Text mode optionally performs local English OCR with Tesseract installed in
the standard Windows Program Files `Tesseract-OCR` folder, including the
English language data. The tool will report an unavailable dependency before
capturing if it is missing. Tesseract is not bundled or automatically
installed. The process receives an in-memory BMP via stdin, uses a fixed
argument vector, no shell, a 10-second timeout and an 8.5-million-pixel cap.
Recognized text is restricted to local terminal presentation (up to 4,000
characters), not spoken to a cloud TTS provider, not added to retained tool
results or chat history, and not returned to the conversation model. OCR
may misread text; no recognized text can authorize a subsequent action.

Direct, supported English/Hindi/Hinglish observation requests bypass the conversation provider entirely and still use the shared executor. Other requests cannot trigger observation without matching the same scope gate. The local OCR recognition model is English-only. The feature
does not identify UI elements, interpret icons or perform computer use yet.
A separate explicit location mode requests Tesseract TSV output and lists
up to 100 recognized word boxes with estimated OCR confidence. Coordinates
are converted from the bitmap into physical desktop pixels, including negative
monitor origins. Malformed, nonfinite or out-of-frame geometry is discarded.
The terminal output is bounded to 4,000 characters and uses the same local-only
privacy boundary as text mode. Recognized coordinates are **not verified UI
element identities** or action targets. No clicking, typing, or automatic
selection is enabled by this feature.
Screen/window tests rely on controlled native doubles, so unusual monitor
topologies, elevated apps, real Windows OCR installation, DPI and protected
content need interactive qualification. General visual interpretation and
cloud vision are deliberately not enabled in this slice.

### Phase 7A preview: local memory administration

This independent slice makes no changes to the provider request, conversation
history, tool registry or speech pipeline. It does not learn automatically,
search documents, retrieve memories for chat, or infer facts about the user.

- Type `/memory help` to inspect all local administrative commands.
- `/memory enable` explicitly opts in. Nothing is created before enabling.
- `/memory set project neon Building a Windows assistant` adds one entry.
  Allowed categories are preference, project and routine. Reusing a key
  replaces the entry and renews its 90-day retention.
- `/memory list` and `/memory export` display local text/JSON only. No provider
  or TTS receives the entries.
- `/memory forget neon` deletes one entry. `/memory clear confirm` deletes all
  entries. `/memory disable` stops additions and replacements without deleting
  existing entries; inspection and deletion remain available.
- The SQLite database lives at `~/.neon/memory.sqlite3` (the signed-in OS
  user's home directory). It is plain text, **not encrypted**. Never store
  passwords, API keys or sensitive data. The secret-label filter is only a
  precaution and does not detect all secret values. There is no backup
  management or promise of secure physical erasure.
- The store rejects linked locations, validates private POSIX mode/ownership
  and uses parameterized SQL with a 256-entry limit. Windows permissions
  depend on the user's inherited home-directory ACL; real device validation
  and encryption remain open. Expired rows are removed on access, not by a
  background service.

This slice intentionally precedes the remaining browser and communication
work to permit offline progress without user credentials or device access.
Full memory retrieval, per-source consent and RAG remain unimplemented.

## Evidence and blockers

- Base offline suite after fitting the Python 3.12 environment's SOCKS proxy
  dependency: 1,320 passes, 13 platform-specific failures, 1 skip.
- New named-folder, filesystem timestamp and observation/OCR tests exercise
  the real shared agent and executor, synthetic Windows capture adapters, and
  a real local Tesseract process against a disposable bitmap. They do not
  send live provider requests.
- Initial vision/stabilization regression: **1,375 passed, 4 skipped, 0 failed** (Python 3.12, Linux). Three skipped tests require native Windows drive-letter paths and one requires optional pinned intent model assets. Tool inventory: **65 tools, 4 workflows**, matches snapshot. Dependency check and Git diff checks passed. The first branch revision passed both Windows and Linux GitHub Actions
  jobs (run 53179893405).
- Phase 7A adds 20 memory tests, including consent, retention, limits,
  deletion, literal SQL-like input, link/permission rejection and a mocked
  CLI provider-isolation test. Memory revision suite: **1,395 passed, 4 skipped,
  0 failed**; both Windows and Linux GitHub Actions passed (run 53180569625).
- Phase 4B word-location revision adds nine tests covering real and fake OCR,
  invalid geometry and confidence, negative monitor origin, bounded output,
  exact request scope and model/TTS/audit isolation. Latest local suite:
  **1,404 passed, 4 skipped, 0 failed**. The only warning is a dependency
  pytest alias deprecation. Re-run GitHub CI on this revision before release.
- No user laptop, microphone, display, live chat credentials or external
  app accounts are available here. Do not describe live acceptance as passed.

### Release gate

- [x] Windows CI full suite passes for the initial observation/stabilization revision; rerun after each new commit.
- [ ] Interactive Windows Phase 3/4 capture, DPI, window and voice acceptance recorded.
- [ ] Live provider natural-language regression evidence recorded.
- [ ] Remaining Phase 4 grounding, verified interaction and recovery implemented.
- [ ] Phase 5–10 vertical slices and their separate action/privacy gates implemented.
- [ ] Packaging, rollback, dependency checks, and release evidence complete.

Do not update the v0.3.0 tag or claim a new general release until the gate is
met. The Open Source license choice remains the maintainer's decision.
