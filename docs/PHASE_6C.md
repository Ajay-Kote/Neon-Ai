# Phase 6C — controlled local synthetic download practice

## Scope and commands

Phase 6C has a real bounded local file-save path, but uses only in-process
synthetic source responses, not a remote website or browser. Available assets
are exact catalog keys `notes` (ASCII text) and `table` (ASCII CSV). Their
reserved `https://downloads.neon.invalid/files/...` URLs are fixture
identifiers and do not resolve through the Phase 6A public reader. Neither
HTTP requests nor external apps are launched.

```text
/web download list
/web download stage notes
/web download preview
/web download save SAVE <challenge>
/web download status
/web download reconcile
/web download open notes
/web download read OPEN <challenge>
/web download discard
/web download reset
```

The list does not create directories or fetch content. Staging creates one
random temporary directory under the OS temporary location if necessary,
then shows exact source, MIME, filename, byte length, SHA-256 and absolute
destination. No file content is fetched/written until exact one-time typed
approval. No arbitrary URL, path, filename, account data, or executable.
The approved save does not launch or display the file content.

## Save and opening contract

- The preview binds fixture scope/revision, exact asset ID, origin URL, MIME,
  byte length, hash, exact filename, controlled root identity and absolute
  destination, operation ID, one-time challenge and a 90-second deadline.
  Wrong, expired, discarded, changed or tampered approval cannot save.
  Each synthetic asset can be attempted once per fixture scope. A later
  stage cannot replace a current save/open preview or bypass an uncertain
  receipt. No automatic retry.
- Source metadata is checked against the immutable catalog; re-inspection
  happens before dispatch. The single synthetic response must be status
  200, exact source, MIME, byte length, attachment disposition and filename,
  identity encoding and SHA-256. Reject redirects, type/length/hash
  mismatches, unsafe names, wrong source and >8 KiB. No redirect following,
  decoding executable formats or actual remote transfer.
- The controlled directory is created lazily; checked directory identity,
  regular files only, no reparse points/symlinks and an exact filename
  allowlist. On supporting POSIX runtimes, directory-relative operations
  anchor the checked directory descriptor. Windows uses checked absolute
  paths. Existing files, directories and links at the destination are
  collisions, not overwrite candidates.
- Exclusive staging in that directory, bounded write, flush and fsync,
  recheck staging identity, then hard-link publication to the exact final
  filename. Hard-link creation refuses an occupied destination even if
  another file appeared after preview. Remove only the known staging file;
  validate final regular-file identity, length, link count and SHA-256.
  Unsupported filesystems or I/O failures fail closed. Only a verified
  local receipt is reported as saved.
- Cancellation before dispatch does not save. If outcome after publication
  starts is uncertain, never write again; receipt-only reconciliation
  verifies the exact operation, asset, destination and on-disk bytes. Missing
  or invalid receipt remains uncertain. No repeat save until a new synthetic
  fixture is established. A rejected response never publishes a file.
- `open` previews a separate exact receipt and path with a fresh 90-second
  OPEN challenge. `read` consumes it once, verifies identity, size, link
  count and digest, and displays only bounded inert ASCII as untrusted text.
  No shell/OS file association, script execution, app launch or model
  call. Hash verification may read bytes internally without disclosing them.
- Reset, `/web clear`, `/clear` and exit try to remove only verified owned
  practice files and the empty original directory; no recursive cleanup.
  Altered, missing/unverified or unexpected files are not overwritten or
  deleted. Warn if cleanup cannot be confirmed. Discard retains verified
  files/receipts. All grants and receipt records are in process memory.

## Qualification and limitations

This preview is for a trusted local-user environment, not an OS sandbox or
a durable download manager. The code relies on the OS temporary directory,
filesystem, identity reporting and hard-link support. Windows path checks
are not a guarantee against adversarial same-user path races or reparse
point manipulation; POSIX descriptor anchoring is not a guarantee against
all same-user file mutation. Hard-link publication is not a crash-durable
transaction. An uncertain or externally altered file may remain for manual
review; cleanup deliberately does not recursively delete unfamiliar content.
No live public download, authenticated browser, arbitrary file type or
physical Windows acceptance was exercised. Real downloads require a separate
approved fetch/redirect policy, streaming quotas, quarantine/scanning,
durable receipts, hardened per-platform path containment, and qualification.
The opening gate deliberately displays text rather than launching arbitrary
file handlers.

## Automated evidence

- 112 new offline tests; 348 targeted tests passed (including 6A, 6B and CLI).
  Tests cover exact fixture identity, source/metadata/response validation,
  malformed names, preview and destination tampering, overwrite races,
  directory replacement, modified/replaced/deleted/linked files, no partial
  staging on write failure, independent opening approval, expiry,
  cancellation before/after dispatch, receipt-only reconciliation, concurrent
  confirmation, cleanup preservation, and no network/model/child-process.
- Full Linux suite: 2,248 passed, 13 baseline failures, 3 skipped. Exact
  Phase 6B baseline rerun: 2,136 passed, identical 13 failures, 3 skipped.
  No new failures. Dependency and tool inventory checks passed (64 tools,
  4 workflows). Windows offline CI evidence is recorded in the feature PR.

Phase 6 development previews are implemented; live browser and physical
qualification remain open. Next: Phase 7A — consent-scoped local preference
memory with inspect/edit/delete, provenance, retention, and profile isolation.
