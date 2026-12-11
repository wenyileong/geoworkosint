# geoworkosint

<img src="packaging/icon/geoworkosint.svg" alt="GeoWork OSINT icon" width="72" align="right">

An evidence-grade workbench for open-source geolocation and chronolocation, built around one principle: every location estimate must be traceable, reproducible and open to challenge.

The full design is in [`docs/build-plan.md`](docs/build-plan.md). Development and validation use synthetic data only; no real case or dataset is used.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | Specification and governance: schemas, requirements traceability, licence policy, threat model, method cards | Complete (0.1.0) |
| 1 | Evidence vault, audit ledger, standalone verifier | Complete (0.2.0) |
| 1+ | File management: inventory, moving and copying cases and objects safely | Complete (0.3.0) |
| 2 | Acquisition and metadata extraction | Complete (0.4.0) |
| 3 | Simulator, geometry core (M1) and the local interface | Complete (0.5.0) |
| 4 | Inference engine, M0 metadata module and reference geodata | Complete (0.6.0) |
| 5 | Media workbench, solar and terrain; online reference data and offline basemap | Complete (0.7.0) |
| 6 | Acoustic module | Complete (0.8.0) |
| 7 | Doppler and orbital module | Complete (0.9.0) |
| 8 | Reasoning, review, reporting and export | Complete (0.10.0); exit gate needs checking by a second person |
| 9 | Hardening, M6 transport tracks, supply chain | Built (0.11.0); exit gate awaits the independent security review |
| 10 | External validation | Planned |

## Repository layout

```
compliance/                  requirements traceability, licence register, threat model, method cards
docs/build-plan.md           detailed build plan
src/geoworkosint/schemas/    JSON Schemas (draft 2020-12) and examples
src/geoworkosint/            application code
tests/                       test suite (each test declares the requirement tests it covers)
```

## Getting started

Python 3.11 or later.

```
python -m pip install -e ".[test,geo,geodata,solar]"
python -m pytest
python -m geoworkosint.compliance .
```

The compliance checker must report zero errors before any commit. It cross-checks the requirements traceability matrix, the feature list, the threat model, the method cards, the licence register, `pyproject.toml`, the schemas and the test suite against each other.

## Using the ledger (Phase 1)

```python
from geoworkosint.case import Case
from geoworkosint.keys import Signer

signer = Signer.generate("u_investigator")
signer.save("investigator-key.pem", "a long passphrase")   # keep outside the case folder

case = Case.create("cases/example", "Example case", signer, "Investigator name")
event = case.ingest("photo.jpg", justification="Received from source")
sha = event["outputs"][0]["sha256"]
data = case.read_for_analysis(sha, "measure shadow")       # hash re-checked, access logged
case.anchor(RFC3161Provider("https://your-tsa.example"))   # from geoworkosint.anchor
```

Verify a case independently (exit status 0 pass, 2 warnings, 1 failure):

```
python -m geoworkosint_verifier cases/example --tsa-root tsa-root.pem --witness 120:<root>
```

## Managing files (inventory and transfers)

```python
from geoworkosint.inventory import build_inventory, write_csv, locate
from geoworkosint.custody import transfer_case, export_bundle, import_bundle, transfer_objects

write_csv(build_inventory("cases/example"), "inventory.csv")       # what is held and how it was used
locate("cases/example", "D:/Downloads/some-file.jpg")               # is this file (by content) in the case?

transfer_case(case, "E:/cases/example", mode="handoff")            # move custody to another folder
transfer_case(case, "F:/disclosure/example", mode="copy")          # read-only copy
export_bundle(case, "example.gwbundle", mode="handoff")             # to another device ...
import_bundle("example.gwbundle", "C:/cases/example", receiver=me)  # ... and receive it there
```

Never copy a case folder by hand while you keep working in the original: two live copies fork the record. Use a handoff (move) or a copy (read-only).

