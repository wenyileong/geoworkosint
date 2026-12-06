# Brief for an independent security review

This brief is for the person or firm asked to review GeoWork OSINT independently (build plan, work package 9.5). The reviewer should have had no part in writing the software. Their report, and the developer's response to each finding, should be kept with the release it concerns.

## 1. What the software is

A desktop workbench that keeps a signed, hash-chained record (the ledger) of everything done with evidence in an investigation, stores the evidence in a content-addressed vault, runs geolocation analyses, and exports bundles that a standalone verifier checks without the main program. It runs on one computer through a local web interface (or a native window), or in an optional server mode with a shared PostgreSQL ledger. The development version handles synthetic data only.

## 2. Security claims to test

The review should try to falsify these claims, each stated in `compliance/threat_model.md` with the feature that makes it:

1. Any change to evidence or to the record after it was made is detected by the standalone verifier (`geoworkosint_verifier`), including truncation, reordering and rewriting with fresh signatures where a checkpoint has been anchored (TM-01 to TM-04, TM-32, TM-41).
2. Actions are attributable to the holder of a key, and a person cannot record what their role does not allow without the verifier reporting it (TM-05, TM-30, TM-36).
3. The local interface cannot be driven by another website, another program or another machine (TM-18, TM-35, TM-44).
4. Hostile input files (pictures, video, sound, map files, track files, bundles, backups) cannot run code, read other files or reach the network (TM-08, TM-16, TM-20, TM-24, TM-34).
5. Encrypted vaults and backups cannot be read without the passphrase or key, and a backup cannot be swapped without detection (TM-37, TM-39).
6. The distributed program is what the repository builds (TM-09, TM-23; hashed lockfile, bill of materials, signed provenance).

## 3. Suggested activities

- Review the ledger, signature and verifier code (`ledger.py`, `case.py`, `geoworkosint_verifier/`), in particular canonical JSON, the chain, checkpoints, receipts and the role book.
- Test the local interface from a browser and from other local programs: token handling, host check, content security policy, every route listed in `ROUTES` in `ui/server.py`, and the case write workflows.
- Feed hostile files to the isolated workers (`extract/pyworker.py`, `geodata/worker.py`) and to the importers; extend the fuzz targets in `tests/fuzz`.
- Review the Windows build (`packaging/`, `.github/workflows/build-windows.yml`) and check a release's provenance with `gh attestation verify`.
- Review server mode against a real PostgreSQL deployment, with the application's database role limited to INSERT and SELECT.
- Run the program on Windows under a standard (non-administrator) account.

## 4. Material provided

The repository at the reviewed tag; `docs/build-plan.md`; the compliance register (`compliance/`); the developer's internal review (`internal-review-phase9.md`); and the test suite, which runs with `python -m pytest`.

## 5. Report

For each finding: a description, how to reproduce it, its severity in the reviewer's judgement, and a recommended remedy. The developer will record against each finding whether it was fixed (with the commit) or accepted (with the justification), as in section 3 of the internal review.
