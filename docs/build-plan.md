# OSINT Geolocation Workbench: Detailed Build Plan

**Working title:** Geolocation Workbench (module of `research-suite-core`)
**Version:** 0.2 (revised after the integration review following Phase 8; software at 0.10.1)
**Date:** 5 December 2026; revised 6 December 2026
**Scope:** Evidence-grade geolocation and chronolocation workflows (metadata extraction, bearings and resection, sun and shadow, terrain, acoustic multilateration, Doppler / FDOA) with a compliant, verifiable audit trail.
**Out of scope for this version:** any real case or real dataset. All development and validation in this plan use synthetic data with known ground truth.

---

## Contents

1. Purpose and design principles
2. Compliance baseline and requirements traceability
3. Licence policy (reconciling the clean-room rule with dependencies)
4. System architecture
5. Layer specifications
   - 5.1 Evidence vault
   - 5.2 Audit ledger
   - 5.3 Acquisition and metadata extraction (new layer)
   - 5.4 Media workbench
   - 5.5 Analysis modules
   - 5.6 Inference engine
   - 5.7 Reasoning, review and reporting
   - 5.8 Platform services
   - 5.9 Reference geodata (added December 2026)
6. Core data model and schemas
7. Repository structure
8. Testing and validation strategy
9. Phased build plan with work packages and exit criteria
10. Governance for AI-assisted ("vibe-coded") development
11. Risk register
12. Open decisions
13. Reference list
14. Plan revision after Phase 8 (December 2026)

---

## 1. Purpose and design principles

The workbench exists to answer one question defensibly: *where and when was this material created, and how confident can we be?* Every design choice serves the ability of a third party (a reviewer, opposing expert or court) to inspect, reproduce and challenge the answer.

| # | Principle | Practical consequence |
|---|---|---|
| P1 | Evidence before analysis | Nothing is analysed until it has been ingested, hashed and logged. Originals are never modified. |
| P2 | Separate observation, inference and conclusion | Distinct object types; the links between them are first-class and reviewable. |
| P3 | Uncertainty everywhere | No measurement without an uncertainty; no result as a single point. |
| P4 | Metadata is a claim, not a fact | Embedded metadata is recorded as an *assertion by a source* with a reliability class, never as ground truth. |
| P5 | Reproducible by a third party | Any result can be re-run from the ledger with identical output. |
| P6 | Tamper-evident, not "tamper-proof" | Cryptographic chaining, signatures and external anchoring make alteration detectable. Never claim more. |
| P7 | Local-first | Fully functional offline on one Windows machine; server mode is optional and later. |
| P8 | Human in the loop | Automation proposes; a named person accepts, and acceptance is itself a logged event. |
| P9 | Disclosure-ready | Dead ends, rejected hypotheses and unused material are retained and exportable. |
| P10 | Safe by default for hostile files | Every parser runs isolated, offline and resource-limited. |

---

## 2. Compliance baseline and requirements traceability

### 2.1 Frameworks to map

Verify each against its current text before relying on it in production. The matrix below records what each framework *drives in the software*, not a legal summary.

| ID | Framework | Status note (as researched, Dec 2026) | Drives |
|---|---|---|---|
| F1 | Berkeley Protocol on Digital Open Source Investigations (OHCHR and UC Berkeley Human Rights Center) | Released December 2020; UN edition 2022 (HR/PUB/20/2) | Lifecycle stages (identification, collection, preservation, verification, analysis); investigator safety |
| F2 | ISO/IEC 27037:2012 (identification, collection, acquisition and preservation of digital evidence) | Edition 1; ISO records it as reviewed and confirmed in 2018 | Acquisition and preservation, chain of custody |
| F3 | ISO/IEC 27041 and 27042 (assurance of investigative methods; analysis and interpretation) | To be checked | Method validation records; documented interpretation |
| F4 | Forensic Science Regulator Code of Practice, England and Wales (statutory under the Forensic Science Regulator Act 2021) | Version 1 in force 2 October 2023 (now withdrawn); version 2 published June 2025. Confirm version 2's in-force date | Validation, competence, review, quality records |
| F5 | Disclosure regimes (eg CPIA 1996 in criminal cases; CPR PD 57AD in civil cases, England and Wales) | To be checked | Record, retain and reveal: retain unused material and dead ends |
| F6 | Evidence Act 1950 (Malaysia), ss 90A to 90C (documents produced by computers) | Introduced by the Evidence (Amendment) Act 1993; amended 2012 | Exports that support a s 90A certificate (computer in ordinary use, good working order) and s 90B weight arguments |
| F7 | International tribunal e-court formats (eg ICC e-Court Protocol) | To be checked | Export metadata profiles |
| F8 | UK GDPR / EU GDPR / Personal Data Protection Act 2010 (Malaysia) | To be checked | Lawful basis record, DPIA, retention, redaction, access control |
| F9 | RFC 3161 (Time-Stamp Protocol) | IETF standard | Trusted timestamps on ledger checkpoints |
| F10 | RFC 9943 (SCITT architecture: Supply Chain Integrity, Transparency and Trust) | Proposed Standard, June 2026 | Design model for the ledger: signed statements, transparency log, receipts |
| F11 | C2PA (Content Credentials) specification | Check current version | Reading and validating provenance manifests on ingested media |

### 2.2 Requirements traceability matrix (RTM)

The RTM is itself a deliverable and a piece of compliance evidence. Format (one row per requirement):

| Req ID | Source (framework and clause) | Requirement (paraphrased) | Feature ID | Test ID | Status |
|---|---|---|---|---|---|
| R-001 | F2 preservation | Originals must not be altered after acquisition | VAULT-01 | T-VAULT-003 | Planned |
| R-002 | F5 | Rejected hypotheses must be retained and disclosable | LEDGER-07 | T-LEDGER-012 | Planned |
| R-003 | F6 | Export must document the computer system's ordinary use and working order | EXPORT-04 | T-EXPORT-002 | Planned |
| ... | ... | ... | ... | ... | ... |

Rules:
- Every requirement maps to at least one feature and at least one automated or documented test.
- Every feature maps back to at least one requirement (prevents unjustified scope).
- The RTM lives in the repository as a machine-readable file (`compliance/rtm.csv`) and is rendered into the validation report.

---

## 3. Licence policy

### 3.1 Reconciling the clean-room rule

The suite rule is that open-source code is used only as inspiration and the suite's own code is written from scratch. This plan keeps that rule for **first-party code** and adds a separate, explicit policy for **third-party components**, because two kinds of code must not be written from scratch:

1. **Numerical and geodetic primitives** (geodesics, solar and orbital positions), where AI-written reimplementations are a major source of silent error.
2. **File-format parsers** (EXIF, QuickTime, Matroska, PDF, Office), where decades of edge cases live in mature tools.

### 3.2 Three tiers

| Tier | Rule | Typical licences | Examples |
|---|---|---|---|
| **A: Import** | May be imported as a library dependency | MIT, BSD, Apache-2.0, MPL-2.0, Unlicense | GeographicLib, pyproj, Skyfield, NumPy, SciPy, warcio, pikepdf, c2pa-python, pymediainfo, yt-dlp (source distribution) |
| **B: Invoke only** | Run as a separate executable via a subprocess boundary; never import or link | GPL, LGPL, Artistic/GPL dual | ExifTool, FFmpeg/ffprobe, gallery-dl, hachoir, Sherloq |
| **C: Avoid** | Not used unless the licence consequences are accepted | AGPL, non-commercial-only | PyMuPDF (AGPL), any CC BY-NC data or code |