## Extracting metadata (Phase 2)

Install the optional tools you want to use: ExifTool, MediaInfo and FFmpeg (separate programs), `pip install -e ".[extract]"` for pikepdf, c2pa-python and warcio, and optionally yt-dlp, gallery-dl and a local Apache Tika server.

```python
from geoworkosint.extract.runner import extract
from geoworkosint.extract.adapters.exiftool import ExifToolAdapter
from geoworkosint.extract.adapters.mediainfo import MediaInfoAdapter
from geoworkosint.extract.adapters.ffprobe import FFprobeAdapter
from geoworkosint.extract.checks import consistency_report
from geoworkosint.acquire import capture_web, download_platform

for adapter in (ExifToolAdapter(), MediaInfoAdapter(), FFprobeAdapter()):
    extract(case, sha, adapter)                 # raw output, run record and assertions, all logged
report = consistency_report(case, sha)          # flags where the tools disagree

capture_web(case, "https://example.org/page")   # WARC of the full HTTP exchange
download_platform(case, url, "yt-dlp")          # media plus platform metadata as claims
```

Metadata is recorded as claims by a source, never as fact.

## Geometry and scenarios (Phase 3)

`geoworkosint.geo` wraps GeographicLib and pyproj: WGS84 positions, azimuths from true north, distances along the ellipsoid and a local east-north-up frame, with `decimal_str` as the only way a computed number enters a record. `geoworkosint.sim` generates seeded scenarios with a hidden truth (the same seed always gives the same file, named by its SHA-256), and `geoworkosint.modules.GeometryModule` (M1) turns bearings into a likelihood: resection or intersection, bearings from true north or from a camera's axis with the heading integrated out, a gross-error model and uncertain known points.

```python
from geoworkosint.sim import generate, fit_scenario
from geoworkosint.sim.calibration import field_summary

scenario = generate("geometry", seed=7, params={"points": 5, "sigma_deg": "1", "outlier_probability": "0.05"})
fit = fit_scenario(scenario)          # coarse then fine grid, uniform prior
print(field_summary(fit["field"]), fit["field"].digest())
```

Calibration (`run_calibration`, or `python scripts/calibrate_m1.py`) checks that the 50 and 95 per cent regions contain the truth as often as they claim. The recorded evidence is in [`docs/validation/m1_calibration.json`](docs/validation/m1_calibration.json); the method card is [`compliance/method_cards/m1-geometry.md`](compliance/method_cards/m1-geometry.md).

## Inference and reference geodata (Phase 4)

`geoworkosint.infer` fuses module likelihoods with named priors on an adaptive grid (cells split where the posterior lies), reports 50 and 95 per cent highest-density regions, runs diagnostics (leave one out, conflicts, the chance that a GPS tag was forged given the other evidence, bearings that do not fit, sensitivity to stated uncertainties and to the tamper probability) and records a run in a case as one ledger event. `geoworkosint.modules.MetadataModule` (M0) lets a GPS tag count only as far as its stated chance of forgery allows.

`geoworkosint.geodata` imports map files (GeoJSON, GeoPackage, FlatGeobuf, zipped Shapefile, GeoTIFF) through an isolated worker, with source, licence, retrieval date and positional accuracy required and ledgered, and turns them into priors (mask, distance, raster) or landmarks for M1. Priors never exclude a place outright.

```python
from geoworkosint.geodata import import_layer, load_layer, MaskPrior
from geoworkosint.infer import UniformPrior
from geoworkosint.infer.diagnostics import run_all
from geoworkosint.infer.record import record_model_run, trace_model_run
from geoworkosint.sim import generate, save_scenario
from geoworkosint.sim.calibration import infer_scenario

layer = import_layer(case, "land.gpkg", {"title": "Land", "source": "...", "licence": "ODbL-1.0",
                                         "retrieved_on": "2026-12-01", "positional_accuracy_m": "5"})
scenario = generate("combined", seed=4)
source = case.ingest(save_scenario(scenario, folder))["outputs"][0]["sha256"]
post = infer_scenario(scenario, priors=[UniformPrior(),
                      MaskPrior(load_layer(case, layer["layer_sha256"]), layer["layer_sha256"], leak="0.01")])
run = record_model_run(case, post, parents=[source], diagnostics=run_all(post))
```

