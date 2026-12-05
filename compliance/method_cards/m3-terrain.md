# Method card: M3 Terrain (skyline against an elevation model)

## Purpose

Turns skyline elevation angles measured in a photograph into a likelihood over the camera's location by comparing them with the horizon computed from an elevation model at every candidate location. It does not identify the hills seen, and it says nothing where the model is missing, coarse or wrong.

## Method version

1.0.0 (Phase 5, version 0.7.0).

## Model

1. **Elevation model.** A GeoTIFF imported as a reference layer is resampled by the isolated worker onto a square local grid (bilinear), and named by a digest of the grid and the source file's SHA-256.
2. **Horizon.** From each candidate cell, at eye height (1.6 m by default), rays are marched along each azimuth to `max_range_m` (15 km by default) with bilinear heights; the drop of the Earth's surface is d² (1 - k) / (2R), with R = 6 371 008.8 m and refraction coefficient k = 0.13 by default. The horizon elevation is the largest angle along the ray.
3. **Azimuths.** True-north skyline points are compared directly. Image-axes points are relative to the unknown camera heading, which is integrated out under a uniform prior on a 1 degree grid; horizons are computed on a ring every 2 degrees and interpolated.
4. **Errors.** Each point's elevation residual is normal with its stated uncertainty, mixed with a uniform density over -10 to 60 degrees at `outlier_probability`. Errors shared by all points (camera pitch, eye height, the model's height at the observer) are one common offset, normal with the larger of `common_offset_sigma_deg` (0.1 by default) and any `pitch_sigma_deg` recorded with the points, integrated out by 9-point Gauss-Hermite quadrature.
5. **Simulation.** Skyline points are drawn from a finer elevation grid than the one used for analysis, so model error is present in calibration; a common pitch error is added.

## Assumptions

- The skyline picked is the true terrain horizon (not trees, buildings or cloud); the elevation model is a bare-earth or surface model as stated in its record.
- The camera has no roll and its pitch is as stated within its uncertainty.
- The lens is undistorted (the measuring tools refuse distortion they cannot handle).
- The elevation model is accurate at the scale of the distances that set the horizon.

## Inputs

Observations `elevation_angle` (`profile_id`, `azimuth_deg`, `elevation_deg`, optionally `azimuth_sigma_deg` and `pitch_sigma_deg`), all in one frame (`true_north` or `image_axes`), at least three points; parameters `dem_sha256` (which must match the grid given), `eye_height_m`, `max_range_m`, `refraction`, `outlier_probability`, `common_offset_sigma_deg`, `heading_step_deg`, `ring_step_deg`. Coded checks report a missing or mismatched grid, mixed frames, too few points, a skyline too narrow to fix a heading, and out-of-range values.

## Outputs

A log-likelihood field with its digest and parameters (including the grid digest).

## Uncertainty treatment

Point uncertainty from the measuring tool (pixel uncertainty and focal length propagated); the shared offset is integrated rather than ignored, because treating a common pitch error as independent between points makes regions falsely small (found during Phase 5 calibration).

## Known failure modes

- Nearby obstructions (trees, buildings) taken for the terrain skyline.
- Flat land: horizons near zero everywhere carry no information.
- Repetitive ridges: several places fit; regions are multi-modal and should be read as such.
- A coarse model misses near hills; skylines dominated by close terrain need a finer grid.
- Image-axes skylines narrower than about 15 degrees fix the heading poorly.

## Validation evidence

T-TERRAIN-001: bilinear heights, a wall at a known distance against the analytic horizon with and without refraction, unknown horizons off the model, the worker's resampling of a projected plane. T-TERRAIN-002: reproducible synthetic landscapes. T-MOD-007: input checks, a noise-free peak at the truth, caching without effect on results, a shared offset absorbed while scatter is not, simulated points as valid records. T-CAL-003: 40 seeded true-north scenarios within three binomial standard errors and the Kolmogorov-Smirnov test, and an image-axes scenario locating the camera. Larger runs are in `docs/validation/phase5_calibration.json`. T-EXIT-001: M3 in the end-to-end synthetic case.

## Change history

- 2026-12-05: Created with Phase 5 (version 0.7.0).
