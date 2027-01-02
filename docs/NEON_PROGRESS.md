# NEON development tracker

Updated 2027-01-02. The [master roadmap](DEVELOPMENT_ROADMAP.md) remains the
source of the ten-phase scope. This tracker reports evidence, not a release
claim. Working changes should stay in a feature branch until reviewed.

| Phase | Status | Next acceptance milestone |
| --- | --- | --- |
| 1 · Foundation | Existing implementation | Preserve startup/provider behavior |
| 2 · Voice | Existing implementation | Physical microphone and speaker parity |
| 3 · Windows desktop | Existing implementation (v0.3.0); full manual gate open | Revalidate Windows and existing permission matrix |
| 4 · Vision/computer use | **In progress: 4A/4B read-only and 4C controlled fixture previews implemented** | 4D recovery/reporting development; physical release gates deferred, not waived |
| 5 · Communication/applications | Planned | Authorized read-only connector, then preview/approval for sends |
| 6 · Browser/internet | Planned | Isolated read-only browser research and provenance |
| 7 · Personal memory | Planned | Opt-in SQLite preferences with inspect/edit/delete |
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
4B baseline was rerun to confirm matching failure identities. Automated
Windows CI is required for the branch; the maintainer requested deferring
physical Windows qualification so development can continue without their
laptop. External application actions remain disabled.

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
  4D requires a separate development/verification slice; phases 5–10
  depend on provider/platform eligibility and Windows release gates.
  Full release completion cannot be estimated reliably until the physical gates are qualified.
