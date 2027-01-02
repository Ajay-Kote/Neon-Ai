# Phase 5C1 — Read-only Calendar and Windows media status

Status: development preview. First half of roadmap Phase 5C. Base:
Phase 5B commit `05619ff8c27d928d93fbdd26cd62e30557687bb6`
([PR #24](https://github.com/Ajay-Kote/Neon-Ai/pull/24);
[Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53250182623)
1,683 passed, 1 skipped). No live account or physical laptop qualification
was performed here.

## Calendar commands

Install the optional communications requirements in NEON's virtual environment:

```powershell
python -m pip install -r requirements-communications.txt
```

The maintainer must use their own eligible Google Desktop OAuth registration
with the Calendar API enabled. Do not paste tokens, passwords, or OAuth
client secrets into a model conversation. Authorize in your own browser and
enter the local downloaded Desktop client JSON path in the typed terminal.

- `/comm calendar connect`: enter the exact intended Google email, then
  explicitly approve a separate browser authorization. The primary calendar's
  ID must match the address (ASCII case aside), with `primary: true`, owner
  access and a recognized IANA timezone. No events are read on connection.
- `/comm calendar status`: local verified account, timezone and grant expiry.
- `/comm calendar upcoming`: approve the displayed exact 168-hour interval
  (now through seven days, UTC boundaries displayed in the calendar timezone).
  Show at most ten overlapping events from the first page, with title,
  start/end, all-day, recurrence-instance and tentative flags. No pagination.
- `/comm calendar disconnect`: discard local Calendar credentials only.
- `/comm calendar revoke`: explicitly request Google revocation; both local
  Google grants are cleared after an attempt because revocation may affect
  other grants from the same OAuth client. `/comm revoke` likewise clears
  both local grants. Local disconnect does not revoke Google authorization.
- `/clear` and `/exit` discard all local communication state.

The two Calendar scopes are exactly
`https://www.googleapis.com/auth/calendar.calendarlist.readonly` and
`https://www.googleapis.com/auth/calendar.events.owned.readonly`, not the
broader Calendar write or all-calendar event scope. Gmail metadata remains
a separate exact-scope grant. The shared bounded HTTPS transport preserves
the existing Gmail tests. Google authorization uses the same PKCE/loopback
flow, no incremental scope expansion, session-only access (no refresh token
or token file), and rejects mixed, broader or unverified grants. If the same
OAuth registration returns mixed grants, the connector fails closed;
independent eligible client registrations may be required.

### Calendar data boundary

Only fixed [primary calendar-list metadata](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/get)
and [primary event listing](https://developers.google.com/workspace/calendar/api/v3/reference/events/list)
GETs are allowed. No arbitrary calendar IDs, search, body data, attendee
lists, descriptions, URLs, locations, attachments or external actions.
OAuth revocation is a separately confirmed POST fixed to Google's revocation
endpoint.

Each read plan is one-use, expires in at most 90 seconds, and binds to the
original account, timezone and exact interval. Verify identity before and
after the event read; no retries, redirects, partial results or hidden
pagination. Invalid fields, duplicate IDs or recurrence origins, missing
offsets, unknown timezones, cancellation, changed identity, expiry, and
out-of-order or out-of-range events fail closed. Trim untrusted titles and
display them without terminal markup. Recurring occurrences are expanded by
Google (`singleEvents=true`); moved instances may retain a different original
start. Timed endpoints are explicitly offset-bearing and converted to the
calendar's IANA timezone, including DST, using the pinned tzdata package
on both Windows and Linux (rather than host-dependent timezone rules). All-day end dates are exclusive;
ambiguous/nonexistent midnight, offsetless timestamps, and zero-length or
unsupported events are rejected rather than guessed. This is a conservative
preview, not a complete Calendar client. Future civil-time rule changes
require a refreshed tzdata dependency; real provider parity remains a live gate.

## Windows media status

`/comm media status` requires a typed approval. The optional WinRT
dependency is Windows-only. A disposable isolated subprocess asks the
[Windows media session manager](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager)
for the current session and [playback status](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionplaybackstatus)
twice. It compares the source identifier and status snapshots; detects
observed changes, not persistent session identity. It returns only the
sanitized source app ID and state (closed/opened/changing/stopped/playing/
paused), or no current session. Media applications that do not expose a
Windows system media session may not appear. The worker is bounded to ten
seconds and a 4 KiB accepted response; it does not inherit arbitrary API
credential environment variables. No title, artist, thumbnail, audio,
timeline, Spotify/YouTube account data, play/pause, seek or sharing.
No external media API or music is accessed.

## Automated evidence

| Check | Result |
| --- | --- |
| New Phase 5C1 tests | 127 passed, 1 Windows-only skip |
| Targeted communication and CLI regression | 285 passed, 1 skipped |
| Full Linux regression | 1,796 passed, 13 failed, 3 skipped |
| Exact Phase 5B Linux baseline | 1,669 passed, 13 failed, 2 skipped |
| Failure identity comparison | Same 13 existing Windows-sensitive failures |
| Inventory and dependency checks | Passed |

Initial Windows CI: 1,808 passed, 1 failed, 1 skipped. The future Havana DST rule differed between the system and pinned timezone data. The follow-up uses the pinned package consistently across OSes and historical midnight gap/overlap fixtures. [Corrected Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53285822550) passed: 1,811 passed, 1 skipped, 0 failed.

The tests use mocked HTTP/WinRT responses, plus the real Google OAuth
library with simulated callback/token exchange. Windows CI includes a
binding-import/API-signature smoke test, not an interactive physical media
session. No event or media contents are forwarded to a model or TTS; terminal
scrollback can retain displayed titles and source IDs, including local app
paths. Inventory remains 64 model-callable tools and four workflows.

## Remaining acceptance and next milestone

Real Google Calendar OAuth registration eligibility and minimal-scope
authorization, primary-calendar identity and actual events/recurrences
(including DST, all-day, and revocation) must be verified on an explicitly
authorized test account. Physical Windows interactive media status must be
qualified in the user's desktop session with supported media apps. No
successful real account read or playback operation is claimed.

[Phase 5C2](PHASE_5C2.md): isolated preview of a synthetic invitation/event edit, including
exact participant identity, timezone/recurrence conflicts and one-shot
confirmation. No live calendar mutations or media playback controls until
separately qualified. Phase 5A/5B live acceptance and the earlier physical
Windows release gates remain open.