`trace_model_run` follows a stored run back to each layer's original file, licence and source. Evidence: [`docs/validation/infer_calibration.json`](docs/validation/infer_calibration.json); method cards for [M0](compliance/method_cards/m0-metadata.md), the [inference engine](compliance/method_cards/inference-engine.md) and [reference geodata](compliance/method_cards/reference-geodata.md).

## Images, Sun and terrain (Phase 5)

`geoworkosint.media.frames` lists and extracts frames with ffprobe and ffmpeg (separate programs, on a working copy) and stores a frame as a derivative; previews are blurred unless revealed, and revealing in a case is logged. `geoworkosint.media.measure` turns picked pixels into observations with their uncertainty: bearings from the camera axis (M1), skyline angles (M3), shadow directions and length ratios (M2). `SolarModule` (M2, Skyfield with the ephemeris shipped locally) and `TerrainModule` (M3, horizons from an elevation model with curvature and refraction) turn those into likelihoods that fuse with M1.

```python
from geoworkosint.media.frames import record_frame
from geoworkosint.media.measure import Lens, record_measurement_file

frame = record_frame(case, media_sha, frame=0)["frame_sha256"]
record_measurement_file(case, frame, json.load(open("measurements.json")))   # from the Measuring page
```

`geoworkosint.sim.e2e.build_case(case)` runs the whole chain on invented images (the Phase 5 exit gate): a level photograph with landmarks and a skyline and an overhead shadow photograph are drawn from a hidden truth, measured from their pixels, located by M1, M2 and M3 together, and summarised (`geoworkosint.report`). Reference data can be fetched online only from hosts a `FetchPolicy` names (`geoworkosint.geodata.fetch`), each request kept as WARC; basemaps are local MBTiles or PMTiles files only. Evidence: [`docs/validation/phase5_calibration.json`](docs/validation/phase5_calibration.json); method cards for [M2](compliance/method_cards/m2-solar.md), [M3](compliance/method_cards/m3-terrain.md) and [measuring on images](compliance/method_cards/media-measurement.md).

## Sound and synchronisation (Phase 6)

`geoworkosint.media.audio` decodes sound with ffmpeg (separate program, working copy) on the file's own clock, draws waveforms and spectrograms, proposes onsets and turns marked events into `acoustic_onset` and `flash_to_bang` observations. `geoworkosint.media.sync` finds the offset between two recordings' clocks by PHAT-weighted cross-correlation, with an uncertainty from the scatter across parts of the span and a warning when the sound repeats. `AcousticModule` (M4) locates the source from arrival-time differences and flash-to-bang ranges, with the speed of sound from the air temperature, the clock offsets, emission times and recorder positions integrated out, and at most one wrong reading set aside (`outlier_weights` says which).

```python
from geoworkosint.media.audio import record_event_file
from geoworkosint.media.sync import record_sync_file

record_event_file(case, video_sha, json.load(open("events.json")))   # from the Sound page
record_sync_file(case, json.load(open("sync.json")))                 # cross-correlated again on the case's copies
```

`geoworkosint.sim.acoustic_e2e.build_case(case, sync_error_s=0.25)` runs the Phase 6 exit gate on invented videos: recorders on clocks seconds apart, synchronised from a loudspeaker announcement, located by M4, with an injected synchronisation error identified. Evidence: [`docs/validation/phase6_calibration.json`](docs/validation/phase6_calibration.json); method card: [M4](compliance/method_cards/m4-acoustic.md).

## Satellites and Doppler (Phase 7)

