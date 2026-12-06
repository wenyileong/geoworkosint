# Method card: Metadata extraction and acquisition

## Purpose

Reads the metadata embedded in evidence objects (and the metadata platforms publish about them) with established tools, records exactly what each tool said, and turns it into source-attributed claims with a reliability class and review flags. It does not establish that any metadata is true: embedded metadata can be edited, and platform metadata is a third party's claim.

## Method version

1.0.0 (Phase 2, version 0.4.0). Normaliser versions follow the application version.

## Model

1. **Working copy.** Each extractor runs as a separate process on a copy of the object in a fresh temporary folder, with a minimal environment (HTTP proxies pointed at a closed local port), a time limit and, on POSIX, CPU, memory and file-size limits. The copy is hashed before and after; a tool that changes its input is treated as failed. Python libraries (pikepdf, c2pa-python) run in a separate `python -I` process for the same reason. Tika is reached only over the loopback interface.
2. **Raw output.** The tool's output is stored byte for byte as a derivative of the object, with an extraction-run record (tool name, version, SHA-256 of the program, arguments, outcome, isolation) in the same ledger event. Where a package manager has put a launcher on the PATH (a Chocolatey or Scoop shim), the launcher is followed to the program behind it, that program is run and hashed, and the launcher's hash is recorded beside it; a launcher that cannot be followed is recorded as unresolved.
3. **Assertions.** A normaliser maps raw tags to a fixed vocabulary of canonical keys. Each assertion keeps the raw tag and raw value, a value type, a time-zone status, a reliability class (`embedded_device`, `embedded_software`, `platform_supplied`, `provenance_signed`, `container_structural`) and flags. Numbers are exact decimal strings; floating-point values are never used.
4. **Consistency checks.** Assertions about the same object from different tools are compared: coordinates within 0.0001 degrees and durations within 0.1 s count as rounding; local and absolute times are compared allowing for time-zone differences; GPS time is compared with camera time (2-minute tolerance); capture after platform upload, implausible dates, software processing and invalid content credentials are flagged.
5. **Acquisition.** Web pages are captured as WARC (the full HTTP exchange). Platform media are downloaded with yt-dlp or gallery-dl; the ingest event records the tool, version, program hash and full command line, and the platform's metadata file is stored and normalised as `platform_supplied` claims.

## Assumptions

- The installed tools behave as their documentation states. Tool upgrades are controlled changes (golden tests and a configuration event).
- System:* tags from ExifTool describe the working copy, not the evidence, and are ignored.
- QuickTime creation times are UTC by specification but are often written in local time; both readings are kept open.

## Inputs

An evidence object in the vault and an adapter (ExifTool, MediaInfo, ffprobe, pikepdf, c2pa, Tika); or a URL for acquisition.

## Outputs

Raw extractor output, an extraction-run record, an assertion set, and a consistency report, each a vault object linked by ledger events.

## Uncertainty treatment

Assertions carry no numerical uncertainty at this stage. Reliability classes and flags describe how far a claim can be relied upon; an assertion becomes an observation with an explicit uncertainty and tamper probability only when an investigator promotes it (Phase 4).

## Known failure modes

- Proxy blackholing deters well-behaved tools but is not a firewall.
- Tools differ in precision (ExifTool rounds some ISO 6709 coordinates), which the tolerances absorb; genuinely small manipulations below the tolerances would not be flagged.
- Absence of metadata is normal for material downloaded from social platforms and is not itself suspicious.
- C2PA validation state reflects the signer's certificate chain as the library sees it; a "Valid" manifest from an untrusted signer proves only that the signer made the claim.

## Validation evidence

T-EXTRACT-001 to T-EXTRACT-005 and T-ACQ-001: synthetic JPEG, MP4 and PDF files with known metadata written by ExifTool, FFmpeg and pikepdf; a C2PA manifest signed with a throwaway certificate, before and after tampering; hostile and empty files; a stand-in extractor that modifies its input or hangs; a local web server for WARC capture and yt-dlp and gallery-dl downloads; and the real Tika server in continuous integration.

## Change history

- 2026-12-05: Created with Phase 2 (version 0.4.0).
- 2026-12-05: Launchers followed to the real program (version 0.4.1).
