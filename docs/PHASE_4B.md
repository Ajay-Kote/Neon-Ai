# Phase 4B — Read-only screen grounding preview

**Status:** both local readers implemented; offline fixtures and synthetic
OCR validated. Windows CI is the automated gate; real interactive Windows
desktop validation remains required before general application effects. The maintainer deferred
physical verification for the restricted [4C fixture development](PHASE_4C.md).

## Try the commands

Start NEON with its usual Python 3.12 environment. Install updated base
requirements for Windows UI Automation (COM adapter is Windows-only):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For optional CPU-only OCR (bundled models; no API key or separate OCR executable):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-vision.txt
```

| Local command | Reads |
| --- | --- |
| `/vision inspect window` | Eligible accessible controls, labels, physical bounds, enabled/disabled state |
| `/vision read window` | Visible OCR text lines, confidence and physical bounds (optional OCR install) |
| `/vision observe window` | Capture metadata only (Phase 4A) |

Each command asks for a typed `y` and allows three seconds to bring the
intended non-sensitive window into the foreground. Keep it in front during
the read. Starting a new read invalidates the previous observation. Results
are displayed once, then discarded from the NEON session. The terminal's own
scrollback may still contain displayed text. The commands are local terminal
features, not model-callable tools, and neither does any clicking, typing,
focusing, submitting, recording or cloud upload.

## 4B1 · Accessibility grounding

- [Grounding contract and scoped reader](../neon/vision/grounding.py) and
  [Windows worker](../neon/vision/uia_worker.py) extend the Phase 4A verified
  window observation rather than adding a desktop-wide automation agent.
- Use the Windows UI Automation control tree rooted at the exact foreground
  window handle. The lightweight open-source `comtypes` binding provides the
  native COM interface; a bounded walker avoids the broader action APIs of
  general-purpose automation frameworks.
- A separate process checks foreground, process/window identity, display
  layout, physical window bounds, DPI and existing capture eligibility
  before and after reading. It reads one child/sibling at a time, with limits
  of 240 visited nodes, 12 levels and 80 output controls. The parent caps
  execution at 12 seconds or the remaining Phase 4A observation lifetime,
  whichever is shorter, and rejects invalid output or expired observations.
- Password and offscreen nodes, other-process subtrees and document/list/data
  subtrees are skipped. Ordinary edit/combobox roles may be shown without
  names or values, and their descendants are not read. Eligible labels are
  sanitized, truncated to 120 characters and displayed literally. Password
  flags and labels depend on the target application's accessibility provider;
  this is not a guarantee of arbitrary secret redaction.
- Some modern applications use out-of-process controls or do not expose
  accessibility metadata. These are deliberately incomplete, not silently
  filled with guessed buttons. No UIA control patterns are invoked.

References used in evaluating the adapter:
[Microsoft UI Automation tree](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-treeoverview),
[control type IDs](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-controltype-ids),
and [comtypes client](https://comtypes.readthedocs.io/en/stable/client.html).
The existing project considered pywinauto; the narrower COM interface is
sufficient for this read-only slice.

## 4B2 · Optional local OCR

- [OCR contract](../neon/vision/ocr.py) and
  [isolated worker](../neon/vision/ocr_worker.py) use RapidOCR 3.10.1 and ONNX
  Runtime on CPU. The two small PP-OCRv6 model files are already in the pinned
  Python package. Their SHA-256 hashes are verified; missing or changed
  weights fail closed. All RapidOCR optional download paths are disabled,
  ONNX telemetry is disabled, and the library receives an in-memory BGR
  array rather than a filename or URL. No visualizations are generated.
- The worker captures only the same verified foreground window as the
  approved Phase 4A observation. The identity is checked **before** reading
  pixels, and identity, bounds, topology and DPI are compared again before
  running inference. It retains only an in-memory frame transiently.
- The raw capture limit remains 16 million pixels; OCR preprocessing limits
  the longer side to 1,800 pixels and ONNX Runtime uses two intra-op CPU
  threads and one inter-op thread. Recognition is primarily a Chinese/English
  bundled model. Hindi OCR is **not** qualified in this preview.
- OCR returns up to 80 text lines above 0.65 model confidence, with sanitized
  text and physical-pixel bounding rectangles mapped from the captured
  window. The confidence is a model score, not a calibrated accuracy
  guarantee. Recognition can miss or misread small, stylized or translated
  text; no coordinates authorize future actions.
- OCR sees visible pixels, so sensitive content must be closed **before**
  consenting. It does not guarantee redaction. No screenshots or recognized
  text are written intentionally by NEON to files, audits or LLM context.

Reference: [RapidOCR documentation](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/install/).
Only the package's small bundled weights are selected; larger or additional
language models are not downloaded by this feature.

## Validation evidence

Development baseline: Phase 4A commit
`538279e9340956054f751f6b152b7b5fc6d8bb21` (PR #20). That baseline
[passed Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53236413479):
1,368 passed, 1 skipped.

| Check | Phase 4B Linux result |
| --- | --- |
| New UIA/OCR tests | 64 passed, 1 Windows COM smoke skipped |
| Targeted vision, screenshot and CLI regression | 129 passed, 1 skipped |
| Full suite | 1,419 passed, 13 failed, 2 skipped |
| Existing Linux test failure identities | Unchanged (same 13 as 4A baseline) |
| Tool/workflow inventory | 64 / 4, unchanged |
| Dependency check | Passed |
| Real bundled OCR model on generated two-line image | Read “NEON READY” and “Local OCR 2027”; no network access required |

The Windows CI workflow installs optional OCR dependencies and exercises the
COM initialization smoke test plus a real synthetic OCR fixture. The CI
result for this revision should be recorded in the pull request. Automated
fixtures do not certify physical Windows capture or all application UI trees.

## Physical Windows gate

1. Inspect harmless Notepad or Calculator controls; verify the reported
   visible labels, disabled state and physical bounds. Confirm edit text is
   not returned even if a non-sensitive sample value exists in an edit field.
2. Read the same non-sensitive window using OCR; check words and positions
   against the actual display. Compare English text with small and scaled
   text; do not report unsupported language tests as passed.
3. Decline either command, cancel countdown, move/cover/minimize the window
   during the read and confirm conservative failure or a valid historical
   capture rather than a speculative click. No output should enter the LLM.
4. Run the prior Phase 4A/3 gates, especially mixed DPI and permissions.

## Next: Phase 4C

See the [implemented Phase 4C fixture preview](PHASE_4C.md). It uses a tightly
scoped, explicitly approved mutation in NEON’s own harmless UI fixture,
using fresh verified target identity and independent postcondition checks.
No automatic clicking based on OCR alone; no unrestricted computer use.