Notes for your own legal assessment (not settled conclusions):
- Whether a subprocess boundary avoids GPL obligations depends on how closely the programs communicate; a clean command-line interface exchanging files or JSON is the conventional "separate program" pattern.
- Bundling GPL executables in an installer still carries obligations (source availability, licence notices). Option: do not bundle; detect user-installed copies and record their hashes.
- Keep a `compliance/licence_register.csv`: component, version, licence, tier, how used, bundled (Y/N), notices required.

---

## 4. System architecture

```
┌───────────────────────────────────────────────────────────────────┐
│ 7. Reasoning, Review & Reporting                                  │
│    claims map · four-eyes review · reports · export bundles       │
├───────────────────────────────────────────────────────────────────┤
│ 6. Inference Engine                                               │
│    Bayesian constraint fusion · credible regions · diagnostics    │
├───────────────────────────────────────────────────────────────────┤
│ 5. Analysis Modules                                               │
│    metadata-as-constraint · geometry · solar · terrain ·          │
│    acoustic · Doppler/orbital · transport tracks                  │
├───────────────────────────────────────────────────────────────────┤
│ 4. Media Workbench                                                │
│    frames · measurement with uncertainty · multi-video sync       │
├───────────────────────────────────────────────────────────────────┤
│ 3. Acquisition & Metadata Extraction                              │
│    capture (web, platform, file) · sandboxed extractors ·         │
│    raw outputs · normalised assertions · conflict detection       │
├───────────────────────────────────────────────────────────────────┤
│ 2. Audit Ledger                                                   │
│    hash-chained signed events · Merkle checkpoints ·              │
│    RFC 3161 / OpenTimestamps anchors · standalone verifier        │
├───────────────────────────────────────────────────────────────────┤
│ 1. Evidence Vault                                                 │
│    content-addressed write-once store · derivatives               │
└───────────────────────────────────────────────────────────────────┘
  8. Platform: identity · roles · encryption · data protection · settings
```

**Process model.** The core application (Python) orchestrates. Every extractor and heavy parser runs in a separate, isolated worker process. The ledger writer is a single serialised component: only it may append events.

---

## 5. Layer specifications

### 5.1 Evidence vault

**Function.** Store every original and derivative exactly once, under its content hash, in write-once form.

| ID | Requirement |
|---|---|
| VAULT-01 | Objects are stored at `vault/objects/sha256/ab/cd/<full-hash>`. The path is the identity. |
| VAULT-02 | Compute SHA-256 at ingestion; optionally a second digest (SHA3-256) for algorithm agility. |
| VAULT-03 | Objects are made read-only at file-system level after write (Windows: read-only attribute plus restrictive ACLs; server: object-lock-capable storage). |
| VAULT-04 | Re-verify hashes on every read used for analysis; mismatches raise a ledger incident event and block analysis. |
| VAULT-05 | Derivatives record `parent_hash`, the exact transformation (tool, version, arguments) and the producing ledger event. |
| VAULT-06 | Deletion is only possible through a justified, authorised, logged "tombstone" event; the hash remains in the ledger permanently. |
| VAULT-07 | Per-case encryption at rest (case key wrapped by user keys). |

**Exit test.** Altering any byte of a stored object is detected on next read and by the standalone verifier.

### 5.2 Audit ledger

**Function.** An append-only, hash-chained, signed record of everything that happens in a case, designed so that a third party can verify it without trusting the application.

**Design model.** Follow the SCITT pattern (RFC 9943): each event is a *signed statement*; the ledger is a *transparency log* that issues *receipts* proving inclusion. The workbench need not implement the full SCITT protocol in version 1, but should use compatible concepts so a SCITT transparency service can be adopted later in server mode.

| ID | Requirement |
|---|---|
| LEDGER-01 | Events are serialised canonically before hashing (JSON Canonicalization Scheme, RFC 8785), so identical content always produces identical hashes. |
| LEDGER-02 | Each event includes `prev_hash`; the event hash covers all fields except the signature. |
| LEDGER-03 | Each event is signed by the acting user's Ed25519 key; system-generated events are signed by a per-installation key. |
| LEDGER-04 | Every N events or T minutes, compute a Merkle tree root over new events ("checkpoint"). |
| LEDGER-05 | Checkpoints are anchored externally by (a) an RFC 3161 timestamp from a chosen Time-Stamping Authority and, optionally, (b) OpenTimestamps. Both may be used together for complementary assurance. |
| LEDGER-06 | Anchoring failures (offline, TSA unavailable) are logged and retried; the gap is visible in the verifier report. |
| LEDGER-07 | Event types include: ingest, extract, view, measure, constraint-create, model-run, accept, reject, review, redact, export, tombstone, config-change, key-rotation, incident. Viewing is logged for sensitive material. |
| LEDGER-08 | The ledger is stored in SQLite with append-only enforcement (triggers rejecting UPDATE and DELETE) and mirrored to an append-only JSON Lines file for independent reading. |
| LEDGER-09 | Key management: key creation, rotation and revocation are ledger events; public keys are embedded in exports. |
| LEDGER-10 | A **standalone verifier** (separate package, minimal dependencies) checks the chain, signatures, Merkle checkpoints, anchors and vault hashes, and outputs a human-readable verification report. |

**Anchoring caveats to document in the method card.**
- An RFC 3161 token depends on the TSA's key, certificate chain and continued operation; validation material must be preserved with the case.
- OpenTimestamps anchors to the Bitcoin blockchain and avoids reliance on a single authority, but confirmation is delayed and depends on block-header data. Note that the related IETF anchoring profile is an Internet-Draft (work in progress), not a standard.

### 5.3 Acquisition and metadata extraction (new layer)

This layer turns "something found online or received" into vault objects plus a structured, source-attributed record of every metadata claim about them.

#### 5.3.1 Acquisition paths

| Path | Tooling | Tier | What is captured |
|---|---|---|---|
| Web page capture | warcio (WARC 1.0/1.1 read and write; HTTP capture; automatic block and payload digests) | A | WARC file of request and response, plus screenshot and rendered PDF (via a headless browser) |
| Platform media (video sites) | yt-dlp | A (source) | Media file plus the platform's `info.json` (title, uploader, upload date, description, IDs), comments optionally |
| Platform images and galleries | gallery-dl | B | Image files plus metadata JSON |
| Local file import | Built-in | n/a | File, original file name, file-system timestamps recorded as *acquisition artefacts* (not capture evidence) |
| Received material (email, messaging exports) | Built-in parsers or Tika | A/B | Container plus extracted items, with parent-child links |

Acquisition rules:
- Each acquisition is one ledger event recording the operator, method, tool version and binary hash, the full command line or parameters, network context (time, user-agent) and the outputs' hashes.
- Logged-in capture (cookies or sessions) is flagged in the event, because it affects reproducibility and raises terms-of-service and lawful-basis questions.
- Platform-supplied metadata (eg an upload date) is stored as a claim by the platform, distinct from metadata embedded in the file.

#### 5.3.2 Extractor suite

All extractors run on a **working copy** inside an isolated worker (no network, CPU, memory and time limits, temporary directory destroyed afterwards). The original's hash is verified before and after each run.