`geoworkosint.geo.orbit` gives satellite positions and velocities from two-line elements through Skyfield's SGP4 propagator, in ITRS, with ground places converted by PROJ; range rates agree with Skyfield's own topocentric computation. `DopplerModule` (M5) locates a ground transmitter from the frequencies a satellite received over a pass and from frequency differences between two satellites, with the transmitter's oscillator offset (and optional drift) and each satellite's along-track ephemeris error integrated out, and at most one wrong reading set aside. The workbench and calibration pages offer Doppler scenarios. Evidence: [`docs/validation/phase7_calibration.json`](docs/validation/phase7_calibration.json); method card: [M5](compliance/method_cards/m5-doppler.md), which sets out the ephemeris and oscillator limitations.

## Claims, review, reports and export (Phase 8)

Findings are stated as claims in the words of a fixed confidence scale (remote chance, unlikely, realistic possibility, likely, highly likely, almost certain), each standing for a band of probability with gaps between them. Where a claim rests on a computed basis (a credible region, or the probability inside a reference layer), the band must contain that probability. A claim is final only once another person has approved it with their own key; challenges and answers are kept, and so are withdrawn claims.

```python
from geoworkosint import reason
from geoworkosint.reason.review import review, finalise
from geoworkosint.report import record_case_report, export_bundle

cid = reason.create_claim(case, "The source lies within the 95 per cent region.", "almost_certain", [run_id],
                          basis={"kind": "region", "run": run_id, "level": "0.95"})["claim"]["id"]
reason.submit_for_review(case, cid)
# ... the reviewer opens the case with their own key and calls review(case, cid, "approved", "")
finalise(case, cid)
record_case_report(case)                                   # Markdown and HTML, stored in the case
export_bundle(case, "bundle", profile="disclosure")       # or standard, my_s90a, tribunal
```

An export bundle carries the signed ledger, inclusion proofs, keys, anchors, the objects supplied, the report, method cards, attributions for reference data and a copy of the standalone verifier, so a recipient needs only Python and `cryptography`:

```
cd bundle/verifier
python -m geoworkosint_verifier --bundle ..
```

The `disclosure` profile supplies every object and adds a schedule of everything the case holds or held, including removed items, withdrawn claims and adverse reviews. The `my_s90a` profile adds a draft statement to support a certificate under section 90A of the Evidence Act 1950 (Malaysia): it is not the certificate, which must be signed by the person responsible for the computer. The `tribunal` profile adds a generic electronic-bundle index, to be checked against the tribunal's own protocol. `python -m geoworkosint.report.demo OUT` builds a complete synthetic case and bundle.

## Hardening, server mode and transport tracks (Phase 9)

**Roles.** Each person in a case is a case lead, investigator, reviewer, auditor or read-only. The person who opens a case is case lead, investigator and reviewer; others are investigator and reviewer unless their roles are given when their key is added. Every action is checked against the signer's roles when it is recorded and again by the standalone verifier from the ledger alone, so an action recorded with another copy of the software is still caught. A claim may be made final only by its author or a case lead, never by the person who approved it.

```python
case.add_key(pub_hex, "u_audit", "Auditor", "external audit", roles=["auditor"])
case.set_roles("u_b", ["reviewer"], "reviews only from now on")
case.rotate_key(new_signer, "annual rotation")              # adds the new key, revokes the old one
```

**Keys, encryption and backup.** A signing key can be kept in the operating system's credential store (`Signer.save_to_keyring`, `Signer.load_from_keyring`; Windows Credential Manager, macOS Keychain, Secret Service). `Case.create(..., vault_passphrase=...)` encrypts the vault at rest with age (X25519 and scrypt, through `pyrage`); objects are encrypted as they are stored, so plaintext never reaches the disk, and every read is decrypted and checked against its hash. The ledger itself is not encrypted, so the record stays checkable without the key; it holds names, hashes and justifications. `backup.backup_case(case, out, passphrase=...)` (or `recipients=` for age public keys) writes one encrypted file; `backup.restore_case(...)` checks every file against the manifest inside it, verifies the restored case and records the restore. A backup of a server-mode case is restored as a standalone copy with its own ledger database (pass `server_dsn_env` to put it back into a database that has lost the case). The vault's key is held only while a case is open and forgotten when it closes. Keep a recovery recipient apart from the computer: there is no other way back to an encrypted vault.

