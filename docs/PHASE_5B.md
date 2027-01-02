# Phase 5B — Local draft and one-shot delivery practice

Status: implemented as an **offline development preview**, not a real Gmail
send integration. Builds on [Phase 5A](PHASE_5A.md) without changing its
metadata-only OAuth grant. Base: Phase 5A commit
`c96bd97b3cd40bb97a296acc4218419b47919351` ([PR #23](https://github.com/Ajay-Kote/Neon-Ai/pull/23)).

## Try the practice workflow

Start NEON and use its typed terminal (no provider or Google login is needed
for the practice service itself). Type:

1. `/comm practice draft` — choose exactly
   `recipient-one@practice.invalid` or `recipient-two@practice.invalid`.
   Enter a subject, then a plain-text body ending with a line containing only
   a dot. Optionally choose the generated sample attachment.
2. Inspect the local preview: sender, exact recipient, subject, body,
   attachment name/size/SHA-256 if selected, operation ID, and complete MIME
   SHA-256. The sender is always `neon@practice.invalid`. The sample
   `neon-practice-note.txt` contains only fixed synthetic text.
3. `/comm practice preview` displays the same draft; it does not extend expiry.
4. `/comm practice send` displays the exact preview again and asks for the
   operation-specific `SIMULATE <12 hex characters>` confirmation. Enter
   that exact string to permit one local fixture acceptance.
5. `/comm practice status` shows the current operation outcome.
   `/comm practice discard` drops an unsent draft. If the receipt is
   uncertain, `/comm practice reconcile` checks only the exact local receipt.
   It never attempts a second delivery.

No real address, attachment path, file read, account credential, network
request, remote draft, upload or email delivery is enabled here. Use synthetic
content. The terminal can retain visible text in scrollback; NEON does not
persist or forward that text to the model or TTS. The practice workflow adds
no dependencies and no model-callable tools (64 tools, four workflows).

## Boundaries

- One pending immutable preview at a time, 90-second expiry; 512-byte
  subject, 8,192-byte body, fewer than 100 newline characters, no control
  characters except body newlines. The preview includes the canonical final
  newline. MIME is constructed and independently parsed with the Python
  standard library; the fixed sender, literal recipient, subject, body,
  optional sample attachment and allowed headers must match.
- Approval is tied to the exact preview instance, operation ID, verified
  fixture identities, wire digest, logical-content digest and expiry.
  It is single-use; a stale or altered preview, wrong challenge, recipient
  mismatch or failed preflight cannot authorize a delivery.
- Before entering the simulated transport, record the operation as attempted
  and uncertain and consume the approval. The service and fixture reject
  repeated operation IDs and identical attempted content within the session.
  The bounded session ledger holds no message body or attachment bytes.
- If cancellation or timeout occurs after the possible effect, or receipt
  identity/content is wrong, show uncertainty, never retry, and allow a
  receipt-only lookup. An absent receipt is not proof of non-delivery.
  New drafts are blocked during unresolved uncertainty.
- The fixture stores in-memory receipt metadata only, and its acceptance
  is not evidence of real email delivery. /clear, /exit and /comm disconnect
  discard local practice state. A process restart also loses it; real
  delivery would require a durable, protected operation journal before
  enabling an external effect.

## Automated evidence

| Check | Result |
| --- | --- |
| Phase 5B new tests | 79 passed |
| Targeted communication and CLI tests | 158 passed |
| Full Linux regression | 1,669 passed, 13 failed, 2 skipped |
| Exact Phase 5A Linux baseline rerun | 1,590 passed, 13 failed, 2 skipped |
| Failure identity comparison | Identical 13 pre-existing Windows-sensitive failures |
| Tool inventory and dependency checks | Passed |

Tests cover literal addressing, exact MIME and attachments, Unicode,
bounds, stale/modified previews, one-time approval, duplicate and concurrent
attempts, cancellation before/after the effect, ambiguous receipts,
receipt-only reconciliation, session clearing, no network, and model/CLI
isolation. Windows CI evidence is attached to the feature PR.

## Live send acceptance is still open

The [Gmail send guide](https://developers.google.com/workspace/gmail/api/guides/sending)
describes MIME serialization and delivery through the API; the
[send method](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send)
requires a supported send-capable OAuth scope. Never expand the existing
metadata-only grant silently. Before a live transport is enabled,
independently qualify OAuth eligibility, a separately approved least-privilege
send grant, real sending-account identity, exact recipient selection and
confirmation, approved file selection and immutable content preview,
attachment type/size/upload controls, and a durable operation journal with
privacy-preserving status and reconciliation. Do not assume Gmail provides
idempotency from a message ID or retry a timeout blindly. Exercise all
failure paths, including a real upload failure and uncertain provider
acceptance, in a deliberately authorized disposable test account. None of
those real-mail or physical Windows checks were performed here.

Next development milestone: [Phase 5C1 read-only calendar and media contracts](PHASE_5C1.md);
live Phase 5A/5B and physical Windows qualification remain release gates.