| Extractor | Role | Licence | Tier | Invocation (indicative) |
|---|---|---|---|---|
| **ExifTool** (Phil Harvey) | Primary metadata reader for images, video, audio, documents; embedded timed metadata (eg GPS tracks in video) | Dual: GPL-1+ or Artistic | B | `exiftool -j -G1 -a -u -n -ee <file>` plus a second pass without `-n` for human-readable values |
| **MediaInfo** | Independent container and codec metadata for audio/video (cross-check) | BSD-2-Clause | A (via pymediainfo) or B (CLI) | `mediainfo --Output=JSON --Full <file>` |
| **ffprobe** (FFmpeg) | Stream-level detail, frame timing, durations (cross-check) | LGPL-2.1+, GPL if built with GPL parts | B | `ffprobe -v error -print_format json -show_format -show_streams -show_chapters <file>` |
| **Apache Tika** | Documents and containers (Office, PDF, email, archives); recursive extraction of embedded files | Apache-2.0 (Java runtime required) | A (as a local server) | Tika server `/rmeta` (recursive metadata), process-isolated |
| **pikepdf** | PDF XMP and DocumentInfo metadata in detail | MPL-2.0 | A | Open read-only. **Never save**: pikepdf rewrites XMP metadata on save by default |
| **c2pa-python** | Read and validate C2PA Content Credentials manifests | MIT / Apache-2.0 | A | Read and validate only; record validation state and signer chain |
| **hachoir** | Secondary parser for unusual formats | GPL-2+ | B (optional) | CLI only, in an isolated worker |
| **Sherloq** | Exploratory image-forensic views (error level, noise, etc.) | GPL-3.0 | B (optional, external) | Launched as an external tool; outputs imported as *investigator observations*, never as automated findings |
| **Built-in** | Hashes, file-signature ("magic") detection, file size, entropy | n/a | First-party | Always run |

Do not use exiv2 (GPL-2+ unless a commercial licence is bought) as a linked library; ExifTool already covers its ground as a separate program.

#### 5.3.3 Outputs: raw, then normalised

1. **Raw output** of each extractor is saved byte-for-byte as a derivative object (hashed, linked to the source and the extraction event). Raw output is never edited.
2. A **normaliser** (first-party code) maps raw fields to canonical *metadata assertions*.

Metadata assertion structure:

```json
{
  "assertion_id": "ma_01J...",
  "evidence_sha256": "…",
  "canonical_key": "capture.datetime",
  "value": "2026-03-14T09:21:07",
  "value_type": "local_datetime_without_offset",
  "timezone_status": "unknown",
  "source": {
    "extractor": "exiftool",
    "extractor_version": "13.55",
    "raw_tag": "ExifIFD:DateTimeOriginal",
    "raw_value": "2026:03:14 09:21:07",
    "raw_output_sha256": "…"
  },
  "reliability_class": "embedded_device",
  "notes": []
}
```

#### 5.3.4 Reliability classes

| Class | Meaning | Default treatment |
|---|---|---|
| `embedded_device` | Written by the capture device (eg EXIF DateTimeOriginal, GPS IFD) | Plausible but trivially editable; eligible to become a constraint only by investigator promotion with an explicit tamper prior |
| `embedded_software` | Written by editing or export software (eg Software tag, XMP history) | Evidence of processing history; not capture evidence |
| `platform_supplied` | From a platform API or page (eg upload date) | Claim by a third party; often reliable for "no later than" bounds |
| `provenance_signed` | From a validated C2PA manifest | Strong evidence of the *signer's assertion*; validity depends on trust in the signer's certificate |
| `container_structural` | From container structure (codec, durations, stream order) | Useful for consistency checks and device fingerprinting hypotheses |
| `acquisition_artefact` | File-system times, download names | Describes our acquisition, not the original capture |

#### 5.3.5 Consistency and anomaly checks (flags, not findings)

The normaliser raises **flags** for human review; it never draws conclusions.

- Cross-extractor disagreement (eg durations or creation times differ between ExifTool, MediaInfo and ffprobe).
- Time-zone ambiguity: EXIF date-times without offset fields; QuickTime creation times that the specification defines as UTC but which many devices write in local time (ExifTool has an option to interpret these as UTC; the chosen interpretation must be logged).
- Editing indicators: Software tag present, XMP history entries, C2PA edit actions, thumbnail differing from main image.
- Internal impossibilities: capture time after platform upload time; GPS time inconsistent with capture time; GPS position in the sea for a land scene (later, via terrain).
- Expected absence: most social platforms strip embedded metadata, so absence is logged as "stripped (expected)" rather than treated as suspicious.

#### 5.3.6 From metadata to analysis

A metadata assertion becomes an **observation** only when an investigator promotes it, choosing an uncertainty and a tamper probability. It then feeds the inference engine as a constraint like any other (eg an EXIF GPS fix as a location likelihood mixed with a "metadata is false" component). The promotion is a ledger event.

### 5.4 Media workbench

| ID | Feature |
|---|---|
| MEDIA-01 | Frame-accurate navigation using ffprobe timing data; keyframe extraction as derivatives. |
| MEDIA-02 | Measurement tools that emit observations with uncertainty: pixel coordinates, angles, lengths (object and shadow), vanishing points, horizon line. |
| MEDIA-03 | Lens model: focal length and sensor size from metadata (if trusted) or estimated; distortion parameters recorded. |
| MEDIA-04 | Audio view: waveform and spectrogram; event marking (onset times) with timing uncertainty. |
| MEDIA-05 | Multi-video synchronisation: manual alignment plus assisted audio cross-correlation; each offset recorded as an observation with uncertainty. |
| MEDIA-06 | Graphic-content safeguards: blur by default, reveal on demand, viewing logged. |

### 5.5 Analysis modules

Every module ships with a **method card**: physical model, assumptions, inputs, outputs, failure modes, validation results (from the simulator), version history.

| Module | Inputs (observations) | Constraint produced | Key dependencies (Tier A) |
|---|---|---|---|
| **M0 Metadata** | Promoted GPS, time and orientation assertions | Mixture likelihood: genuine component plus tamper component | pyproj |
| **M1 Geometry** | Bearings to known landmarks, camera pose, focal length | Resection and intersection likelihood with confidence region | GeographicLib, pyproj |
| **M2 Solar / chronolocation** | Shadow azimuth and length, object height, date window | Joint location and time likelihood | Skyfield |
| **M3 Terrain** | Digital elevation model, skyline profile from image | Viewshed and horizon-match likelihood | rasterio / GDAL |
| **M4 Acoustic** | Synchronised event times, camera positions, air temperature | Time-difference-of-arrival (TDOA) hyperbolae; flash-to-bang range | NumPy, SciPy |
| **M5 Doppler / orbital** | Frequency time series, orbital elements, oscillator model | Doppler and frequency-difference (FDOA) likelihoods with joint frequency-offset estimation | Skyfield, SciPy |
| **M6 Transport tracks** | Aircraft or vessel track files | Spatio-temporal corridor constraint | pyproj |

Module interface (all modules implement the same contract):

```python
class ConstraintModule(Protocol):
    name: str
    version: str          # semantic version, recorded in every run
    method_card: str      # path to the method card

    def validate_inputs(self, observations: list[Observation]) -> list[Issue]: ...
    def likelihood(self, grid: GeoTimeGrid, observations: list[Observation],
                   params: ModuleParams) -> LogLikelihoodField: ...
    def simulate(self, truth: GroundTruth, noise: NoiseModel,
                 rng: Generator) -> list[Observation]: ...   # used by the simulator
```

The `simulate` method is mandatory: no module is accepted without the ability to generate synthetic observations for its own validation.

### 5.6 Inference engine

| ID | Feature |
|---|---|
| INFER-01 | Adaptive geodesic grid over the WGS84 ellipsoid (coarse global, refined around high-probability regions); optional time dimension. |
| INFER-02 | Posterior = prior × product of module likelihoods (computed in log space). Priors are explicit, named and logged. |
| INFER-03 | Particle methods for moving targets (later phase). |
| INFER-04 | Outputs: posterior field, 50% and 95% highest-density regions, maximum a posteriori point as a summary only. |
| INFER-05 | Diagnostics: leave-one-out per constraint; sensitivity (uncertainty doubled or halved); conflict detection (constraints with near-zero overlap); robustness to the tamper probability on metadata. |
| INFER-06 | Determinism: seeded random number generation; numerical library versions pinned; posterior hashed and recorded. |

### 5.7 Reasoning, review and reporting