**Data protection.** `dp.record_lawful_basis`, `dp.set_retention` and `dp.apply_retention` (removal when a retention period ends, with the reason recorded), `dp.restrict` (an object only case leads may view, analyse or export), `dp.redact_image` and `dp.redact_text` (redacted copies made in the isolated worker; the original is restricted, not removed), and `dp.dpia_template(case_dir)` (a data-protection impact assessment to complete). While any object is restricted, only a case lead may copy the whole case (backup, object-lock replica, custody transfer), and redaction by an investigator must leave the original unrestricted (`restrict_original=False`). Restriction is enforced by the software and by the verifier; someone with the vault's files and its passphrase can still read restricted originals outside the software.

**Server mode (optional extra `server`).** `Case.create(..., server_dsn_env="GEOWORK_PG")` holds the ledger in PostgreSQL, written under a lock per case so several computers can work on one case kept on shared storage; the connection string is read from the named environment variable and never stored in the case folder. Give the application's database role INSERT and SELECT only; triggers refuse changes to recorded rows. The JSON Lines mirror stays in the case folder, so the standalone verifier needs no database, and opening the case checks that the database and the mirror agree. `replica.replicate(case, bucket)` copies the vault's objects and a ledger snapshot to S3 storage with Object Lock in compliance mode, where nobody can delete or overwrite them until their retention ends; `replica.check_replica` compares a case with its replica. Object lock has been tested against an emulator only: test it with your storage provider before relying on it.

**Receipts and independent time.** `transparency.TransparencyLog` is a SCITT-like log (an RFC 9162 Merkle tree with signed tree heads; its receipts are JSON, not COSE): `case.anchor(TransparencyProvider(log))`, or `HTTPTransparencyProvider(url, log_key)` for a log served with `python -m geoworkosint.transparency serve`. The verifier checks receipts against log keys you trust: `geoworkosint-verify CASE --log-key HEX`. `anchor.OpenTimestampsProvider()` anchors checkpoints in the Bitcoin blockchain through the separately installed `ots` program (opentimestamps-client); `anchor.verify_opentimestamps` checks a proof once it is complete.

