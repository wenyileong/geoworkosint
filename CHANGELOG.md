# Changelog

## 0.8.0 (Phase 6: acoustic module)

- `geoworkosint.media.audio` (MEDIA-04): sound decoded by ffmpeg in isolated workers at a stated rate, mono, keeping the file's timestamps, so onset times agree with frame times; waveform envelope and spectrogram; onset proposals from a short-term to long-term energy ratio; marked events (`acoustic_onset`, `flash_to_bang`) through one function, stored as derivatives of the recording; event files from the interface recorded only if they recompute identically.
- `geoworkosint.media.sync` (MEDIA-05): offsets between recordings' clocks by PHAT-weighted cross-correlation, with an uncertainty from the scatter across parts of the span and an ambiguity warning for repetitive sound; manual offsets; a known source of the common sound may be named, so that its travel-time difference is modelled. Synchronisation files are cross-correlated again on the case's own copies before they are recorded.
- `geoworkosint.modules.AcousticModule` (M4, MOD-06): arrival-time differences and flash-to-bang ranges; speed of sound from the air temperature (integrated out); emission times, clock offsets and recorder positions integrated out exactly as a linear Gaussian model; at most one gross reading, with `outlier_weights` giving the probability that each reading is the wrong one; the likelihood averaged over each cell.
- Observation schema: kinds `acoustic_onset`, `clock_offset`, `air_temperature` and `flash_to_bang`, and the time frame `media_clock`.
- `geoworkosint.sim`: acoustic scenarios (recorders on clocks up to 30 s apart, optional known synchronisation source, flash-to-bang, gross readings and injected synchronisation errors) and `sim.acoustic_e2e.build_case`, a multi-video case written as Matroska files.
- Interface: a Sound page (waveform and spectrogram, proposed onsets, click to mark, flash-to-bang, synchronisation of two recordings, file downloads), in both languages and both reading modes; the media registry accepts sound-only files.
- Exit gate met: over 20 seeded multi-video cases the source lies in every 95 per cent region with and without an injected 0.25 s synchronisation error (50 per cent regions: 10 and 14 of 20), the median error of the most likely cell is under 5 m, nothing is flagged and every case verifies; the injected error is named as the wrong reading with probability above 0.95 in 19 of 20 cases. In the twentieth, the error could be explained as well by another recorder's clock, the region has two parts containing the truth, and the most likely cell lies in the wrong part (76 m off). M4 calibrates within tolerance in four configurations (200, 200, 100 and 100 seeds). Evidence in `docs/validation/phase6_calibration.json`.
- Compliance: features MEDIA-04, MEDIA-05, MEDIA-08, MOD-06 and SIM-04; requirements R-052 and R-053; threats TM-27 and TM-28; method card for M4; the media card covers sound and synchronisation. The Phase 5 measuring page is renumbered MEDIA-07, because the build plan reserves MEDIA-04 and MEDIA-05 for sound.
- Findings while building Phase 6:
  - Trimming decoded sound to a segment without keeping the file's timestamps placed the segment off by the sound stream's start delay (0.25 s in the test file). Decoding now keeps timestamps, so segment times are named on the media clock.
  - The marginal likelihood first lost accuracy (errors of 2e-4 in log-likelihood) because readings of about 1000 s were combined with uncertainties of milliseconds. Centring the broad prior of emission times and clock offsets on their least-squares values made the gross-reading algebra agree with direct computation to 1e-8.
  - With four recorders and one wrong synchronisation, the engine's first coarse grid evaluated cells at their centres and missed the narrow true peak, settling on a wrong one 100 m away. Treating the source's place within its cell as a nuisance (the cell's average likelihood) fixed this.
  - Periodic sound gave a PHAT-weighted second peak of only 0.7 of the first, below the ambiguity threshold, while the plain correlation showed 0.98. Ambiguity is now judged on both.

## 0.7.0 (Phase 5: media workbench, solar and terrain, online reference data and offline basemap)

- `geoworkosint.media.frames`: frame index (ffprobe) and frame-accurate extraction (ffmpeg) in isolated workers; frames stored as derivatives with their time; previews blurred by default and revealing logged as a view (SAFE-01, R-029 implemented).
- `geoworkosint.media.measure`: a pinhole lens (from focal length and sensor width, focal length in pixels or field of view; distortion refused), and tools for bearings from the camera axis, skyline points at a stated pitch, shadow directions in north-up overhead images and length ratios, with uncertainty propagated by the derivative. `run_item` is the single path from a pick to an observation; a measurement set is a derivative of its frame, and a file downloaded from the interface is recorded only if every observation recomputes identically.
- `geoworkosint.modules.SolarModule` (M2): shadow azimuth and length against the Sun's apparent position (Skyfield, JPL DE421 shipped by `skyfield-data`, so nothing is downloaded), the capture time integrated out, a time profile at a location for chronolocation, gross errors, `simulate()`. New `solar` extra.
- `geoworkosint.modules.TerrainModule` (M3) with `geoworkosint.geodata.terrain`: elevation models resampled onto a local grid by the isolated worker; horizons by ray marching with Earth curvature and refraction; skylines from true north or the camera axis (heading integrated out); a common offset for pitch and height errors integrated by Gauss-Hermite quadrature; horizons cached per cell.
- `geoworkosint.geodata.fetch`: online acquisition off by default and limited to hosts a policy names; each request captured as WARC and ledgered; the layer record names the request; Overpass responses converted to GeoJSON as a recorded derivative.
- `geoworkosint.geodata.tiles`: offline basemaps from local MBTiles (tile by tile) and PMTiles (HTTP range), fingerprinted by SHA-256, with a generated MapLibre style that refers only to this computer. MapLibre GL JS 5.24.1 and PMTiles 4.5.0 are vendored unmodified with a hash manifest.
- `geoworkosint.report`: a summary of a model run written from the ledger and stored as a derivative (the full report generator remains Phase 8).
- `geoworkosint.sim`: synthetic landscapes (GeoTIFF), solar and terrain scenarios, a synthetic relief basemap, and `sim.e2e.build_case`, the end-to-end synthetic case.
- Interface: a Measuring page (open an image or video, step through frames, pictures blurred until revealed, click to measure, download the measurement file); offline basemaps on the Reference data page, with previewed layers and workbench results drawn over them; the chart runtime gains a picture layer, click-to-pick and downward image rows. All new text in both languages and both reading modes.
- Exit gate met: two images drawn from a hidden truth are ingested, framed, measured from their pixels and located by M1, M2 and M3 together; the truth lies in the 95 per cent region, no check is flagged, every observation traces to its image, the stored summary regenerates identically and the verifier passes. Over 20 seeded cases the truth lies in every 95 per cent region (and every 50 per cent region: the stated pick uncertainty of 1.5 pixels is several times the error of the automated colour picks, so these regions are deliberately conservative), the median error of the most likely cell is 1.5 m, nothing is flagged and every case verifies. M2 and M3 calibrate within tolerance on their own scenarios. Evidence in `docs/validation/phase5_calibration.json`; M1 and engine evidence regenerated for this version.
- Compliance: features MEDIA-01 to MEDIA-03, MEDIA-06, MEDIA-07, MOD-04, MOD-05, GEODATA-06, SIM-03 and INFER-07; SAFE-01, GEODATA-04 and GEODATA-05 implemented; requirements R-049 to R-051, with R-029, R-047 and R-048 implemented; threats TM-22 to TM-26; licence register adds skyfield, skyfield-data, pmtiles (Python, test), the two vendored browser libraries and Playwright (optional browser tests); method cards for M2, M3 and measuring on images; M1 and engine cards updated.
- Findings while building Phase 5:
  - Skyfield cannot observe from many places at once; the Sun's geocentric apparent direction is instead rotated into each place's horizon with Skyfield's own rotation, which agrees with its topocentric result to well under the measurement uncertainty (topocentric parallax, under 9 arcseconds, is ignored).
  - M2 first integrated the capture time on a fixed two-minute grid and its regions were too small: the Sun moves about half a degree in two minutes, more than the azimuth uncertainty. The step is now set from the measurement uncertainties.
  - M3 first treated each skyline point's error as independent and its regions were far too small: the camera's pitch and the observer's height shift every point together. They are now one shared offset, integrated out; the measuring tool records the pitch uncertainty with the points instead of adding it to each.
  - M1 integrated the unknown camera heading on a grid of half the smallest bearing uncertainty, which for bearings measured from pixels (about 0.1 degree) meant some 10 000 headings per cell and dominated the end-to-end run. M1 1.1.0 integrates normal bearings exactly (agreeing with a fine grid to 1e-12 and several hundred times faster); the grid remains for other cases.
  - The conflict check flagged a broad solar band against a sharp landmark fix that it contained, because two distributions of very different widths overlap little even when they agree. A conflict now also needs each side to keep less than 5 per cent of its probability inside the other's 99 per cent region.
  - The synthetic relief basemap first scaled each tile's colours to its own heights, so tile edges showed; one height scale now serves every tile.
  - The end-to-end case first stopped refining at 10 m cells, which left the landmark fix only a few cells wide and the truth's credible levels too coarse to judge; it now refines to 2 m.
  - A measurement file's observations first failed to recompute because the lens's focal length was rounded when written; observations are now computed from the lens as recorded.

## 0.6.0 (Phase 4: inference engine, M0 and reference geodata)

- Build plan: new section 5.9, reference geodata (GEODATA-01 to GEODATA-05), with work packages 4.6 and 4.7 (this release) and 5.5 and 5.6 (online acquisition and an offline basemap, next phase), a test corpus, risk K12 and decision D7.
- `geoworkosint.infer`: adaptive grid over a regional square in a local frame (cells split where 99.9 per cent of the posterior lies, with neighbours, until 400 cells hold it); fusion with explicit named priors; highest-density regions ranked by density on unequal cells; diagnostics (leave one out, conflicts, forgery probability of each GPS tag given the rest, gross bearings, sensitivity, tamper robustness); `record_model_run` writes observations, constraints, posterior, regions, diagnostics and the model-run record in one ledger event, with every reference layer used as an input; `trace_model_run` follows a run back to its layers' files, licences and sources.
- `geoworkosint.modules.MetadataModule` (M0): a GPS tag as a mixture of genuine (normal error) and forged (uniform over the region) at a stated tamper probability, with `simulate()`.
- `geoworkosint.sim`: combined scenarios (M1 bearings plus an optional M0 tag, which can be forced genuine or forged) and calibration of the fused posterior on the adaptive grid.
- `geoworkosint.geodata`: import of GeoJSON, GeoPackage, FlatGeobuf, zipped Shapefile and GeoTIFF through an isolated worker with drivers fixed by extension; normalised WGS84 layers with required source, licence, retrieval date and positional accuracy; mask, distance and raster priors that leak rather than exclude; point features as M1 landmarks.
- Interface: the scenario workbench runs on the inference engine (cells of different sizes, region outlines, GPS tag, an invented land-and-lake map prior, warning chips and a diagnostics panel with an influence chart); calibration uses combined scenarios; a new Reference data page previews a map file read-only; the chart runtime draws cells of different sizes and categorical axes.
- Exit gate met: combined M0 and M1 regions contain the truth at their stated rates with uniform credible levels; forged GPS tags and a deliberate gross bearing are flagged and genuine inputs are not; a layer used in a run traces back to its file, licence and source. Evidence in `docs/validation/infer_calibration.json`.
- Compliance: features INFER-01 to INFER-06, MOD-03, GEODATA-01 to GEODATA-05 and UI-05; requirements R-042 to R-048 (R-047 and R-048 planned for Phase 5); R-025 implemented; R-029 names its planned test; threats TM-20 and TM-21; licence register adds pyogrio, rasterio and shapely (the `geodata` extra); method cards for M0, the inference engine and reference geodata.
- Findings while building Phase 4:
  - Under numpy 2 a numpy float prints as `np.float64(3.1)`, so a position built from numpy values produced a broken PROJ pipeline string and a local frame in the wrong place, which made every likelihood look flat. Positions now convert their values to plain floats; a regression test covers it. Phase 3 code had always converted first, so its results were unaffected.
  - Refinement with a fixed number of rounds left the region only a few cells wide; it now continues until the region is resolved (400 cells holding 99.9 per cent).
  - The overlap between a forged tag and the bearings stayed above the conflict threshold when the stated tamper probability was high, so conflict alone missed forgeries; the posterior forgery probability of each tag catches them at every tamper probability tested.
  - A future retrieval date was reported as "not a real date", because the layer error is a kind of value error and was caught by the date parser's handler; the two checks are now separate.
  - The test that next-phase requirements need tests now uses a Phase 8 requirement; R-029 (Phase 5) names its planned test.
  - On Windows the map-reading worker wrote its JSON through the console code page, so a degree sign in a projected coordinate system's description arrived garbled and the GeoPackage, FlatGeobuf and Shapefile imports failed (GeoJSON in WGS84 did not). Both isolated Python workers now write ASCII bytes, and an empty or undecodable result is refused as unreadable.

## 0.5.0 (Phase 3: simulator, geometry core and the local interface)

- `geoworkosint.geo`: wrappers over GeographicLib and pyproj with stated frames (WGS84 positions, true-north azimuths, ellipsoidal distances, a local east-north-up frame through PROJ's `topocentric` operation), a square local grid, and `decimal_str` as the boundary between computed numbers and records.
- `geoworkosint.sim`: seeded scenario generator with a hidden truth; scenario files are canonical JSON named by their SHA-256, refuse edits and never overwrite; a calibration harness (coarse then fine grid, highest-density regions, the credible level at which the truth enters, distance of the most likely cell from the truth).
- `geoworkosint.modules`: the module contract (`validate_inputs`, `likelihood`, `simulate`) and M1 Geometry: resection and intersection, bearings from true north or from a camera's axis (heading integrated out), normal or uniform bearing errors, a uniform gross-error component, and widening for uncertain known points. Inputs are checked with coded errors and warnings (danger circle, no gross-error model). Likelihood fields carry a SHA-256 digest.
- Exit gate met: over seeded scenarios the 50 and 95 per cent regions contain the truth at their stated rates and the truth's credible levels are uniform (Kolmogorov-Smirnov at 1 per cent), for every configuration; evidence in `docs/validation/m1_calibration.json`.
- `geoworkosint.ui`: a local browser interface in the research suite's style (icon, colours, layout, themes), in British English and Simplified Chinese with Plain English and Technical reading modes, with one chart runtime giving every chart zoom, pan, box zoom, typed ranges, log scale, layer toggles, resizing, full screen and PNG, SVG and CSV export. Pages: overview, scenario workbench, calibration (background job with progress and cancel), geodesy, read-only case check and method cards. The server listens on the loopback address only, checks the Host header, requires a session token and sends a strict Content Security Policy.
- Icon: `packaging/icon/make_icon.py` draws it in the suite's style (indigo rounded square, white-ringed nodes) in this tool's colour, sky blue.
- Compliance: features GEO, SIM, MOD and UI; requirements R-038 to R-041; R-025 gains its first test; threats TM-18 and TM-19; licence register adds geographiclib, pyproj and numpy (the `geo` extra); method card for M1.
- Findings while building Phase 3:
  - A reference value remembered for the GeographicLib documentation example was for slightly different coordinates; the test now uses the documented coordinates and agrees to the millimetre.
  - The relative-bearing likelihood was first integrated over headings in steps of a quarter of the bearing uncertainty; for a smooth periodic integrand the trapezoidal sum is already exact to many digits at half that, which halves the cost with no change in calibration.
  - Reading-mode variants are keys ending in `.plain` and `.tech`, so a key named `mode.plain` (the menu label) was read as a variant of `mode`; the labels are now `mode.option_plain` and `mode.option_technical`, and a test checks that every `.plain` key has a `.tech` partner.
  - An empty language tag resolved to an empty set of strings instead of being refused; it is now refused.
  - Upper acceptance bands above 100 per cent were reported for small calibrations; bands are now clipped to between 0 and 1.
  - Drawing credible regions as filled cells over the likelihood hid both; they are drawn as outlines (solid 50 per cent, dashed 95 per cent), and the overview layer is left out where the detail grid covers it.
  - The test that checks next-phase requirements need tests now uses a Phase 5 requirement, since Phase 3 is current.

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