| ID | Feature |
|---|---|
| REASON-01 | Claims map: evidence → assertion/observation → constraint → model run → claim, every node linked to ledger events. |
| REASON-02 | Verbal confidence scale mapped to probability bands, fixed per installation and stated in every report. |
| REVIEW-01 | Four-eyes workflow: a second user must review before a claim is marked final; challenges and responses are ledger events. |
| REPORT-01 | Report generator: narrative, figures, claims map, and a reproducibility appendix (hashes, versions, parameters, method cards, verification instructions). |
| EXPORT-01 | Export bundle: evidence subset, ledger extract with inclusion proofs, public keys, anchors, standalone verifier, report. |
| EXPORT-04 | Malaysian profile: a supporting statement for a s 90A certificate (system description, ordinary use, operating condition records drawn from the ledger's incident and configuration history). |
| EXPORT-05 | Disclosure profile: schedule of all material, including rejected items and abandoned hypotheses. |

### 5.8 Platform services

- Identities and roles: investigator, reviewer, case lead, auditor, read-only.
- Keys: per-user Ed25519 signing keys, protected by the operating system's credential store.
- Encryption: per-case keys; encrypted backups.
- Data protection: lawful-basis record and DPIA template per case; retention timers; redaction produces derivatives (originals retained under access control).
- Settings: every configuration change is a ledger event.
- User interface: desktop application (PySide6) launched from the suite's exe launcher, with an at-a-glance case dashboard and guided workflows matching the lifecycle stages.

*As built (to 0.11.0):* the interface is a local browser interface on the loopback address (UI-01; decision D2 below), launched from the suite's launchers or the Windows program (`GeoWorkOSINT.exe`, PKG-01), optionally in a native window through pywebview and the system web view (UI-09). Since 0.11.0 a case can be opened for work in it with the user's own key, from a key file or the operating system's credential store (PLAT-02): notes, claims, reviews, finalising, export and recording measurements on a picture, each signed by the user and checked against their roles (UI-08, PLAT-01). Recording measurements on video frames, importing files and managing people and keys remain Python calls. Encryption, backup and data-protection tooling are in the Python API (Phase 9). *Since 0.12.0* (UI-10, UI-11, R-066): an opened case is a workspace with sections, and importing files and folders, running and recording analyses, managing people and keys, history, case reports, backup and restore, and data protection are available in the interface under the same role checks; the program's own window has menus, native file dialogs, dropping files and remembered geometry; Windows has a windowed program and a tested per-user installer; and an automated WCAG audit runs in CI. *Since 0.13.0* (UI-12 to UI-15, R-067; `docs/interface/0.13-plan.md`): one running copy per user, transfers of custody and measurements on video frames in the interface (so no recorded operation needs Python), a command palette, and a status bar with notices and the idle clock; idle cases are now closed on time by the server. *Since 0.14.0* (UI-16 to UI-20, R-068; `docs/interface/0.14-plan.md`): keyboard shortcuts, a Settings page with settings kept in the user's settings folder, printable case reports, optional per-user file associations from the installer, and an opt-in update check that never downloads.

### 5.9 Reference geodata

*Added in December 2026, after Phase 3.* Maps, elevation models and gazetteers are not evidence of what happened, but analyses depend on them: a landmark's position, a land mask or a road network changes the answer. They are therefore handled with the same discipline as evidence. A reference layer is a file in the case vault, recorded in the ledger with its source, licence, retrieval date and version, and every use of it in a model run is recorded.

| ID | Feature |
|---|---|
| GEODATA-01 | Offline import of vector layers (GeoJSON, GeoPackage, Shapefile, FlatGeobuf) and rasters (GeoTIFF, including elevation models). The original file is ingested into the vault; an isolated worker reads it with pyogrio or rasterio (both bundle GDAL), reprojects to WGS84 with pyproj and writes a normalised layer (canonical JSON, decimal strings) as a derivative. The source, licence, retrieval date and declared positional accuracy are required, not optional. |
| GEODATA-02 | Grid priors from layers: a mask (inside or outside polygons, with a stated leak probability rather than a hard zero), a distance prior (likelihood falling with distance from lines or points, at a stated scale) and a raster prior (a stated transform of raster values). Every prior is named, parameterised and logged with the layer's hash (INFER-02). |
| GEODATA-03 | Landmarks from layers: point features become position observations with the layer's stated positional accuracy, so M1 can use mapped landmarks without retyping them. |
| GEODATA-04 | Online acquisition of reference data (for example OpenStreetMap extracts through Overpass, public elevation models) through the acquisition layer, so that every download is ledgered with its query, endpoint and retrieval time. Off by default; services whose terms forbid caching or extraction are not supported. |
| GEODATA-05 | Map view with an offline basemap: MapLibre GL JS bundled with the interface, reading a local PMTiles or MBTiles file chosen by the user, with reference layers, constraints and credible regions drawn over it. No tiles are fetched from the internet unless the user configures a source, and that configuration is a ledger event. |

Licences matter more here than elsewhere: OpenStreetMap data is ODbL (share-alike, attribution), many elevation models are public domain or CC BY, and commercial basemaps generally forbid caching. The layer record carries the licence, and exports (Phase 8) must carry attributions and respect share-alike terms.

---

## 6. Core data model and schemas

### 6.1 Entities

```
Case
 ├─ EvidenceItem        (original; sha256; acquisition event)
 │    └─ Derivative     (parent sha256; transformation; event)
 ├─ ExtractionRun       (extractor, version, binary hash, args; raw output sha256)
 │    └─ MetadataAssertion (canonical key; value; source; reliability class; flags)
 ├─ Observation         (value; uncertainty; method; operator; from assertion or measurement)
 ├─ Constraint          (module; module version; observations; params)
 ├─ ModelRun            (constraints; prior; grid spec; seed; posterior sha256)
 ├─ Claim               (statement; confidence band; supporting runs; status)
 ├─ Review              (reviewer; challenge; response; outcome)
 └─ LedgerEvent         (hash-chained; signed; references any of the above)
```

Rule: all entities are immutable once committed. Corrections create a new version with a `supersedes` link.

### 6.2 Ledger event schema (v1)

```json
{
  "schema": "ledger.event/1",
  "seq": 1042,
  "event_id": "01J…",
  "case_id": "case_…",
  "type": "extract.metadata",
  "actor": { "user_id": "u_…", "key_id": "ed25519:…" },
  "time_utc": "2027-01-15T10:42:31.512Z",
  "inputs":  [ { "sha256": "…", "role": "working_copy_of_original" } ],
  "outputs": [ { "sha256": "…", "role": "raw_exiftool_json" } ],
  "tool": {
    "name": "exiftool",
    "version": "13.55",
    "binary_sha256": "…",
    "args": ["-j", "-G1", "-a", "-u", "-n", "-ee"]
  },
  "environment": {
    "app_version": "0.4.0",
    "lockfile_sha256": "…",
    "os": "Windows 11 26H2",
    "worker_isolation": "job_object+no_network"
  },
  "params": {},
  "justification": "Routine extraction on ingest",
  "prev_hash": "…",
  "event_hash": "…",
  "signature": "…"
}
```

### 6.3 Observation schema (excerpt)

```json
{
  "observation_id": "obs_…",
  "kind": "bearing",
  "value": { "azimuth_deg_true": 123.4 },
  "uncertainty": { "type": "normal", "sigma_deg": 1.5 },
  "reference": { "landmark_id": "lm_…", "north_reference": "true" },
  "derived_from": [ "deriv_sha256_…" ],
  "operator": "u_…",
  "event_id": "01J…"
}
```

Mandatory fields for every observation: `uncertainty`, `derived_from`, `operator`, and an explicit reference frame wherever angles or times are involved (true versus magnetic versus grid north; UTC versus local time).

---

## 7. Repository structure

Proposed as a package inside `research-suite-core` (or a sibling repository that the suite launcher discovers).

*As built:* a sibling repository, `geoworkosint` (decision D1). The layout differs from the proposal below: the package is `src/geoworkosint/` with `vault.py`, `ledger.py`, `case.py`, `custody.py`, `inventory.py`, `acquire.py`, `anchor.py`, `keys.py` and `compliance.py` as modules rather than packages; `extract/`, `media/`, `geo/`, `geodata/`, `modules/`, `infer/`, `reason/`, `report/`, `sim/` and `ui/` (a local web interface, not PySide6) as packages; the standalone verifier is a separate package, `src/geoworkosint_verifier/`, which export bundles copy; tests are a flat `tests/` folder of phase and integration files; and there is no `platform/` package yet. Method cards live in `compliance/method_cards/` and are not yet installed with the package (GOV-09).

```
geoworkbench/
├─ compliance/
│   ├─ rtm.csv                     # requirements traceability matrix
│   ├─ licence_register.csv
│   ├─ threat_model.md
│   └─ method_cards/               # one per module and per extractor
├─ src/geoworkbench/
│   ├─ vault/                      # content-addressed store
│   ├─ ledger/                     # events, canonicalisation, signing, checkpoints, anchors
│   ├─ acquire/                    # web (warcio), platform (yt-dlp, gallery-dl), local import
│   ├─ extract/
│   │   ├─ workers/                # sandboxed runners per extractor
│   │   ├─ adapters/               # exiftool, mediainfo, ffprobe, tika, pikepdf, c2pa
│   │   ├─ normalise/              # raw → MetadataAssertion
│   │   └─ checks/                 # consistency and anomaly flags
│   ├─ media/                      # frames, measurement, sync
│   ├─ geo/                        # thin wrappers over GeographicLib / pyproj / Skyfield
│   ├─ modules/                    # M0 to M6, each with simulate()
│   ├─ infer/                      # grid, fusion, diagnostics
│   ├─ reason/                     # claims map, review workflow
│   ├─ report/                     # report and export bundles
│   ├─ platform/                   # identity, keys, encryption, settings
│   └─ ui/                         # PySide6 application
├─ verifier/                       # standalone package, minimal dependencies
├─ sim/                            # synthetic scenario generator and corpora
├─ tests/
│   ├─ unit/  property/  golden/  fuzz/  calibration/  e2e/
└─ docs/
```

---

## 8. Testing and validation strategy

Because no real data is in scope, validation rests on **synthetic ground truth**.

### 8.1 Synthetic corpora

| Corpus | How it is built | Used for |
|---|---|---|
| **Metadata fixtures** | Generate images and short videos programmatically; write known metadata into *copies* with ExifTool; include deliberately inconsistent, stripped, time-zone-ambiguous and edited variants | Extractor adapters, normaliser, consistency checks |
| **Hostile files** | Truncated, malformed and oversized files; zip bombs; deeply nested containers | Sandbox limits, crash isolation |
| **Geometry scenarios** | Hidden true camera position; landmarks from a synthetic map; bearings with controlled noise and gross errors | M1, inference calibration |
| **Solar scenarios** | Hidden location and time; computed shadow azimuth and length plus noise | M2 |
| **Reference layers** | Synthetic vector layers (land and water polygons, roads, mapped landmarks) and rasters in several coordinate systems, plus malformed and hostile files | GEODATA import, priors and landmarks |
| **Terrain scenarios** | Synthetic or public-domain-style elevation tiles; rendered skyline profiles | M3 |
| **Acoustic scenarios** | Hidden source; virtual cameras; sound arrival times with temperature variation and sync errors | M4 |
| **Doppler scenarios** | Synthetic satellite passes; emitter with unknown oscillator offset; noise | M5 |

### 8.2 Test types

| Type | Purpose | Gate |
|---|---|---|
| Unit | Function-level correctness | Every commit |
| Property-based (Hypothesis) | Invariants hold over generated inputs (eg the ledger rejects any modified event; geodesic round trips) | Every commit |
| Golden files | Extractor adapters reproduce stored outputs for fixtures; detects behaviour changes when a tool is upgraded | Every commit and every tool upgrade |
| Fuzzing | Parsers and workers survive hostile input without escaping isolation | Nightly |
| Tamper tests | Any alteration to vault, ledger, checkpoint or export is detected by the verifier | Every commit |
| Calibration | Credible regions contain the truth at their nominal rate (eg 95% regions contain truth in 93% to 97% of 1,000 runs) | Per module release |
| Reproducibility | The same case re-run on a clean machine produces identical posterior hashes | Per release |
| End-to-end | Full synthetic case from acquisition to verified export | Per release |

*Status after Phase 8:* unit, tamper, calibration and end-to-end tests run on every commit on Linux and Windows; property-based tests (Hypothesis) cover the ledger, primitives and geodesy; reproducibility is checked by re-running recorded model runs from the case alone and by verifying an exported bundle on a clean Windows machine in CI. Since Phase 9, fuzz targets for every parser of untrusted input run briefly on every commit and at length each night (GOV-08), and the source and the build lockfile are scanned on every commit.

### 8.3 Tool-upgrade protocol

Upgrading any extractor (eg a new ExifTool version) is a controlled change: run golden tests, record differences, update the method card, log a configuration-change event. Cases record which version produced which output, so old results remain explicable.

---

## 9. Phased build plan

Effort is given as relative size (S, M, L, XL) rather than dates, because AI-assisted throughput varies widely. Each phase ends with an exit gate that must pass before the next phase starts.

### Phase 0: Specification and governance (size M)

| WP | Work package | Deliverable |
|---|---|---|
| 0.1 | Compliance mapping | `rtm.csv` first version covering F1 to F11 |
| 0.2 | Threat model | `threat_model.md` (tampering, hostile files, key theft, insider misuse, supply chain) |
| 0.3 | Data model and schemas | JSON Schemas for event, observation, assertion, constraint, run, claim |
| 0.4 | Licence register | `licence_register.csv` with tier decisions |
| 0.5 | Method-card template | Template plus one worked example |
| 0.6 | AI-development rules | Section 10 adopted as `CONTRIBUTING.md` |

**Exit gate:** schemas validate sample objects; every RTM row has a planned feature and test.

### Phase 1: Vault, ledger and verifier (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 1.1 | Content-addressed vault with read-only enforcement | `vault` package |
| 1.2 | Canonicalisation (RFC 8785), hashing, chaining | `ledger.core` |
| 1.3 | Ed25519 signing, key lifecycle events | `ledger.keys` |
| 1.4 | Merkle checkpoints and inclusion proofs | `ledger.merkle` |
| 1.5 | RFC 3161 client; optional OpenTimestamps | `ledger.anchor` |
| 1.6 | Append-only SQLite plus JSON Lines mirror | `ledger.store` |
| 1.7 | Standalone verifier with human-readable report | `verifier` package |

**Exit gate:** tamper test suite passes (byte change, event deletion, reordering, signature substitution, checkpoint forgery all detected); the verifier runs on a clean machine without the main application.

### Phase 2: Acquisition and metadata extraction (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 2.1 | Sandboxed worker framework (Windows job objects; no network; resource limits; before-and-after hash check) | `extract.workers` |
| 2.2 | Adapters: ExifTool, MediaInfo, ffprobe | Raw outputs as derivatives |
| 2.3 | Adapters: Tika server (`/rmeta`), pikepdf (read-only), c2pa-python | Document and provenance support |
| 2.4 | Acquisition: local import; warcio web capture; yt-dlp and gallery-dl wrappers | `acquire` package |
| 2.5 | Normaliser and canonical key dictionary | `MetadataAssertion` records |
| 2.6 | Consistency and anomaly checks | Flags with explanations |
| 2.7 | Metadata fixtures corpus and golden tests | `sim/metadata_fixtures` |

**Exit gate:** all fixtures produce expected assertions and flags; hostile-file corpus causes no escapes or hangs; every extraction appears in the ledger with tool version and binary hash.

### Phase 3: Simulator and geometry core (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 3.1 | `geo` wrappers over GeographicLib and pyproj with explicit reference frames | `geo` package |
| 3.2 | Scenario generator framework | `sim` core |
| 3.3 | M1 Geometry module (bearings, resection) with `simulate()` | M1 plus method card |
| 3.4 | Map view (MapLibre or Qt map) showing constraints | UI component |

**Exit gate:** M1 recovers synthetic truth within stated uncertainty; property tests on geodesy pass.

### Phase 4: Inference engine (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 4.1 | Adaptive grid and log-space fusion | `infer.grid`, `infer.fusion` |
| 4.2 | Credible regions and summaries | `infer.regions` |
| 4.3 | Diagnostics: leave-one-out, sensitivity, conflict detection | `infer.diagnostics` |
| 4.4 | M0 Metadata module (tamper-mixture likelihood) | M0 plus method card |
| 4.5 | Calibration harness | `tests/calibration` |
| 4.6 | Reference geodata import (offline vector and raster layers) | `geodata.layers` (GEODATA-01) |
| 4.7 | Priors and landmarks from reference layers | `geodata.priors` (GEODATA-02, GEODATA-03) |

**Exit gate:** calibration within tolerance for M0 plus M1 combined scenarios; deliberate gross errors are flagged by conflict detection; a reference layer used in a model run can be traced from the run to the original file, its licence and its source.

### Phase 5: Media workbench, solar and terrain (size XL)

| WP | Work package | Deliverable |
|---|---|---|
| 5.1 | Frame navigation and keyframe derivatives | `media.frames` |
| 5.2 | Measurement tools emitting observations with uncertainty | `media.measure` |
| 5.3 | M2 Solar module (Skyfield) | M2 plus method card |
| 5.4 | M3 Terrain module (DEM handling, viewshed, skyline match) | M3 plus method card |
| 5.5 | Online acquisition of reference geodata | GEODATA-04 |
| 5.6 | Map view with an offline basemap (MapLibre, PMTiles or MBTiles) | GEODATA-05 |

**Exit gate:** end-to-end synthetic case (image to measurement to M1, M2, M3 fusion to report) passes; calibration within tolerance.

**Phase 5 design notes (added December 2026, before building).**

- *Frames (5.1).* ffprobe lists every frame's presentation time and key-frame flag; ffmpeg extracts a frame (by number or time) to PNG as a derivative, with the tool record and the frame time in the ledger. Stills are handled as one-frame media. Previews are blurred by default (SAFE-01, MEDIA-06); revealing one in a case is a `view` event.
- *Measurement (5.2).* A pinhole lens model (focal length in pixels from focal length and sensor width, or stated) turns pixel positions into angles; pixel uncertainty is propagated to the angle by the derivative of the model. Tools: bearing of a pixel column relative to the optical axis, elevation of a pixel row for a level camera, direction of a segment in a north-up overhead image, and ratio of two lengths. Each measurement is a `measure` event whose output is the observation records it produced, so every observation names the frame it came from.
- *M2 Solar (5.3).* Skyfield computes the Sun's apparent position (JPL DE421 ephemeris, shipped by the `skyfield-data` package so that nothing is downloaded). For many candidate locations at once, the geocentric apparent direction is rotated into each location's horizon frame with Skyfield's own rotation; topocentric parallax (under 9 arcseconds) is ignored, and standard refraction is applied. Observations: shadow azimuth, shadow-to-height ratio and capture time (a window or a normal), with the time integrated out on a grid.
- *M3 Terrain (5.4).* An elevation model imported as a reference layer is resampled by the isolated worker onto a local grid around the analysis region. Horizon profiles are computed by marching along each azimuth with bilinear interpolation, Earth curvature and a stated refraction coefficient (0.13 by default); the skyline observation is a set of elevation angles at azimuths, from true north or relative to the camera axis (heading integrated out, as in M1).
- *Shared camera heading.* M1 and M3 each integrate out an unknown camera heading separately. That treats one heading as two, which loses information rather than adding false certainty; a joint treatment is deferred.
- *Online reference data (5.5).* Fetching is off by default and limited to hosts the user lists. Each request is captured as WARC through the acquisition layer and then imported as a reference layer whose record names the request; Overpass JSON is converted to GeoJSON.
- *Offline basemap (5.6).* MapLibre GL JS (its CSP build, bundled) draws a basemap from a local MBTiles or PMTiles file served by the local server; vector tiles get a neutral style generated from the file's own layer list. No tile source on the internet is supported in Phase 5.
- *Interface and cases.* The interface still never writes to a case: measurements made in it are downloaded as observation files and recorded through the Python interface, which holds the signing key. Writing from the interface waits for key handling in the desktop application.

**Phase 5 as built (version 0.7.0).** All six work packages are delivered and the exit gate is met (see the changelog for findings). Changes from the notes above: the interface gained a read-only Measuring page whose downloaded files are recorded with `media.measure.record_measurement_file`, which recomputes every observation; a short model-run summary (`geoworkosint.report`) stands in for the report until Phase 8; M1 integrates the heading exactly for normal bearings (1.1.0); and a conflict now also requires that neither side holds 5 per cent of its probability inside the other's 99 per cent region.

### Phase 6: Acoustic module (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 6.1 | Audio view and event marking | `media.audio` |
| 6.2 | Multi-video synchronisation (manual plus cross-correlation) | `media.sync` |
| 6.3 | M4 TDOA solver with temperature-dependent sound speed; flash-to-bang ranging | M4 plus method card |

**Exit gate:** synthetic multi-video scenarios recovered within stated uncertainty, including injected sync errors.

**Phase 6 as built (version 0.8.0).** All three work packages are delivered and the exit gate is met. Additions to the plan: a read-only Sound page; synchronisation against a common sound from a known place (its travel-time difference is modelled); at most one gross timing reading, with the probability that each reading is the wrong one; and the likelihood averaged over each cell, without which narrow arrival-time peaks were missed by the coarse first grid.

### Phase 7: Doppler and orbital module (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 7.1 | Orbit propagation from orbital elements (Skyfield) | `modules.orbital` |
| 7.2 | M5 Doppler / FDOA likelihood with joint frequency-offset estimation | M5 plus method card |
| 7.3 | Doppler scenario generator | `sim/doppler` |

**Exit gate:** synthetic passes calibrated; method card documents ephemeris and oscillator limitations.

**Integration review and Phase 7 as built (version 0.9.0).** Before Phase 7 the modules were exercised together: one invented place observed by M0 to M5 at once, fused with a reference-layer prior, recorded, summarised, reproduced from the case alone (`infer.reproduce`) and verified. The review found and fixed: the workbench, calibration and About information knew only M0 and M1; scenario files from the newer generators could not be reopened, and Doppler scenarios were not canonical (floating-point times); M3 constraints did not name their elevation model fully enough to be rebuilt; the case page did not show what each derived object is. Phase 7 delivers the orbit wrapper as `geo.orbit` (beside `geo.sun`, rather than `modules.orbital`), M5 with Doppler and FDOA, and Doppler scenarios; the linear Gaussian marginal shared by M4 and M5 is in `modules._gaussian`.

### Phase 8: Reasoning, review, reporting and export (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 8.1 | Claims map UI | `reason` package |
| 8.2 | Four-eyes review workflow | `reason.review` |
| 8.3 | Report generator with reproducibility appendix | `report` package |
| 8.4 | Export bundles (standard, disclosure, Malaysian s 90A support, tribunal profile) | `report.export` |

**Exit gate:** a complete synthetic case exported and verified on a clean machine by someone other than the builder.

**Phase 8 as built (version 0.10.0).** Claims (`reason.claims`) are immutable records with supersedes chains, stored as derivatives of the runs (and any reference layer) they rest on; the confidence scale (`reason.scale`, REASON-02) is recorded once per case as a configuration change and a band must contain the probability of a computed basis (credible region, or probability inside a reference layer). Review (`reason.review`) keeps the reviewer's challenge in their own signed record and the author's answer in a superseding one; a final version must cite the reviewer-signed approval, and the standalone verifier checks this from the ledger alone. The claims map (`reason.map`, REASON-01) is drawn from derive events, a model run's records shown as one node; the "UI" deliverable of 8.1 is the read-only Case check page (UI-07), as the interface stays read-only. The report (`report.case_report`) is rendered from verified vault reads, so two reports of one ledger state are byte-identical, as Markdown and as a self-contained HTML page without scripts. Bundles (`report.export`) carry the whole signed ledger with inclusion proofs against a checkpoint taken at export, the objects chosen (claims and reviews always), attributions for reference data, and a copy of the verifier, which gained a `--bundle` mode in which withheld objects are allowed. The exit gate is simulated by a CI job that builds a bundle on Linux and verifies it on a Windows machine with only Python and `cryptography`; verification by a person other than the builder remains for the project owner to arrange.

### Phase 9: Hardening and multi-user (size XL)

| WP | Work package | Deliverable |
|---|---|---|
| 9.1 | Server mode (PostgreSQL plus PostGIS; object-lock storage) | Server deployment |
| 9.2 | Optional SCITT-compatible transparency service integration | Receipts on events |
| 9.3 | Roles, per-case encryption, backup and restore | Platform hardening |
| 9.4 | Data-protection tooling (DPIA template, retention, redaction) | `platform.dp` |
| 9.5 | Independent security review | Report and remediation |
| 9.6 | M6 transport-tracks module (added after Phase 8: it was in the module table but in no phase) | `modules.m6_tracks`, simulator, calibration, method card |
| 9.7 | Supply chain: hashed lockfile, CycloneDX bill of materials, signed release statement (section 10, rule 6) | Release tooling |
| 9.8 | Nightly fuzzing of parsers, workers and bundle and archive import (section 8.2) | Fuzzing workflow |
| 9.9 | Write workflows in the interface behind roles; method cards installed with the package | UI-08, GOV-09 |

**Exit gate:** security review findings closed or accepted with justification; M6 calibrated on synthetic tracks; a release built from the lockfile with its bill of materials and signed statement.

**Design constraints carried into Phase 9 from the integration review.** (a) Claims, reviews and reports are never tombstoned (the case refuses it): redaction of personal data in them (9.4) must be done by a superseding version and access control, not removal, so set-aside reasoning stays disclosable. (b) Removing other records is allowed; reports and bundles then say what was removed and when, and runs whose records are gone are reported as not reproducible. (c) After approval any holder of a live key may currently finalise a claim; roles (9.3) should limit this to the author or the case lead, and never the approving reviewer. (d) A claim or model run sent to another case with `custody.transfer_objects` arrives as an ordinary object; to rest a claim on it there, the run must be recorded again in that case (reproduction gives the same posterior hash). (e) `custody.export_bundle` (whole-case hand-off file) and `report.export_bundle` (disclosure-ready bundle for a recipient) share a name; the interface and documentation should keep them apart, and a rename may be considered before 1.0.

**Phase 9 as built (version 0.11.0).** All nine work packages are delivered. Changes from the table above: server mode (9.1) uses PostgreSQL without PostGIS, since no spatial query runs in the database (the ledger is the only server-side record; the vault stays on shared storage), and the driver is the pure-Python `pg8000`; object-lock storage is an optional write-once replica in S3 Object Lock (compliance mode) rather than the vault's primary store, and it has been tested against an emulator only. The transparency service (9.2) is SCITT-like rather than SCITT-conformant: an RFC 9162 Merkle tree with signed tree heads and JSON receipts, not COSE; OpenTimestamps (LEDGER-05B) is added beside it. Roles (9.3) are checked both when recording and by the standalone verifier from the ledger alone, which closes design constraint (c). Redaction (9.4) makes a superseding copy and restricts the original, in line with constraint (a). The security review (9.5) was done internally (`docs/security-review/internal-review-phase9.md`: sixteen findings, nine fixed and seven accepted with reasons); the independent review the exit gate requires is briefed in `docs/security-review/independent-review-brief.md` and remains for the project owner to commission. M6 (9.6) is calibrated on synthetic tracks for aircraft, vessels and vehicles; with visibility alone its regions are conservative rather than calibrated, as its method card states. The release tooling (9.7) uses a hashed lockfile resolved with uv, a CycloneDX bill of materials and GitHub's Sigstore-signed build provenance; fuzzing (9.8) found four defects (SR-01 to SR-04 in the review), all fixed. The interface (9.9) writes to a case with the user's own key, and method cards are installed with the package. Exit gate: security review findings closed or accepted with justification (met for the internal review; the independent review is outstanding); M6 calibrated on synthetic tracks (met); a release built from the lockfile with its bill of materials and signed statement (met by the build workflow on each push and tag). An integration review after Phase 9 (0.11.1) tested these features against each other and against the earlier parts and fixed six defects at the seams: the vault key outlived a closed case; locked encrypted cases were unclear in the interface; server-mode backups could not be restored (they now restore as standalone copies); redaction by an investigator was left half done; restricted objects could leave in a whole-case copy made by someone other than a case lead; and refused backups, exports and replicas wrote their files before the refusal. The plan for Phase 10 is unchanged.

### Phase 10: External validation (size L)

| WP | Work package | Deliverable |
|---|---|---|
| 10.1 | Blind synthetic trials by independent testers | Trial report |
| 10.2 | Validation report assembled from RTM, method cards, calibration results | Validation dossier |
| 10.3 | Methodology paper for peer review | Manuscript |

**Exit gate:** validation dossier sufficient to support expert evidence on the methods (subject to jurisdiction-specific review). The "someone other than the builder" check from the Phase 8 exit gate should be done no later than 10.1, by the independent testers if not before.

### Dependency summary

```
P0 → P1 → P2 ─┐
          P3 → P4 → P5 → P6 → P7 → P8 → P9 → P10
```

P2 and P3 can run in parallel once P1 is complete. P8 can begin early (UI scaffolding) but cannot exit before P5.

---

## 10. Governance for AI-assisted development

AI-assisted coding is efficient for this project's glue, user interface and data plumbing, and risky for its cryptography, numerics and parsers. Rules:

1. **Specification first.** Each work package starts from a written specification and its tests; code is generated against the tests, not the other way round.
2. **No AI-written cryptographic primitives.** Use the `cryptography` library (or PyNaCl) for hashing, signatures and key handling; AI-written code may only call them.
3. **No AI-written geodesy, solar or orbital mathematics.** Call GeographicLib, pyproj and Skyfield; AI-written code may only wrap them with explicit reference frames.
4. **No AI-written format parsers.** Use the extractor suite; first-party code only maps outputs.
5. **Clean-room record.** When open-source projects are consulted for design ideas, log which ones and what was learned (not copied) in `docs/clean_room_log.md`.
6. **Pinned, hashed dependencies.** Lockfiles with hashes; a software bill of materials (CycloneDX) per release; the release itself recorded as a signed statement, so the software's own supply chain is auditable.
7. **Review checklist for every generated change:** units and reference frames; time zones; error handling on untrusted input; no network calls from workers; ledger event emitted for every state change.
8. **Commits in your name only**, per your repository convention; acknowledgements in the README.

---

## 11. Risk register

| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| K1 | False precision: maps overstate certainty | High | High | Calibration gates; mandatory uncertainty fields; reports lead with regions, not points |
| K2 | Silent maths errors in AI-written code | High | High | Rules 2 to 4 in section 10; simulator; property tests |
| K3 | Metadata over-trusted | Medium | High | Reliability classes; promotion required; tamper mixture in M0 |
| K4 | Hostile files compromise the host | Medium | High | Isolated workers; no network; fuzzing; working copies only |
| K5 | Licence non-compliance | Medium | Medium | Tier policy; licence register; do not bundle Tier B binaries |
| K6 | Anchor provider failure (TSA ceases operation) | Low | Medium | Preserve validation material; dual anchoring (RFC 3161 plus OpenTimestamps) |
| K7 | Key compromise | Low | High | Operating-system credential store; rotation and revocation events; per-event signatures limit blast radius |
| K8 | Extractor behaviour changes on upgrade | Medium | Medium | Golden tests; tool-upgrade protocol |
| K9 | Scope creep across seven modules | High | Medium | Phase gates; one module at a time |
| K10 | Single-maintainer fragility | High | Medium | Method cards, RTM and documentation sufficient for handover |
| K11 | Admissibility depends on process, not software | Certain | High | Documented procedures, competence records and validation dossier alongside the tool |
| K12 | Reference maps are wrong, out of date or mis-licensed, and the error passes silently into results | Medium | High | Reference layers are ledgered with source, licence, date and accuracy; priors leak rather than exclude; diagnostics show each prior's influence |

---

## 12. Open decisions

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Standalone repository or suite module | Module in `research-suite-core`; sibling repository | Sibling repository discovered by the suite launcher: keeps evidential code isolated and separately versioned |
| D2 | User interface toolkit | PySide6 desktop; local web UI | PySide6 for the launcher fit; keep the map component web-based (MapLibre) inside a Qt web view |
| D3 | Time-Stamping Authority | Commercial qualified TSA; free TSA | A qualified TSA for production; a free TSA for development only |
| D4 | Bundle Tier B tools | Bundle with notices; detect user-installed copies | Detect and hash user-installed copies; provide installation guidance |
| D5 | C2PA trust list | Default trust lists; investigator-curated | Investigator-curated, logged as configuration |
| D6 | Confidence vocabulary | Adopt an existing verbal scale; define own | Define own, with published mapping to probability bands |
| D7 | Basemap source | User-supplied offline file; configured online tile server | Offline file (PMTiles or MBTiles) by default; online sources only as a logged configuration, never a commercial service whose terms forbid caching |

*Outcomes to Phase 8:* D1 sibling repository, as recommended. D2 a local browser interface instead of PySide6, served on the loopback address with a session token and a strict content security policy; since 0.10.2 it can also be shown in a native window (pywebview with Edge WebView2 on Windows) without changes to the interface, which keeps the launcher fit that PySide6 was recommended for. D6 adopted a scale modelled on the UK Professional Head of Intelligence Assessment's probability yardstick (six words, gaps between bands), recorded in each case's ledger, rather than a wholly new vocabulary: readers who know the yardstick read it correctly. D7 offline MBTiles, as recommended. D3, D4 and D5 remain open for production use.

---

## 13. Reference list

Standards, legislation and protocols
- Berkeley Protocol on Digital Open Source Investigations (OHCHR and Human Rights Center, UC Berkeley School of Law, 2022) HR/PUB/20/2.
- ISO/IEC 27037:2012 Information technology: Security techniques: Guidelines for identification, collection, acquisition and preservation of digital evidence.
- Forensic Science Regulator Act 2021; Forensic Science Regulator, *Forensic Science Activities: Statutory Code of Practice* (version 2, June 2025).
- Evidence Act 1950 (Act 56) (Malaysia), ss 90A to 90C.
- RFC 3161, Internet X.509 Public Key Infrastructure Time-Stamp Protocol (TSP).
- RFC 8785, JSON Canonicalization Scheme (JCS).
- RFC 9943, An Architecture for Trustworthy and Transparent Digital Supply Chains (SCITT), June 2026.
- J Fassbender, *Bitcoin-Anchored Temporal Proof for Transparency Services* (IETF Internet-Draft, work in progress, 2026). Not a standard.

Software (licence as checked December 2026; re-verify before release)
- ExifTool (P Harvey): GPL-1+ or Artistic.
- MediaInfo (MediaArea): BSD-2-Clause.
- FFmpeg / ffprobe: LGPL-2.1+ (GPL-2+ if built with GPL components).
- Apache Tika: Apache-2.0.
- pikepdf: MPL-2.0.
- c2pa-python (Content Authenticity Initiative): MIT / Apache-2.0.
- warcio (Webrecorder): Apache-2.0.
- yt-dlp: Unlicense (release binaries include code under other licences).
- gallery-dl: GPL-2.0.
- hachoir: GPL-2+.
- exiv2: GPL-2+ (commercial licence available).
- Sherloq: GPL-3.0 (research and educational toolset).
- GeographicLib, pyproj, Skyfield, NumPy, SciPy: permissive (verify each in the licence register).

Peer-reviewed and scholarly background (for method cards)
- C Ashton and others, 'The Search for MH370' (2015) 68 *Journal of Navigation* 1 (open access).
- S Davey and others, *Bayesian Methods in the Search for MH370* (Springer 2016) (open access, CC BY-NC 4.0).
- R Ghioni, M Taddeo and L Floridi, 'Open source intelligence and AI: a systematic review of the GELSI literature' (2024) 39 *AI & Society* 1827.

---

## 14. Plan revision after Phase 8 (December 2026)

An integration review after Phase 8 exercised the phases together rather than one at a time: a case built from synthetic images (M1 to M3) and another from synthetic sound (M4) with solar, terrain and Doppler runs added; claims taken through review; reports and bundles of every profile; hand-off of a whole case by folder and by file and continued review in the receiving case; transfer of single objects between cases; removal of run records after claims had been made on them; key revocation; anchored ledgers in bundles; every interface page in both languages and both reading modes; and the command-line entry points. Defects found and fixed (0.10.1):

- a report, and so every export bundle, failed once any record of a run had been removed; reports now say what was removed and when, and record reproduction as not possible;
- the report variable for withdrawn claims shadowed the record of removed objects;
- a case with nothing yet analysed could not be reported or exported (the report event needs inputs);
- claims, reviews and reports could be tombstoned, which would have broken the review record; they are now kept, and readers skip removed objects;
- the bundle verifier could not check time-stamp anchors (no way to supply the authority's root);
- a hand-off file given to the bundle verifier produced a misleading message; a closed case gave "ledger is not connected";
- the synthetic case builders failed when given a work folder that did not yet exist; the legacy geometry generator failed with a bare `KeyError` in the engine;
- `geoworkosint-compliance --help` was read as a repository path; `python -m geoworkosint.ui.server` did nothing;
- the claims map showed internal action names; the local server printed tracebacks when a browser closed a connection early.

Plan changes: M6 (transport tracks) was in the module table but in no phase, so it is now work package 9.6; Phase 9 gains supply-chain tooling (9.7), nightly fuzzing (9.8) and interface write workflows with method cards installed (9.9); the design constraints above carry into Phase 9; the outcomes of decisions D1, D2, D6 and D7 are recorded; and new features (MOD-08, PLAT-01 to PLAT-04, LEDGER-11, UI-08, GOV-07 to GOV-09, VAL-01 and VAL-02) and requirements (R-059 to R-064) are in the compliance register, with Phase 9 tests named in advance.
