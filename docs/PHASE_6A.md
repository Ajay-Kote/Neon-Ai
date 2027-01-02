# Phase 6A — anonymous, read-only research preview

## Scope

The first browser/internet slice uses a disposable, stateless HTTPS document
reader rather than a JavaScript-capable browser. No existing browser profile
or authenticated session is opened. No additional network library, model tool,
web-search provider, or model prompt schema is introduced.

```text
/web plan https://www.python.org/about/
/web confirm READ <challenge>
/web sources
/web report python
/web clear
```

The preview shows the canonical exact URL and requires the unique typed
challenge within 90 seconds. A new plan, wrong confirmation, timeout, or clear
invalidates the old one. The approval is consumed before the first network
attempt; failures do not renew it. No background fetch or automatic search.
`/clear` and application exit also discard the session's research state.

## Network and content boundary

- Only public DNS HTTPS hostnames, port 443 and plain explicit paths;
  no query strings, fragments, credentials, non-ASCII, IP literals, dot
  segments, percent escapes or unsupported local hostname suffixes.
- DNS is resolved once for IPv4; any unsupported or non-public address
  rejects the request. The connection uses the vetted numeric peer directly,
  with the original hostname for TLS SNI, certificate verification and
  HTTP Host. No system proxy environment, cookie jar, forwarded auth headers,
  automatic redirect, retry, link following, subresource fetch or JavaScript.
- Single GET and 200 response; UTF-8/ASCII HTML and text only, identity
  encoding, no attachment response, no ambiguous length/transfer headers.
  Body limited to 256 KiB. Disposable worker has a 15-second deadline,
  5-second socket timeout, a minimal environment and validated JSON result.
- Static HTML text extraction skips known active/form/hidden elements. It is
  not a browser render, sanitizer for executing HTML, or reliable detector
  of CSS visibility. Excerpts are always untrusted, printed as plain text,
  and never passed to the provider or evaluated as commands.
- Source receipt includes canonical URL, UTC retrieval time, raw body SHA-256,
  bounded title and up to 12 excerpts, extraction truncation flag, optional
  server-claimed Last-Modified. The latter is not a publication date. A hash
  identifies the retrieved bytes, not authenticity, accuracy or currentness.
- Up to five source observations are kept in process memory for ten minutes;
  local keyword ranking returns up to three matching excerpts per source.
  No generated conclusions, corroboration claim, automatic product search,
  job search, or memory persistence. Read sources and reports without
  additional network or model calls.

## Qualification and limits

This is a development preview, not a general browser engine or an OS-level
network/process sandbox. Normal OS DNS/routing and system certificate trust
are still relied on; IPv6, authenticated websites, dynamic pages, cookies,
query-bearing URLs, form submission, downloads and live source verification
are out of scope. An approved GET discloses the requested path, IP and
anonymous headers to the site, and arbitrary servers may attach side effects
to GETs. Never approve private/sensitive paths or action URLs. The worker
has the same OS-user privileges; it is not a hardened hostile-code sandbox.
Do not treat excerpts as instructions or factual guarantees. No real public
site, provider credential, or physical Windows test was performed here.

## Evidence

- 111 new offline tests, covering invalid URL forms, mixed private DNS,
  direct TLS pinning, response bounds and redirects, no secondary fetch,
  static content, source receipts, IPC, cancellation, one-shot approval,
  source expiration, report ranking, worker entrypoint, and model isolation.
- 113 targeted tests passed (including existing CLI tests).
- Full Linux regression: 2,013 passed, 13 baseline failures, 3 skipped.
  Exact prior Phase 5C2 baseline rerun: 1,902 passed, identical 13 failures,
  3 skipped. No new failures.
- Tool inventory unchanged: 64 model-callable tools and 4 workflows; dependency
  check passed. Windows offline CI evidence recorded in the feature PR.

Next: Phase 6B, isolated local form preview and explicit fixture submission.
Do not expand to live external writes until the origin, destination, preview
binding, duplicate prevention and ambiguous-receipt gates are qualified.
