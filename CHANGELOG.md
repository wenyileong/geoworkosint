# Changelog

## 0.3.0 (file management: inventory and custody transfers)

- `geoworkosint.inventory`: read-only schedule of every object in a case with its provenance, status, integrity and use history (views, derivations, exports, tombstones), CSV export, lookup of outside files by content, and a list of vault objects no event accounts for.
- `geoworkosint.custody`:
  - `transfer_case` moves (handoff) or copies a case to another folder; `export_bundle` and `import_bundle` do the same between devices through a single ZIP file.
  - Every transfer is staged beside the destination, checked against a SHA-256 manifest and by the verifier, and only then named. Nothing is overwritten; failures are rolled back and recorded.
  - Handoffs leave the source read-only; copies carry a notice and refuse writing; `Case.abort_transfer` recovers from a lost bundle.
  - `transfer_objects` sends individual objects between cases with provenance at both ends.
- Verifier: handoff and receipt rules, copy-notice checks, layout checks for stray files and interrupted writes, `compare_ledgers` (identical, prefix, fork or unrelated) and `verify_object_provenance`.
- New event types: `transfer.out`, `transfer.in`, `transfer.abort`, `object.export`; ingest may carry a provenance block.
- Design decision recorded: a handoff must be followed immediately by its receipt or an abort, so two live copies of a case cannot both grow without the verifier noticing.

## 0.2.0 (Phase 1: evidence vault, audit ledger, standalone verifier)

- Content-addressed, write-once evidence vault with SHA-256 and SHA3-256 digests, read-only objects, verified reads and tombstoning.
- Append-only ledger: SQLite with UPDATE/DELETE triggers plus a JSON Lines mirror, RFC 8785 canonical hashing (float-free subset), hash chaining, Ed25519 signatures with domain separation, key introduction and revocation, RFC 9162 Merkle checkpoints and RFC 3161 anchoring (optional `anchor` extra).
- Standalone verifier package (`geoworkosint_verifier`, command `geoworkosint-verify`) that does not import the application, with text and JSON reports, external witnesses and trusted time-stamping roots.
- `Case.open` refuses to write to a case that fails verification unless explicitly allowed, and then records an incident first.
- Findings while building Phase 1:
  - The RFC 3161 client library hashes with SHA-512 by default; requests now set SHA-256 explicitly and the verifier accepts either.
  - A time-stamp token whose signature was not checked against a trusted root was being counted as an anchor; it now raises a warning and is not counted.
  - A note event was committed to the database even when the mirror was damaged; the ledger now refuses to write while the mirror is damaged or ahead.
  - A failed ingest could leave an object in the vault that no event accounted for; the object is now removed again.
  - Reading a tombstoned object was reported as an integrity failure; it is now refused with an accurate reason.
  - On Windows, tests rewrote the mirror in text mode, turning line endings into CRLF. The tests now write bytes, the verifier names line-ending conversion explicitly, and `.gitattributes` stops Git from converting files.
  - A test assumption was wrong: an inclusion proof can be valid for more than one tree size. The checkpoint, which is signed and states the size, is what binds it.

## 0.1.0 (Phase 0: specification and governance)

- JSON Schemas (draft 2020-12) for ledger events, evidence items, derivatives, extraction runs, metadata assertions, observations, constraints, model runs, claims and reviews, with valid examples and 28 deliberately invalid mutation cases.
- Compliance artefacts: frameworks list, feature list, requirements traceability matrix, licence register with tier policy, threat model, method-card template and a worked method card for the audit ledger, clean-room log.
- `geoworkosint.compliance` checker that cross-validates all of the above against each other, against `pyproject.toml` and against the test suite.
- Findings while building Phase 0:
  - The checker found a schema bug: observation values used `oneOf` over "decimal string" and "string", so every decimal matched both branches and valid observations were rejected. Changed to `anyOf`.
  - The checker found that the append-only store feature (LEDGER-08) was not justified by any requirement; it now supports R-005.
