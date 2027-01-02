# Phase 4C — Controlled interaction practice preview

**Status:** the first controlled interaction fixture is implemented and
offline-tested. Physical Windows validation is deferred to the release gate
at the maintainer's request; the physical desktop is not certified. This is
not arbitrary application automation or an autonomous vision agent.

## Preview commands

Start NEON normally on Windows with the current base requirements. These
terminal-only commands do not require the optional OCR installation.

| Command | Approved effect |
| --- | --- |
| `/vision practice click` | Launch the disposable NEON Practice window, activate its Increment button once, verify its counter changes from 0 to 1. |
| `/vision practice type` | Launch a new disposable practice window, set its empty edit field to the fixed text `NEON practice`, verify the value. |

Each command previews the exact action before requiring typed `y`. Bring the
new NEON Practice window forward within ten seconds. No existing app, document,
account, file or clipboard is changed. The practice window closes at the end,
and its process has a one-minute self-close timer in case its parent disappears.
Press Esc before delivery or Ctrl+C to cancel. If an action may have occurred,
cancellation or failed verification does not claim that it was undone.

The text operation sets the native control value; it is **not** unrestricted
keyboard typing. The button operation activates a fixed native control;
it does not click arbitrary screen coordinates.

## How it works

- [Practice fixture](../neon/vision/practice_fixture.py) creates standard
  Win32 button, static counter and edit controls within a disposable child
  process. The button handler changes only the in-memory counter, and the
  edit has no save or submit action. A random title token plus the exact
  child PID distinguishes this instance from other windows.
- [Interaction layer](../neon/vision/interaction.py) verifies the owned
  foreground window and binds the Phase 4A capture to its exact identity.
  Phase 4B accessibility reading is reused; the action requires exactly one
  enabled control with the matching role, label and physical bounds.
  Partial traversal, expired observations and ambiguous targets fail closed.
- Revalidate foreground/window/process identity, monitor layout, DPI, bounds,
  standard integrity, visibility, coverage and the initial state. Validate
  the native child via fixed control ID, exact parent, thread/process, class,
  enabled state, Unicode support, hit test and password/read-only checks.
  Recheck the control immediately before delivery. Neither OCR content nor
  a model-selected coordinate is used to authorize the effect.
- Deliver one bounded `BM_CLICK` or `WM_SETTEXT` message to the owned
  control, using the existing native timeout implementation. No global
  SendInput, clipboard, shell or arbitrary message selector. This is a
  deliberately narrow fixture, not an OS-level atomic guarantee against
  arbitrary local processes racing native window handles.
- Independently read back both the counter and edit field via bounded native
  messages, confirming unchanged controls/scope and exactly the intended
  state transition. A message return code alone does not establish success.
  Partial or ambiguous delivery is never retried. Cancellation, expiry,
  changed focus/geometry or lost postcondition suppress a success claim.
- Explicit terminal approval uses the same local command boundary as 4A/4B;
  no new model-callable tool, automatic agent plan, provider request, OCR
  action binding or persistent screen data is introduced. The registered
  inventory remains 64 tools and four workflows.

## Automated evidence

Base: Phase 4B commit `88331fdf6bc03ba60c1c99996f1933e89b407e43`
([PR #20](https://github.com/Ajay-Kote/Neon-Ai/pull/20)).
Its [Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53238164931)
passed.

| Check | Result |
| --- | --- |
| 4C-specific tests | **55 passed** |
| Full Linux regression with optional CPU OCR dependencies | **1,474 passed, 13 failed, 2 skipped** |
| Re-run of exact 4B baseline in separate worktree | 1,419 passed, 13 failed, 2 skipped |
| Regression comparison | Identical 13 baseline failure identities; no new failures |
| Tool inventory/dependency checks | Passed; 64 tools, 4 workflows |

Tests exercise the real orchestration/validation code against controlled
native doubles, fixed-message delivery, fixture message callback, approval,
timeout, ownership, expiry, focus/geometry changes, malformed scope,
password/read-only controls, late identity changes, cancellation,
postcondition failure and provider isolation. The Windows-only COM smoke
test and optional pinned intent model asset test skip on the local Linux run.
Windows hosted CI is separate; fixture interaction on a physical desktop has
not been performed. The current code is a development preview.

## Later release qualification

When a suitable Windows machine is available, run both practice commands,
observe the real button and edit field, verify no external program changes,
and test denied approval, focus changes, moving/covering the fixture,
mixed-DPI monitors, ESC and closing the fixture during a request. Validate all
earlier physical observation and grounding gates before enabling actions in
another application. No user laptop operation is required to continue offline
development.

## Next milestone (Phase 4D)

Add bounded recovery outcomes and step-level action reporting. Preserve
one-shot effects and never automatically repeat a possibly delivered action.
Plan a second harmless application adapter with exact identity and explicit
approval, but do not enable external-app effects before fixture qualification.
