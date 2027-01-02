# Phase 6B — local synthetic web form practice

## Scope and commands

A separate typed-only workflow inspects an in-memory synthetic HTML form,
stages exact choices and simulates an approved acceptance. It does not
submit to a browser, use an HTTP client, visit the fixture domain, collect
arbitrary inputs or add a model-callable tool.

```text
/web form inspect
/web form stage python beginner
/web form preview
/web form apply SUBMIT <challenge>
/web form status
/web form reconcile
/web form discard
/web form reset
```

The synthetic page is `https://forms.neon.invalid/practice`, form
`neon-practice`, and destination `https://forms.neon.invalid/submit`, using
POST and application/x-www-form-urlencoded. These are fixture identifiers,
not reachable network targets. The Phase 6A public reader rejects the
reserved suffix. Only these synthetic enum choices are permitted:

- topic: python, testing, research
- level: beginner, advanced

No names, addresses, credentials, payment data, files, user-supplied HTML,
arbitrary values, cookies, hidden fields or real personal information.
No automatic submission, account access or job application.

## Exact preview and local acceptance contract

1. A strict HTMLParser-supported fixture grammar verifies one form, explicit
   same-origin destination, POST method, encoding, exact two required
   controls and a single submit button. Unexpected structure, attributes,
   controls, action/method overrides, base tags or scripts cause rejection.
   It is deliberately not a general HTML sanitizer/browser or arbitrary
   website inspector. Page text is not used for commands, labels or grants.
2. The preview binds fixture scope, page/origin/form/destination, document
   SHA-256 and revision, exact ordered values, encoded body, content digest,
   operation identity, one-time challenge and 90-second deadline. No
   changed or expired preview can authorize an acceptance. Old previews
   cannot survive reset, discard or clear. Wrong confirmation consumes
   the preview. Staging a second preview requires discarding the first.
3. The service reinspects before dispatch, then the fixture also reinspects
   under its own lock at acceptance. Approval is consumed before dispatch.
   Concurrent confirmations, repeat operation IDs and identical value
   submissions cannot create duplicate acceptance within a fixture scope.
4. Cancellation before dispatch causes no acceptance. After dispatch,
   exceptions (including timeout or cancellation) or wrong/missing receipts
   leave the outcome uncertain. The exact operation ID, scope, destination,
   content digest and acceptance status must match a local receipt.
   Reconcile only looks up the receipt; an absent/invalid receipt does not
   prove failure and never triggers another acceptance. A session with an
   uncertain attempt cannot stage another form until reconciliation or explicit
   fixture reset. There is no automatic retry.
5. All state is bounded and in memory. Discard clears only the pending
   preview, retaining attempts and receipts. Reset, `/web clear`,
   `/clear` and exit discard only the synthetic fixture and create a new
   scope; they do not undo a real transaction. Identical value combinations
   may be practised again only after reset.

## Automated evidence

- 123 new offline tests, 236 targeted tests passed (including Phase 6A and
  CLI). Coverage includes destination/action/method/encoding swaps, HTML
  structure and prohibited/sensitive controls, untrusted page instructions,
  source revision/document changes, exact field and preview binding,
  expiry/discard, cancelled/ambiguous outcomes, receipt reconciliation,
  concurrency/duplicates, reset scope, no network/process and model isolation.
- Full Linux regression: 2,136 passed, 13 failures, 3 skipped. Exact prior
  Phase 6A baseline independently rerun: 2,013 passed, identical 13 failures,
  3 skipped. No new failures. Dependency and 64-tool/4-workflow inventory
  checks pass. Windows offline CI evidence recorded in the feature PR.

## Release gates and next phase

This development preview does not implement real browser control or an OS
sandbox. Live forms, login/credential flow, real HTML rendering, real provider
writes, durable transaction journal, server-side idempotency/reconciliation
and physical Windows validation are unqualified. In-memory fixture receipts
are not suitable evidence of actual website acceptance. The strict fixture
grammar and synthetic choices are intentional limitations.

Next: Phase 6C, controlled download preview with bounded synthetic/local
fixture, origin and exact destination binding, path/overwrite/type/size
checks, and a separate opening gate. Do not enable arbitrary live downloads
as a side effect of research or form practice.
