# Method card: Reference geodata (import, priors, landmarks)

## Purpose

Brings maps and gazetteers into an analysis with the same traceability as evidence: the original file in the vault, its normalised form as a derivative, and its source, licence, retrieval date and positional accuracy in the ledger. It does not establish that a map is correct or current.

## Method version

1.0.0 (Phase 4, version 0.6.0).

## Model

1. **Reading.** An isolated worker (`python -I`, working copy, scrubbed environment, time limit, resource limits) reads the file with pyogrio (GeoJSON, GeoPackage, FlatGeobuf, zipped Shapefile) or rasterio (GeoTIFF). The GDAL driver is fixed by the file's extension, so a file cannot make GDAL open other files or network resources; remote file access is disabled in the worker.
2. **Normalisation.** Vector geometries are reprojected to WGS84 with PROJ and written as longitude and latitude decimal strings (7 places, about 1 cm); invalid geometries are counted, not repaired. GeoJSON without a coordinate system is taken as WGS84 (RFC 7946) and marked `crs_assumed`; other formats without one are refused. Rasters are described (size, transform, no-data value, statistics, WGS84 bounds) and sampled through the worker when used.
3. **Mask prior.** Density 1 inside the layer's polygons and a stated `leak` (above 0) outside, tested in longitude and latitude.
4. **Distance prior.** Density floor + (1 - floor) exp(-d / scale), with d the distance in metres from the layer's features in the grid's local frame.
5. **Raster prior.** Density floor + (1 - floor) (v / max v) ^ power for band-1 values v; no data counts as the floor.
6. **Landmarks.** Point features become `position` observations with the layer's stated accuracy (or a stated override) and the layer's hash, for M1.

## Assumptions

- The stated positional accuracy describes the map's error as a normal standard deviation.
- Containment in longitude and latitude is adequate away from the poles and the antimeridian; layers there are refused.
- A map shows the place as it was when the map was made, not necessarily when the evidence was made.

## Inputs

A reference file and its required metadata: title, source, licence, retrieval date (not in the future) and positional accuracy in metres.

## Outputs

The original file in the vault (an `ingest` event), the normalised layer (a `derive` event whose parameters record the metadata, the source coordinate system and the worker's library versions), and priors or landmark observations whose records name the layer by SHA-256.

## Uncertainty treatment

Priors never exclude a location: a leak or floor keeps every place possible, so a wrong map can be outweighed by evidence. The diagnostics show each prior's effect through the difference between runs with and without it.

## Known failure modes

- A plausible but wrong or outdated map shifts results without any internal sign; only review against the source can catch it.
- Coordinate systems stated wrongly in the file are reprojected faithfully and wrongly.
- Very large layers are refused (200,000 features, 100 million pixels).

## Validation evidence

T-GEODATA-001: the same synthetic land layer in four formats and two coordinate systems normalises to the same WGS84 geometry; rasters are described and sampled correctly with no data respected; required metadata is enforced; malformed files, a VRT disguised as a GeoTIFF and unsupported formats are refused; an import records its metadata in the ledger and the case still verifies. T-GEODATA-002: mask, distance and raster priors behave as specified, and a mask moves an ambiguous answer out of a lake. T-GEODATA-003: mapped landmarks locate an observer through M1. T-RUN-001 (exit gate): a run using a layer traces back to the layer's original file, licence and source.

## Change history

- 2026-12-05: Created with Phase 4 (version 0.6.0).
- 2026-12-05 (version 0.7.0): online acquisition through the WARC capture layer, limited to hosts a policy names, with Overpass responses converted to GeoJSON as a recorded derivative; offline basemaps (MBTiles, PMTiles) for display only, never as evidence; elevation models resampled for M3.
