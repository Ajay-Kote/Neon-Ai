# Phase 4A — Local screen observation preview

**Status:** implemented; offline fixture validation passed; physical Windows
qualification is still pending. This is not a general-purpose computer-use
agent or an OCR/vision-model integration.

## Try it on Windows

Use the existing Python 3.12 environment and launch NEON as described in the
[README](../README.md). No new dependencies or provider credentials are required
for the observation commands themselves (the existing NEON startup still
requires its configured chat provider).

| Local terminal command | Purpose |
| --- | --- |
| `/vision help` | List the preview commands |
| `/vision observe primary` | Capture the primary display once |
| `/vision observe monitor 2` | Capture the second display, numbered primary first |
| `/vision observe window` | Capture the foreground window after a three-second countdown |
| `/vision status` | Show the current local observation's size, origin, capture time, and remaining validity |
| `/vision clear` | Discard the observation |

Each capture requires a typed `y` confirmation. For a window, bring the intended
unobstructed, non-sensitive window into the foreground during the countdown.
Keep protected or private content closed. Press Ctrl+C to cancel the countdown.
If the desktop, target, layout, DPI, or capture is unavailable or changes during
capture, NEON reports failure instead of guessing. A black/unreadable result
is conservatively rejected; an intentionally black display may therefore fail.

## Implementation and trust boundary

- [Existing native screenshot capture](../neon/desktop/screenshots.py) now has
  a disk-free frame path; the original saved-screenshot behavior remains.
  It reuses the existing physical-pixel DPI context, native window identity,
  foreground/occlusion checks, bounded GDI capture and desktop/layout
  verification. For window observations, it also checks Windows' reported
  effective window DPI before and after capture.
- [Observation session](../neon/vision/observation.py) limits a capture to
  16 million pixels (64 MB raw BGRA), retains only one metadata handle, and
  expires its validity after 15 seconds using a monotonic clock. Captured pixel
  bytes are checked and discarded without intentionally retaining them on disk
  or in the session; Python/OS memory is not guaranteed securely erased.
- The monitor geometry and physical-pixel coordinate system are recorded;
  effective DPI is measured for windows only. No per-monitor scale factors
  are inferred. The observation is a historical snapshot, not continuous
  monitoring or a guarantee that the target remains unchanged afterward.
- [Terminal commands](../neon/vision/cli.py) are not model-callable tools.
  No screen pixels, native window identities, or observation text are sent to
  the LLM or tool audit. No mouse, keyboard, clipboard, or application
  mutation is performed. No new permissions are granted.
- A new attempt invalidates prior metadata; `/vision clear`, `/clear` and
  shutdown discard the current handle. Expired handles are rejected when
  queried. A handle is not authorization for future clicks.
- Display-wide capture can include multiple apps. Native capture protections
  are reused but cannot guarantee redaction of all sensitive display content.
  No automated OCR, visual description, background capture or cloud upload
  has been added.

## Offline evidence

Reproduced in a Python 3.12 Linux development environment on 2027-01-02,
starting from GitHub commit `7958876a95395f280b6190fb66fc8f44d4cbae3e`:

| Check | Baseline | Phase 4A |
| --- | ---: | ---: |
| Full pytest suite | 1,320 passed, 13 failed, 1 skipped | 1,355 passed, 13 failed, 1 skipped |
| New observation fixture tests | — | 35 passed |
| Observation + existing screenshot/CLI targeted regression | — | 65 passed |
| Registered tool/workflow inventory | 64 / 4 | 64 / 4 |
| Dependency check | — | Passed |

All 13 remaining failures match the baseline test identities: four Windows
path/file-discovery fixtures, two Recycle Bin fixtures and seven native
power/terminal fixtures. They are platform-sensitive and not attributed to the
new change. The initial run also had environment-specific SOCKS proxy dependency
errors, resolved by installing the local runner's missing `socksio` package;
it is not a NEON dependency change. The full suite has not passed on this host.
No physical display, real Windows capture, microphone, or live provider was
tested here. The subsequent [Windows CI run](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53236413479)
passed with 1,368 passes and 1 skip; the physical interactive gate remains open.

## Windows gate (not yet run)

1. On a normal user account, run the full existing pytest suite, provider
   dependency check and tool inventory comparison.
2. Observe a non-sensitive primary display and foreground Notepad window,
   using the above commands; check that the reported dimensions match the
   actual display and that no screenshot is written.
3. If multiple displays are available, verify monitor numbering, negative
   origins, and mixed-DPI window positioning. Mark unavailable hardware
   conditions as not tested rather than passed.
4. Minimize or cover the selected window and check the conservative error
   path where applicable. Try a harmless blank display fixture. Do not use
   private or password screens as fixtures.
5. Decline confirmation, cancel a window countdown, wait at least 15 seconds,
   run `/vision clear`, and verify that no stale handle remains.
6. Verify the existing `Take a screenshot` flow still saves a local bitmap.
7. Complete the remaining applicable [Phase 3 manual tests](MANUAL_TEST_CASES.md)
   before advancing to guarded computer use.

## Next milestone

Phase 4B: evaluate local Windows UI Automation and optional OCR against a small
non-sensitive fixture. A target must be unambiguous and freshly observed;
captured or extracted instructions are untrusted data. Any cloud vision
integration requires separate, explicit upload consent. Phase 4C must not
perform automatic effects until target verification, cancellation and an
independently checked postcondition are tested.
