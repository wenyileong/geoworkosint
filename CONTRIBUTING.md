# Contributing and development rules

This project is developed with AI assistance. The rules below apply to every change, whoever or whatever writes it. They exist because the software is meant to produce evidence that others can challenge.

## 1. Specification first

Every work package starts from a written specification (in `docs/` or the relevant method card) and from the tests that will show it works. Code is written against the tests, not the other way round.

## 2. No first-party cryptographic primitives

Hashing, signatures and key handling use the `cryptography` library (or another library listed in `compliance/licence_register.csv`). First-party code may call these primitives but must not implement them.

## 3. No first-party geodesy, solar or orbital mathematics

Use GeographicLib, pyproj and Skyfield (from Phase 3). First-party code may wrap them, and every wrapper must state its reference frames (true, magnetic or grid north; UTC or local time; datum).

## 4. No first-party file-format parsers

Metadata comes from the extractor suite (from Phase 2). First-party code only maps extractor output to project records.

## 5. Clean-room record

Open-source projects and documents consulted for design ideas are logged in `compliance/clean_room_log.md`. Their code is not copied.

## 6. Dependencies

Every dependency is declared in `pyproject.toml` and registered in `compliance/licence_register.csv` with its tier:

- Tier A (permissive): may be imported.
- Tier B (copyleft): may only be run as a separate program, and is not bundled.
- Tier C (AGPL, non-commercial): not used.

The compliance checker enforces this. Hash-pinned lockfiles and a software bill of materials are added in a later phase.

## 7. Traceability

- New features are added to `compliance/features.csv` and justified by at least one requirement in `compliance/rtm.csv`.
- Tests declare what they cover with a line such as `Covers: T-LEDGER-001` in the test's docstring.
- A requirement may be marked Implemented or Verified only when its features are implemented and its tests exist. The checker enforces this.
- Run `python -m geoworkosint.compliance .` before every commit; it must report zero errors.

## 8. Review checklist for every change

- Units and reference frames are explicit.
- Time values say whether they are UTC or local, and local times say whether the offset is known.
- Untrusted input (files, network responses, user text) is validated before use.
- No floating-point numbers enter hashed records; decimals are strings.
- Every change of state in a case emits a ledger event.
- Workers that parse files make no network calls.

## 9. Commits

Commits are made in the author's name only. Commit messages and pull request descriptions contain no AI attribution, session links or session details. AI assistance is acknowledged in the README.
