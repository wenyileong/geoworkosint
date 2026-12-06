# Internal security review, Phase 9

Version reviewed: 0.11.0 (development, synthetic data only). Date: 6 December 2026.

This is the developer's own review (work package 9.5). It is not the independent security review the build plan requires before the software is relied on; that review must be carried out by a person or firm with no part in writing the code, using the brief in `independent-review-brief.md`. Until it has been done and its findings closed or accepted, the Phase 9 exit gate is met only in part.

## 1. Scope and method

The review covered the Python packages `geoworkosint` and `geoworkosint_verifier`, the local interface (server and page script), the Windows build and its workflows, and the server-mode components added in Phase 9 (PostgreSQL ledger, object-lock replicas, transparency log). It used four methods:

1. **Threat-model walk-through.** Each of the 45 threats in `compliance/threat_model.md` was read against the code that mitigates it, and the stated mitigation was checked to exist and to be tested. Five threats (TM-41 to TM-45) were added for the Phase 9 components.
2. **Static analysis.** Bandit 1.9.4 over `src`, at all severities, then triaged. Medium and high severity findings are now checked on every push (CI job `security-scan`).
3. **Dependency audit.** pip-audit 2.10 against `requirements/build-windows.txt`, the hashed lockfile from which the Windows program is built, also on every push.
4. **Fuzzing.** Hypothesis fuzz targets (`tests/fuzz`) for every parser that reads untrusted input, run briefly on every push and at length each night (`.github/workflows/fuzz.yml`).

## 2. Results

Bandit reported no high-severity findings. Of the medium-severity findings, eight concerned SQL statements built with string formatting and six concerned `urllib.request.urlopen`. pip-audit found no known vulnerabilities in the locked build dependencies. An audit of the whole development environment found advisories for pypdf and soupsieve, which this project neither declares nor ships (they belong to other tools in that environment). Fuzzing found four defects (SR-01 to SR-04).

## 3. Findings and their disposition

| ID | Finding | Severity (reviewer's view) | Disposition |
|---|---|---|---|
| SR-01 | The bundle verifier stopped with an exception, rather than a failed check, when `manifest.json` was valid JSON of the wrong shape (fuzzing) | Medium: a crafted bundle could stop a recipient's check without a clear result | Fixed: the manifest's shape is checked before any of it is used (`verify._manifest_shape`) |
| SR-02 | Reading a backup's header let decoding errors escape instead of reporting an unreadable backup (fuzzing) | Low | Fixed: reported as `BackupError` |
| SR-03 | Track files (CSV and GPX) were accepted with latitudes beyond 90 degrees, longitudes beyond 180 degrees, `NaN` or infinite values, or non-positive uncertainty (fuzzing) | Medium: a wrong position could enter an analysis without warning | Fixed: every point is checked (`m6_tracks._track_point`) |
| SR-04 | A malformed CSV track file raised the CSV module's own error instead of `ValueError` (nightly fuzzing) | Low | Fixed |
| SR-05 | The transparency-log client accepted any URL scheme, so a `file:` address could be read | Medium | Fixed: only http and https are accepted; all six `urlopen` calls are now either checked or loopback-only, each with its reason in the code |
| SR-06 | SQL text built with the table name and a row limit by string formatting (server ledger, transparency log) | Low: both values were constants or integers, so not exploitable | Fixed: literal table names and bound parameters throughout |
| SR-07 | Backup restore accepted archive member names that, on Windows, could resolve outside the restore folder (backslashes, drive letters, drive-relative names such as `C:x`) | Medium: exploitation needs a backup encrypted to the restorer's own passphrase or key, but the check should not depend on that | Fixed: the same rules as case bundle import (`backup._safe_member`), with a regression test |
| SR-08 | The transparency log's SQLite connections were not closed after use | Low | Fixed |
| SR-09 | A case opened in the interface could not be written from the server's request threads (SQLite thread affinity) | Functional, found while building the interface write workflows | Fixed: each open case is used by one request at a time under its own lock |
| SR-10 | The ledger's metadata (names, hashes, justifications) is not encrypted at rest, only the vault's objects (TM-37) | Low | Accepted by design: the record must be checkable without the vault's key; documented in the threat model and README |
| SR-11 | Restricted (data-protection) objects can be read outside the software by someone holding the vault's files and passphrase (TM-40) | Medium | Accepted: restriction is a record-level control; the README says so |
| SR-12 | Split views of a transparency log (different receipts to different parties) are not detected automatically (TM-42) | Medium (server mode only) | Accepted for now: detection needs tree heads compared between parties; to be considered if server mode is deployed with an external log |
| SR-13 | Object-lock replicas are tested against an S3 emulator, not against a cloud provider's service | Medium (server mode only) | Accepted for now: before relying on it, test with the chosen provider; the README says so |
| SR-14 | A case left open for work in the interface can be used by anyone at the computer (TM-44) | Low | Accepted with mitigation: actions are signed by the key that opened the case; the case closes after an hour unused and when the interface stops |
| SR-15 | The transparency log server's registration endpoint is unauthenticated (TM-45) | Low (server mode only) | Accepted with mitigation: the server binds to this computer by default; a shared log must sit behind an authenticating, rate-limiting proxy |
| SR-16 | `scripts/build_windows.bat` upgrades pip without a hash before installing from the lockfile | Low | Accepted: local builds only; the CI build that produces releases does not do this |

No finding is open. Nine were fixed; seven are accepted with the justification above, and each accepted finding is recorded in the threat model or the README so that a user of the software can see it.

## 4. What this review could not establish

The review was done by the developer, with the developer's assumptions. It did not include manual penetration testing of the interface from a browser, review of the C and Rust libraries the program loads (cryptography, pyrage, GDAL, PyInstaller's bootloader), or testing on a Windows computer under a restricted account. These are among the points for the independent reviewer.
