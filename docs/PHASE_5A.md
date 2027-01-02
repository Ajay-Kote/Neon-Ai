# Phase 5A — Explicit Gmail metadata-only connection

**Status:** first official-API connector implemented and tested with synthetic
accounts, OAuth responses and mail headers. No actual account authorization
or live mailbox request has been performed; live eligibility and acceptance
are open. This is a typed development preview, not unrestricted messaging.

## Why Gmail first?

The existing Phase 5 roadmap requires identity, least-privilege authorization
and untrusted content handling before writes. The
[Gmail API scope documentation](https://developers.google.com/workspace/gmail/api/auth/scopes)
describes `gmail.metadata` as metadata access without message bodies.
It is still a **restricted Google OAuth scope**, and app verification or
testing eligibility can be required. This preview is not a bypass for
Google's consent, verification, organization or account policies.

The [official desktop OAuth flow](https://developers.google.com/identity/protocols/oauth2/native-app)
and [Google OAuth library](https://googleapis.dev/python/google-auth-oauthlib/latest/reference/google_auth_oauthlib.flow.html)
support browser-based authorization and PKCE. NEON requests a single explicit
scope and an online, short-lived grant. WhatsApp, Telegram, calendar and
media adapters remain planned and need their own eligibility review.

## Setup for later qualification (not required for offline development)

1. Use a Google Cloud project you control. Enable the Gmail API; configure
   the OAuth consent screen, scope and authorized test users as applicable.
   Only proceed if the intended account and client are permitted to use the
   restricted scope. Consult Google's current verification requirements.
2. Create a **Desktop app** OAuth client and download its client JSON to a
   private local path outside the repository. Do not paste the file, API
   key, access token, OAuth code, or password into chat or commit it. NEON
   adds ignore patterns for common downloaded client filenames.
3. Install the optional local dependency:
   ```powershell
   python -m pip install -r requirements-communications.txt
   ```
4. Start NEON and type `/comm connect gmail`. Provide the exact intended
   account address and local OAuth client JSON path, review the preview,
   and type `y` if you approve. Complete Google's own authorization page
   in the system browser. The callback is loopback-only. NEON then verifies
   the authenticated account using Gmail's profile API before retaining
   local access. Do not authorize a different account or override browser
   security warnings. If Google declines access, stop and resolve project
   eligibility rather than attempting to work around it.

The optional library is imported only for the connect command; existing
voice and desktop commands do not require it. No Google client or token is
bundled. No real account is required to run the offline tests.

## Commands

| Typed command | Effect |
| --- | --- |
| `/comm connect gmail` | Explicit browser consent for one short-lived metadata-only session, exact account verification. |
| `/comm status` | Show the local verified address and expiry; no network read. |
| `/comm inbox` | Preview account and request typed consent; read at most five inbox message headers (From, Subject, Date) and display locally. No page continuation. |
| `/comm disconnect` | Discard local access; does not revoke Google's grant. |
| `/comm revoke` | Separately approved OAuth revocation request; discard local access even when delivery is uncertain. |
| `/comm help` | Show help. |

`/clear` and `/exit` also discard local access. Remote OAuth authorization may
remain after local disconnect, expiry, rejection or exit. Review or remove
it in [Google Account permissions](https://myaccount.google.com/connections)
if necessary; revocation may affect other tokens/grants for the same client.
NEON reports whether Google acknowledged its revocation request, not whether
every other application session has ended.

## Account and data boundaries

- [Contracts](../neon/communication/contracts.py): frozen account and
  header records, scope and lifetime validation, bounded sanitized untrusted
  header display and fixed safe errors. Private data is omitted from repr.
- [OAuth](../neon/communication/oauth.py): accept only a bounded Desktop
  registration with Google's expected endpoints, the official installed-app
  library with PKCE and OAuth state verification, random loopback port,
  a 120-second callback wait, one HTTPS token exchange, no environment
  proxy/netrc and no redirects. Request only the metadata scope without
  incremental scope expansion; reject broader or unverified scope responses,
  unexpected token types and nonpositive or over-one-hour lifetimes. Raw
  token responses are bounded and SDK request/response logs suppressed.
  No refresh token is retained or used and no token file is written. SDK
  and socket deadlines are not a guarantee against hostile local processes
  or an absolute real-time limit.
- [Gmail API](../neon/communication/gmail.py): fixed HTTPS profile, inbox
  listing and individual metadata endpoints; no arbitrary URL, search,
  query, message ID or pagination action is user/model-selectable. Request
  only allowlisted fields and the three headers using the documented
  [messages.get metadata format](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/get).
  No email body, snippet, attachment, read-state change, send, draft, trash,
  delete, or other mailbox mutation. Responses are size-bounded, checked
  for unexpected fields, malformed/duplicate IDs and JSON keys, matching
  IDs, inbox membership and duplicate/unexpected headers.
- [Session](../neon/communication/session.py): exactly one active grant,
  independently verified account, each read requiring approval bound to
  the exact in-memory account object. Recheck account before and after reads;
  expiry, revocation, permission failure or account mismatch fail closed.
  A bounded 40-second read budget and per-request timeout apply; no automatic
  retries. Any failure discards the entire unpublished partial preview.
- [Terminal](../neon/communication/cli.py): standalone typed commands,
  separate approval for connection, read and remote revocation, no automatic
  forwarding to the conversation or TTS. All mail headers are labeled
  untrusted and displayed without terminal markup. Sender/Date headers
  are not authentication or proof of truth. The terminal scrollback may
  retain displayed headers; NEON does not persist them or send them to an LLM.
  No new model-callable tool: inventory remains 64 registered tools and
  four workflows.

## Tests and remaining acceptance

Base: Phase 4D commit `475b6fed600b6459aa065613745e13493f8dada2`,
[PR #22](https://github.com/Ajay-Kote/Neon-Ai/pull/22), with
[Windows CI](https://github.com/Ajay-Kote/Neon-Ai/actions/runs/53241839076)
passing 1,527 tests and skipping one.

| Check | Result |
| --- | --- |
| Communication and terminal regression | 79 passed |
| New Phase 5A tests | 77 passed |
| Full Linux regression | 1,590 passed, 13 failed, 2 skipped |
| Tool inventory and dependency checks | Passed |

The test suite exercises the real Google OAuth library's authorization URL,
PKCE challenge, state validation and token exchange with a simulated callback
and mocked HTTP response, not a real browser or Google account. It verifies
exact OAuth scopes, endpoint restrictions, denial, account mismatch,
expired/revoked tokens, permission and rate-limit errors, bounded results,
malformed data, prompt injection in header text, no partial results, one-shot
revocation, no token/header logging, and CLI/model isolation. Linux baseline
comparison and Windows CI evidence are recorded in the feature PR.

For live acceptance, the maintainer must supply their own eligible OAuth
registration, authorize the requested metadata scope in their own browser,
verify the correct account, check real inbox metadata, deny consent, test
expiry and revoke on a disposable test account. No live mail read has been
performed, and no restricted-scope verification is claimed.

## Next milestone

[Phase 5B](PHASE_5B.md): an isolated draft-and-send **preview** tests the exact
account, recipient, content, explicit approval, idempotency and ambiguous
delivery contracts. No actual sends until the separate send scope and live
qualification are explicitly approved; do not broaden 5A metadata grants.
