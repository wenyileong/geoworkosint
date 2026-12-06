# Method card: M6 Transport tracks (sightings of platforms with known tracks)

## Purpose

Turns sightings of a platform whose track is known (an aircraft from an ADS-B export, a vessel from AIS, a vehicle from GPS) into a likelihood over the camera's place: at the moment seen, the camera was within sight of where the track puts the platform, in the direction and at the distance read from the picture. It does not identify the platform; that the object in the picture is the platform of the track is the investigator's assertion and must be recorded as such.

## Method version

1.0.0 (Phase 9, version 0.11.0).

## Model

1. **Platform position.** Fixes are read from the track file (CSV with the standard library's reader; GPX with `gpxpy`) and interpolated linearly between the two fixes either side of the sighting time, in a local tangent plane centred on the track. Variance: the fixes' own, weighted, plus an allowance (c w (1-w) L)^2 for the path not being straight between fixes, with L the distance between them and c = `curve_allowance` (default 0.5).
2. **Time.** The sighting time (UTC) has a normal uncertainty, integrated out by 7-point Gauss-Hermite quadrature.
3. **Geometry.** From each candidate cell, distance and azimuth to the platform are geodesics on the WGS84 ellipsoid (PROJ). The cell's own extent enters as a normal position error of side / sqrt(12).
4. **Readings.** A bearing: normal on the wrapped azimuth difference, its standard deviation combining the stated angular error with the position error over the distance. A range: normal on the distance. A visibility limit R: the normal distribution function of (R - d) over a soft edge of 5 per cent of R.
5. **Gross errors.** With `outlier_probability` e each sighting is genuine with probability 1 - e, or uninformative (bearing uniform, range uniform over `outlier_range_m`).
6. **Simulation.** Invented platforms (aircraft 60 to 230 m/s, vessels 3 to 12 m/s, vehicles 8 to 30 m/s) on gently turning paths sampled every second, passing a hidden camera at 15 to 70 per cent of the visibility limit; fixes reported every `fix_interval_s` with position noise; sightings at moments the platform was within the limit, with noisy times, bearings and ranges.

## Assumptions

- **Identity.** The platform in the picture is the one in the track. A misidentified platform is a gross error; the outlier model helps only when other sightings disagree.
- **Clocks.** Track times and sighting times are UTC. A camera clock with an unknown offset must be covered by the stated time uncertainty, or synchronised first.
- **Height.** Distances are horizontal. An aircraft's altitude is not modelled: a visibility limit or range must be horizontal, and a bearing to a high aircraft seen almost overhead is poorly defined.
- **Path between fixes.** Linear, with a curvature allowance. Manoeuvres between sparse fixes beyond the allowance bias the platform's position.
- **Track fidelity.** The fixes' stated errors are right. ADS-B positions are the aircraft's own navigation solution and can be spoofed or degraded; AIS positions can be wrong or deliberately falsified.

## Inputs

Observations `track_point` (track id, time, WGS84 position; normal error in metres) and `platform_sighting` (track id, time; bearing with its error, range with its error, and/or a visibility limit; normal error in seconds on the time). Parameters `outlier_probability`, `outlier_range_m`, `curve_allowance`, `max_gap_s`. Coded checks: unsupported kinds; times not in UTC; invalid positions; tracks with fewer than two fixes or two fixes at one time; sightings naming an unknown track, outside the track's times, or giving no reading; bearings without a positive error or not from true north; ranges without a positive error; long gaps around a sighting, large time uncertainty, unused tracks (warnings).

## Outputs

A log-likelihood field with its digest and parameters.

## Uncertainty treatment

Track error, time error and the path between fixes are carried into each sighting's likelihood; the investigator states bearing, range and visibility errors.

## Known failure modes

- A sighting of a different platform with a similar track.
- A camera clock offset larger than the stated time uncertainty: for a fast aircraft, ten seconds move it about two kilometres.
- Visibility limits alone are conservative: in calibration the regions contain the truth more often than stated (they are larger than they need be), because the limit says only "somewhere within", not where.
- Spoofed or falsified ADS-B or AIS tracks.

## Validation evidence

T-MOD-010: registration, records valid against the observation schema, input checks, interpolation with the curve allowance, noise-free sightings peaking within 150 m of the camera, visibility alone giving a flat corridor, a gross bearing set aside, CSV and GPX track files read with their time zones. T-CAL-006: seeded scenarios (aircraft with bearings and visibility, vessels with bearings and ranges, gross sightings) within three binomial standard errors and a Kolmogorov-Smirnov test at 1 per cent. Larger runs in `docs/validation/phase9_calibration.json`: aircraft with bearings (200 runs: 57 and 95 per cent in the 50 and 95 per cent regions; median error 368 m), vessels with bearings and ranges (200: 56 and 98 per cent; 223 m), vehicles with sparse fixes (100: 58 and 97 per cent; 84 m), gross sightings (100: 50 and 94 per cent; 345 m), all within their bands; visibility alone (200: 65.5 and 100 per cent; median error 2.2 km) is conservative, not calibrated. T-INT-001: M6 fused with M0 to M5 on one invented place.

## Change history

- 2026-12-06: first version (Phase 9).