**M6 transport tracks.** `track_point` observations (a vessel's, vehicle's or aircraft's reported positions, read from CSV or GPX with `modules.m6_tracks.track_points_from_csv` and `track_points_from_gpx`) and `platform_sighting` observations (a camera saw the platform at a time, optionally on a bearing or at a range) place the camera where it could have seen the platform. Calibration on synthetic tracks is in `docs/validation/phase9_calibration.json`; with visibility alone, the stated regions are conservative (wider than they need be). The method card is `compliance/method_cards/m6-tracks.md`.

**Supply chain and security.** The Windows program is built only from `requirements/build-windows.txt`, in which every package is pinned with its hashes (regenerate with `python scripts/lock_build.py`); each build adds a CycloneDX bill of materials (`sbom.cdx.json`) and GitHub signs a provenance statement, which anyone can check with `gh attestation verify GeoWorkOSINT_<version>_windows.zip --repo wenyileong/geoworkosint`. Fuzz targets for every parser of untrusted input (`tests/fuzz`) run on each push and at length each night; the source is scanned with Bandit and the lockfile with pip-audit on each push. The developer's internal security review is in `docs/security-review/internal-review-phase9.md`; an independent review, briefed in `docs/security-review/independent-review-brief.md`, is still to be done.

## Checking a run again

`geoworkosint.infer.reproduce.reproduce_model_run(case, model_run_sha256)` rebuilds a recorded run from the case alone (modules, observations, priors, elevation models and the recorded cells), evaluates it again and compares the posterior and region hashes; a run made with other code is reported as `version_differs`.

## The interface

```
python -m pip install -e ".[geo]"
python -m geoworkosint.ui          # or: geoworkosint-ui
```

The interface opens in your browser and runs entirely on your computer: the server listens on `127.0.0.1` only (from port 8767, beside JAF Rule Bench on 8765 and the International Tax Network Lab on 8766), checks the `Host` header, needs a per-session token for every action and sends a strict Content Security Policy. It follows the research suite's look (the indigo icon with this tool's sky-blue nodes, the Lab's colours and layout, light and dark themes) and its conventions: British English and Simplified Chinese (`src/geoworkosint/ui/web/locales`, with fallback; add a language by copying `en-GB.json`), and Plain English and Technical reading modes.

| Page | What it does |
|---|---|
| Overview | Version, phase, modules, libraries, and the extractors found, with the program behind any launcher |
| Scenario workbench | Generate or open a scenario (bearings, optionally a GPS tag that may be forged, optionally an invented map prior), see the posterior on the adaptive grid with its 50 and 95 per cent outlines, the warnings and diagnostics, reveal the truth, download the scenario file |
| Calibration | Run many combined scenarios in the background (with progress and cancel) and compare stated with observed coverage |
| Geodesy | Distance and azimuths between two points; the point reached along an azimuth |
| Reference data | Read a map file in the isolated worker and see what an import would record, and where the layer lies; open an offline basemap (MBTiles or PMTiles) to draw layers and results over |
| Sound | Open recordings, see their waveform and spectrogram, accept proposed onsets or click to mark events, add flash-to-bang delays, and find the offset between two recordings' clocks; download the event and synchronisation files |
| Measuring | Open a photograph or video, step through frames, and measure bearings, skyline points, shadow directions and length ratios by clicking on a picture that stays blurred until you choose to see it; download the measurement file, or record it in a case opened for work |
| Case | Verify a case folder, list its objects and claims with their reviews, draw the claims map and preview or download the case report; restore a backup; reopen a recent case. Opened for work with your own key (from a key file or the credential store), the case becomes a workspace with sections: Summary (notes and checkpoints), Evidence (add files or folders, send objects to another case), Analyses (run and record an analysis of a scenario in the case), Claims (draft, submit, review, respond, withdraw, make final), People (add people, change roles, revoke keys), History (every event, newest first), Export (bundles, case reports, encrypted backups, handing over or copying the whole case) and, for a case lead, Data protection (lawful basis, retention, restriction). Each action is recorded under your name and allowed only if your role permits it |
| Methods | The method cards |

Maps over a basemap are drawn by MapLibre GL JS, vendored unmodified with a hash manifest (`ui/web/vendor`, BSD-3-Clause) and loaded only when a map is shown; the generated style points only at this computer and draws no labels, so nothing is fetched from the internet. Every chart is drawn by one runtime (`ui/web/plot.js`), so every chart behaves alike: wheel or pinch zoom on both axes or one, drag to pan, shift-drag to zoom to a box, double-click or Reset, typed axis ranges, a logarithmic scale where every value is positive, legend entries that hide or show a layer, a resizable frame and full screen, keyboard control, and download as PNG, SVG or CSV. Maps keep equal scales on both axes.

### In its own window

`python -m geoworkosint.ui.window` (or `GeoWorkOSINT.exe --window`) shows the same interface in a native window instead of a browser tab, using the operating system's web view through `pywebview` (Microsoft Edge WebView2 on Windows 10 and 11, WebKit on macOS, Qt or GTK on Linux): `python -m pip install pywebview`. Nothing in the interface changes: the window loads the same local page, with the same token and security policy, downloads are allowed, the window closes when Quit stops the server, and closing the window stops the server. Without `pywebview` it opens in the browser as before. In the window the interface also has menus (File, View, Help), the system's open, folder and save dialogs behind Browse buttons, dropping files onto an open case (or a folder to open it as a case), and it remembers the window's size and position (`window.json` in the user's settings folder).

