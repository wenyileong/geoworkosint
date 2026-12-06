# Threat model

Version 0.1 (Phase 0). Scope: a single investigator workstation (Windows), local-first, with optional later server mode. Each threat lists the features that mitigate it. The table is checked automatically: every threat must name at least one feature, and every named feature must exist in `features.csv`.

The workbench aims to make tampering **detectable**, not impossible. Anyone with administrative control of the workstation can delete or rewrite files. What they cannot do, without detection, is alter the content of recorded events once a checkpoint has been anchored externally, or forge another user's signature without that user's private key.

## Assets

- Original evidence objects and their derivatives.
- The audit ledger (events, checkpoints, anchors).
- Users' private signing keys.
- Personal data contained in evidence.
- The integrity of the software itself (its dependencies and build).

## Threats

| ID | Category | Threat | Mitigating features | Residual risk |
|---|---|---|---|---|
| TM-01 | Tampering | A stored evidence object is modified after acquisition | VAULT-01;VAULT-03;VAULT-04;LEDGER-10 | Detection only; the original content cannot be recovered if no copy exists |
| TM-02 | Tampering | A ledger event is edited, reordered or removed in the middle of the log | LEDGER-01;LEDGER-02;LEDGER-08;LEDGER-10 | None beyond key compromise |
| TM-03 | Tampering | The most recent events are truncated from the end of the log | LEDGER-04;LEDGER-05;LEDGER-10 | Events after the last anchored checkpoint cannot be proved complete; the verifier must say so |
| TM-04 | Tampering | The whole log is rewritten from scratch with fresh signatures | LEDGER-03;LEDGER-05;LEDGER-09 | Undetectable for periods without an external anchor if the attacker holds the signing keys |
| TM-05 | Spoofing | Someone records events under another user's identity | LEDGER-03;LEDGER-09 | Depends on protection of private keys |
| TM-06 | Repudiation | A user denies having performed a recorded action | LEDGER-03;LEDGER-09 | Key sharing between users defeats attribution; policy must forbid it |
| TM-07 | Information disclosure | Evidence containing personal data is read by an unauthorised person | VAULT-07;DP-01 | Phase 1 relies on operating-system access control only |
| TM-08 | Elevation of privilege | A hostile file exploits a metadata parser | EXTRACT-01 | Isolation reduces but does not eliminate parser risk |
| TM-09 | Tampering | A compromised or changed dependency alters results | GOV-02;GOV-06 | Hash-pinned lockfiles and SBOM arrive in later phases |
| TM-10 | Repudiation | Material is deleted to avoid disclosure | VAULT-06;EXPORT-05 | A determined administrator can still delete files; the tombstone gap is visible to the verifier |
| TM-11 | Tampering | The time-stamping authority is unavailable or later untrusted | LEDGER-05;LEDGER-06 | Dual anchoring planned (LEDGER-05B) |
| TM-12 | Information disclosure | Investigators are exposed to graphic material without warning | SAFE-01 | Planned for Phase 5 |
| TM-13 | Tampering | Undefined or malformed records enter the ledger | GOV-05;LEDGER-07 | None beyond schema gaps |
| TM-14 | Tampering | Material is altered or lost while a case is moved between folders or devices | CUSTODY-02;CUSTODY-04;CUSTODY-05 | A bundle intercepted and replaced wholesale is detected only against an external witness or anchor |
| TM-15 | Repudiation | Two copies of a case are both extended, so neither record is complete | CUSTODY-01;CUSTODY-03;CUSTODY-06 | A determined user can strip protections; the fork is then detectable by comparison, not prevented |
| TM-16 | Information disclosure | An extractor or parsing service sends evidence to a remote server | EXTRACT-01;EXTRACT-05 | Proxy blackholing deters well-behaved tools only; a firewall rule is planned for hardening |
| TM-17 | Tampering | Embedded or platform metadata is forged and taken as fact | EXTRACT-03;EXTRACT-04 | Flags inform the reviewer; they cannot prove authenticity |
| TM-18 | Elevation of privilege | Another website or another machine drives the local interface | UI-01 | A malicious program already running as the same user can read the session token from the page |
| TM-19 | Tampering | An analytical method states less uncertainty than it has, so results are overtrusted | SIM-02;MOD-01 | Calibration holds for the simulated error models only; real errors may differ |
| TM-20 | Elevation of privilege | A crafted map file makes GDAL read other files or the network (for example a VRT) | GEODATA-01;EXTRACT-01 | Drivers are fixed by extension and run isolated; a GDAL vulnerability in an allowed driver remains a parser risk |
| TM-21 | Tampering | A wrong, outdated or swapped map silently shapes a result | GEODATA-01;GEODATA-02;INFER-05;INFER-06 | Layers are hashed and ledgered and priors leak; a plausible but wrong map is caught only by review |
| TM-22 | Information disclosure | Fetching reference data reaches a host the investigator did not intend, or leaks what is being investigated through the query | GEODATA-04 | Off by default and limited to listed hosts, every request ledgered; the query itself is visible to the listed host |
| TM-23 | Tampering | Vendored browser code (MapLibre, PMTiles) is altered in the repository or a download | GEODATA-05 | Files are checked against a hash manifest by the tests; the manifest itself is protected only by review of commits |
| TM-24 | Information disclosure | A basemap style or archive makes the browser contact a tile server, revealing the area under study | GEODATA-05;UI-01 | Styles point only at this computer and the Content Security Policy refuses other connections; a browser extension could still leak |
| TM-25 | Tampering | A measurement file is edited by hand before it is recorded | MEDIA-03 | Observations are recomputed from the picks; the picks themselves can still be chosen badly or dishonestly, which only review catches |
| TM-26 | Denial of service | Distressing material is shown without warning and harms the investigator | SAFE-01;MEDIA-06;MEDIA-07 | Blurring hides detail but not every cue; revealing in a case is logged, revealing in the read-only interface is not |
| TM-27 | Tampering | A recording's clock is assumed right when the file's timestamps were edited or the sound stream was shifted against the pictures | MEDIA-04;MEDIA-05 | Times are read on the file's own clock and every clock is linked by a stated synchronisation; a shift common to all streams of a file is not detectable from that file alone |
| TM-28 | Repudiation | A synchronisation is entered by hand without trace of how it was found | MEDIA-05 | Cross-correlated offsets are recomputed from the case's own copies when recorded; manual offsets are recorded with their stated method and uncertainty, which only review can check |
| TM-29 | Tampering | Orbital elements are stale, for the wrong object or altered, giving a confident wrong place | ORBIT-01;MOD-07 | Elements are validated (format, checksums) and their along-track error is stated and integrated; staleness is the investigator's to judge from the epoch, which the method card says to record |
| TM-30 | Repudiation | A finding is made final by its author alone, or an approval is written under a reviewer's name | REVIEW-01;LEDGER-03 | The verifier checks the rule from the ledger; a reviewer who approves without real scrutiny is caught only by reading the challenges |
| TM-31 | Tampering | A claim's wording drifts from what the analysis supports (for example "almost certain" for a 60 per cent result) | REASON-01;REASON-02 | Bands with a computed basis are enforced; a claim stated as judgement is labelled so in the report but is not checked |
| TM-32 | Tampering | An export bundle is altered, or an object is swapped, before the recipient checks it | EXPORT-01 | A bundle replaced wholesale with a re-signed ledger is detected only against an anchor or a separately held checkpoint |
| TM-33 | Repudiation | Material unhelpful to a conclusion is left out of what is disclosed | EXPORT-05;REASON-01 | The schedule lists every object, withdrawn claim and adverse review the ledger records; material never brought into the case is beyond its reach |
| TM-34 | Elevation of privilege | The packaged program, started as `GeoWorkOSINT.exe -I SCRIPT.py`, is used to run an arbitrary script | PKG-01;SAFE-01 | Only the two worker scripts inside the program's own folder are run; any other path is refused. Anyone who can change files in the program folder can still change the program itself |
| TM-35 | Spoofing | Another program on the computer talks to the local interface, or a page in the native window reaches the server without the token | UI-01;UI-09 | The window shows the same page as the browser, with the same token, host check and content security policy; that policy also blocks pywebview's script bridge, which the interface does not use |
