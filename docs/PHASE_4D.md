# Phase 4D — Bounded read recovery and step-level reporting

**Status:** development preview implemented, not a qualified external-app
release. The maintainer deferred physical Windows validation so development
can proceed without requiring their laptop. The fixture and earlier physical
gates remain open.

## User-visible behavior

The existing typed commands remain the only action entry points:

- `/vision practice click`: preview and approve one increment of a new
  disposable NEON practice window.
- `/vision practice type`: preview and approve a fixed, unsaved text value
  in the same kind of fixture.

Both explicitly disclose that a local inspection timeout may trigger one
read-only retry of the same window. Enter exactly `y` to approve. No new
provider tool, vision upload, arbitrary coordinates, input selector, or
external application action is enabled. Ordinary observation, accessibility
inspection and OCR commands retain their one-shot behavior.

## Recovery contract

1. The original verified window identity, bounds, screen layout, DPI and
   15-second observation deadline are retained only within the approved
   practice command.
2. Only an actual isolated UI Automation subprocess timeout is recoverable:
   a specific `ReadingTimeout` from the read worker. Invalid, partial,
   unavailable, protected, blank or ambiguous observations are not retried.
3. On that timeout, discard the stale handle, report the retry, check
   cancellation and the original deadline, then revalidate the exact owned
   foreground fixture and its pristine native state. Capture only the same
   window and verify the original geometry, layout and DPI. Compare the
   native state again after grounding. Focus drift, state change, expiry,
   scope mismatch, unknown controls or failure stop before delivery.
4. The refreshed observation expires **no later than the original deadline**;
   the worker receives at most the remaining time (and its normal 12-second
   worker ceiling). There is no renewed approval, loop, second retry, or
   fallback to OCR/coordinates. Native OS operations are not an atomic
   guarantee or a hard process-wide real-time deadline.
5. Enter the existing native delivery boundary only once. Never repeat a
   possibly delivered click or text edit, even when a timeout, cancellation,
   focus change or readback failure occurs. Independent native readback is
   also one-shot. No rollback is assumed.

Code: [recovery outcomes](../neon/vision/recovery.py),
[interaction](../neon/vision/interaction.py),
[observation lifetime](../neon/vision/observation.py),
[worker timeout](../neon/vision/grounding.py),
[terminal report](../neon/vision/cli.py).

## Step results and failure handling

The terminal provides a local step report: fixture launch, foreground,
observation, grounding, optional recovery, precheck, one-shot delivery,
independent readback, cleanup request and observation discard. The report
contains only predefined step identifiers/statuses, not platform exceptions,
screenshot pixels, labels, edit values, window handles or coordinates.

| Outcome | Meaning |
| --- | --- |
| Verified | Exact intended result was independently read back within the approved scope and lifetime. |
| Not delivered | Stopped before entering the native delivery boundary; no effect was attempted. |
| Cancelled | Cancelled before entering the native delivery boundary. |
| Uncertain | Entered the delivery boundary, but full completion is not established. The effect may have occurred. No automatic retry. |

The cleanup step records that cleanup was requested; the fixture also has
a one-minute self-close timer. This is not independent proof of termination.
NEON retains no screen content or report in long-term storage and does not
send it to the LLM. Console scrollback is not erased.

## Automated evidence

Base: Phase 4C commit `8d4923bf4b8c74166922670b9e37d849d309e2bc`
([PR #21](https://github.com/Ajay-Kote/Neon-Ai/pull/21)).
Its [Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53240876870)
passed **1,488 tests, 1 skipped, 0 failed**. All tests were offline/synthetic.

| Check | Result |
| --- | --- |
| Targeted vision regression | 193 passed, 1 Windows-only smoke skip |
| 4D additions | 39 new passing tests |
| Full Linux regression with optional OCR | 1,513 passed, 13 failed, 2 skipped |
| Tool inventory and dependency checks | Passed; 64 registered tools, 4 workflows |

The 13 Linux failures concern previously failing Windows-specific file,
terminal and power behavior; see exact baseline comparison in PR evidence.
The Windows hosted regression for 4D is separate. The real-worker integration
test exercises the actual local reader using a controlled subprocess double:
the first allowed timeout is 12 seconds, and the second is limited to 3
seconds with exactly the same scoped IPC payload. The suite covers second
timeout, focus/identity/monitor/DPI drift, expired or blank recapture,
changed controls, cancellation before and after delivery, private exception
redaction, partial step report and failed cleanup. It does not certify
actual Windows UI interaction.

## Deferred second-app qualification

The next candidate is an explicitly identified Windows Calculator instance
with a disposable, non-sensitive test state, one approved fixed digit input,
and independent UI state readback. This is a design candidate, not an
implemented or enabled external adapter. Existing Phase 3 Calculator features
are unchanged. Do not add a model-callable UI selection tool, use OCR to
authorize a click, or enable a new external-app adapter before both the
practice fixture and the earlier physical Windows gates are qualified.
Use the same failure and delivery contracts if the adapter is later approved.

Phase 4 development previews 4A–4D are implemented; full release acceptance
is deferred. Phase 5A can be developed as a separate scoped, read-only
connector contract without enabling any external account writes.