Tables sort and filter, every question is asked in the interface's own dialog, and an automated WCAG audit (axe-core in Chrome, every screen in both themes) runs in CI and currently finds no violations.

Since 0.13 the interface also has a command palette (Ctrl+K, or Cmd+K on macOS: pages, recent cases, display switches and the open case's permitted actions in one box), a status bar (the open case, who is working and in which roles, what is running, and how long before an unused case closes, with a warning and Keep open before it does), and notices that keep errors on screen until dismissed and can be read again. Only one copy runs per user: starting it again brings the running one forward (`--new-instance` starts another). Every recorded operation on a case, including transfers of custody and measurements on video frames, can be done in the interface.

Since 0.14: keyboard shortcuts with a help overlay (`?`); a Settings page (theme, language, wording, where file dialogs open, how long an unused case stays open, recent cases, the update check), kept in `settings.json` in your settings folder and never holding a passphrase; case reports that print as A4 documents with page numbers (Print or save as PDF); and `--open PATH` to open a case folder or a `.gwbackup` backup at start or in the running program. The Windows installer can optionally (unticked by default, current account only) open `.gwbackup` files with the program and add "Open in GeoWork OSINT" to folders' right-click menu.

**Network.** The program listens on 127.0.0.1 only and makes no network request of its own, with one opt-in exception: if you switch on the update check in Settings (or press Check now), it asks GitHub for the latest published release and offers a link to its page. It never downloads or installs anything.

### Windows program

Each push builds a Windows program on GitHub (workflow `build-windows`): a folder holding `GeoWorkOSINT.exe` (console: browser interface, verifier, self-test) and `GeoWork OSINT.exe` (the program's own window, without a console), zipped with `READ_ME_FIRST.txt`, the third-party notices and SHA-256 hashes, and downloadable from the workflow run's artifacts. Before upload the program runs its own self-test (`GeoWorkOSINT.exe selftest`: data files, a case with two people, both isolated parser workers, a model run, a claim through four-eyes review, report, export bundle and verifier, the local interface, an M6 track analysis, and an encrypted case backed up, restored and verified), builds the demonstration case, verifies its bundle and checks that the interface refuses a request without the session token. It is built from the hashed lockfile, with a bill of materials and a signed provenance statement (see Phase 9 above). A tag such as `v0.11.0` also makes a draft release for the author to publish. The same build also makes a per-user installer (`GeoWorkOSINT_<version>_setup.exe`, Inno Setup, `packaging/installer.iss`): no administrator rights, Start-menu entries and an uninstaller, nothing else changed on the computer; each build installs it silently, runs the installed self-test and uninstalls it. Neither the program nor the installer is code-signed yet, so Windows SmartScreen warns on first run. To build it on a Windows computer instead, run `scripts\build_windows.bat`.

The program is a folder rather than a single file because the parsers run in separate worker processes started from the same executable; a single-file program would unpack itself again for each one. The external extraction tools (ExifTool, MediaInfo, FFmpeg, Tika) are not bundled; they are used if installed.

## Design rules in brief

- Originals are never modified; everything is hashed and logged.
- No floating-point numbers in hashed records; decimals are strings.
- Metadata is a claim by a source, never a fact.
- Tampering is made detectable, never claimed to be impossible.
- No first-party cryptography, geodesy or file-format parsers. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Licence

No licence has been chosen yet. Until one is added, all rights are reserved by the author.

## Acknowledgements

Designed and directed by Wen Yi Leong. Code, tests and documentation were written with the assistance of Claude (Anthropic). All commits are made in the author's name.
