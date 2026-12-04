# Changelog

## 0.4.1 (launchers resolved to the real programs)

- Tool discovery follows package-manager launchers to the program behind them: Chocolatey shims (asked for their target with `--shimgen-help`, which exits without starting the target) and Scoop shims (read from the `.shim` file beside them). The target is the program run and hashed; the launcher's hash is recorded beside it in a new optional `launcher` block of the tool record, with `resolved` false if it could not be followed, so a record never claims more than is known.
- Findings: on the Windows CI runner every extractor came from Chocolatey, so the program hash recorded for ExifTool, ffprobe and MediaInfo was the hash of a launcher, which is the same kind of file for every program it fronts and identifies none of them.

## 0.4.0 (Phase 2: acquisition and metadata extraction)

- `geoworkosint.extract`: extractors run as separate processes on a working copy in a fresh folder, with a scrubbed environment, proxies pointed at a closed port, a time limit and (on POSIX) resource limits; the copy is hashed before and after.
- Adapters: ExifTool, MediaInfo and ffprobe (run as separate programs), pikepdf and c2pa-python (run in a separate `python -I` process), and Apache Tika through a server on the loopback interface only.
- Every extraction stores the raw output byte for byte and an extraction-run record (tool, version, program hash, arguments, outcome, isolation) in one ledger event; a second event stores the normalised assertion set, each assertion tracing to its raw tag and value.
- Fixed vocabulary of canonical keys; exact decimal strings (never floats); time-zone status and reliability class on every assertion; flags for ambiguous time zones, null-island coordinates, software processing, edit history and invalid content credentials.
- Consistency checks across extractors (rounding tolerance, time-zone differences versus real conflicts, GPS versus camera clock, implausible dates, capture after upload), recorded as a report in the case.
- `geoworkosint.acquire`: web capture as WARC with the response body as a derivative; platform downloads with yt-dlp or gallery-dl recording the tool, version, program hash and command line, with platform metadata kept as `platform_supplied` claims.
- Compliance: Phase 2 features and requirements implemented; licence register updated (pikepdf, c2pa-python and warcio as the `extract` extra; ExifTool, MediaInfo, FFmpeg, Tika, yt-dlp and gallery-dl as external programs); threats TM-16 and TM-17; method card for metadata extraction.
- Findings while building Phase 2:
  - ExifTool's System:* tags describe the temporary working copy, not the evidence; they are now ignored so that file-system times of the copy are never mistaken for evidence.
  - Tools wrote the same instant with different fractional seconds ("07Z" and "07.000000Z"), which would have produced false conflicts; fractions are now normalised.
  - ExifTool rounds coordinates read from some video location atoms to five decimal places, which differs from the ISO 6709 value by up to about one metre; a rounding tolerance separates this from real disagreement.
  - Against a real Tika server in CI, PDFs were parsed as nothing: Python's HTTP client labels a request body as a web form, and Tika trusted the label. The adapter now sends `application/octet-stream` so Tika detects the real type; the local stand-in server could not have shown this.
  - MediaInfo 26.01 (in CI) no longer gives the ISO 6709 string at all: it writes a readable `Recorded_Location` such as "3.1390°N 101.6869°E / 3.138992°N 101.686890°E", one position per location record in the file. The adapter now parses that form (keeping a second record as a flagged secondary reading) and, for older versions, searches the General track for an ISO 6709 value, recording which field it came from.
  - Location strings written with different precision ("+03.1390" and "+3.139") were compared as text and reported as conflicts; they are now compared by position.
  - The pikepdf library rewrites XMP metadata whenever a file is saved, so PDF parsing opens files read-only in a separate process and never saves.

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
