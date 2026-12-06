# Method card: M1 Geometry (resection and intersection)

## Purpose

Turns bearings between an unknown point and known points into a likelihood over candidate locations. In resection the observer is unknown and bearings run from it to known landmarks; in intersection a target is unknown and bearings run to it from known observers. The output is a likelihood field and, under a stated prior, credible regions; the single most likely cell is a summary only. It does not establish that a landmark was identified correctly: a wrong identification is a gross error, which the module can absorb only at the rate it is told to expect.

## Method version

1.1.0 (Phase 5, version 0.7.0); 1.0.0 from Phase 3 (version 0.5.0).

## Model

1. **Frames.** Positions are WGS84 geodetic latitude and longitude in degrees; heights are not used, so the geometry is on the ellipsoid surface. Azimuths are degrees clockwise from true north at the observer. Magnetic and grid north are refused until a declination and convergence model exists. Distances are metres along the ellipsoid.
2. **Predicted bearing.** For each candidate cell the geodesic azimuth to (resection) or from (intersection) each known point is computed with PROJ's implementation of Karney's algorithms (through pyproj); GeographicLib serves scalar computations, and the tests require the two to agree.
3. **Bearing error.** The residual (observed minus predicted, wrapped to the interval from minus 180 to 180 degrees) has a normal density with the stated standard deviation (at most 30 degrees, where wrapping is negligible), or a uniform density for a stated half-width.
4. **Error in a known point's position.** A known point with position uncertainty s metres at distance d widens the bearing uncertainty by atan(s / d), added in quadrature, capped at 90 degrees near the point itself (where the direction is meaningless and the likelihood close to flat). A uniform position uncertainty is converted to its standard deviation.
5. **Gross errors.** Each bearing's density is mixed with a uniform density over the circle with weight equal to `outlier_probability`, so a single wrong bearing cannot force the answer far from the truth.
6. **Relative bearings (image axes).** A bearing measured from a camera's optical axis says the point lies at the axis heading plus the bearing. The heading is unknown and is integrated out under a uniform prior. Since 1.1.0, when every bearing is normal with a standard deviation of at most 20 degrees and there are at most 12, the integral is exact: the product of the mixtures is expanded over the subsets of bearings taken as genuine, and each product of normal densities in the heading has a closed-form integral (the circle's wrapping is negligible at these widths). Otherwise, or when `heading_step_deg` is given, a trapezoidal sum over headings is used (default step: the smaller of 1 degree and half the smallest bearing standard deviation). The recorded parameters name the method (`heading_integration`).
7. **Likelihood.** The log-likelihood of a cell is the sum of the log-densities of its bearings (for relative bearings, the log of the heading average of their product). Evaluation is on a square grid in a local east-north frame; the calibration harness uses a coarse grid over 1.5 times the spread of the known points, then a fine grid of six posterior standard deviations around the coarse posterior mean.
8. **Credible regions.** Under a uniform prior over equal-area cells, the region at level L is the smallest set of cells holding at least L of the probability.
9. **Simulation.** `simulate()` draws bearings from the true geometry with normal noise, replaces a bearing by a uniform draw with the stated gross-error probability, perturbs the reported positions of known points, and for image-axes bearings subtracts a hidden heading. Values are written as decimal strings.

## Assumptions

- Bearing errors are independent between bearings.
- The stated standard deviations and gross-error rate are correct. Calibration shows the module honest under these assumptions; it says nothing about errors that do not follow them.
- Known points are where their records say, within their stated uncertainty, and were identified correctly unless counted as gross errors.
- Earth curvature is handled by the geodesics; refraction and height differences are ignored, which matters only for elevation angles (not used here).

## Inputs

Observations of kind `position` (known points: `point_id`, `lat_deg`, `lon_deg`; `units` is `metre`, the unit of the horizontal uncertainty) and `bearing` (`point_id`, `azimuth_deg`; `units` is `degree`; frame `true_north` or `image_axes`), and parameters `mode`, `outlier_probability` and optionally `heading_step_deg`. Inputs are checked first; problems are reported as coded errors (which stop the module) and warnings (danger circle, no gross-error model, too few bearings to identify gross errors, unused points).

## Outputs

A log-likelihood field on a stated grid, with the module name, version and parameters, and a SHA-256 digest over the grid description, parameters and the values as little-endian doubles. The interface shows the posterior under a uniform prior, the 50 and 95 per cent regions and the most likely cell.

## Uncertainty treatment

Uncertainty is carried as a full likelihood surface, not a point and an ellipse, so curved and multi-modal regions (for example near the danger circle of a three-point resection) are kept. Credible regions are reported at stated levels; their honesty is tested by calibration.

## Known failure modes

- Misidentified landmarks at a higher rate than stated make regions too small.
- With three image-axes bearings the location is undefined on or near the circle through the three points; the module warns.
- With two bearings a gross error cannot be distinguished from a different location; the module warns.
- Very small bearing uncertainties need a grid fine enough to resolve the region; a coarse grid makes regions look larger (conservative) and can misplace the most likely cell by up to half a cell.
- Correlated errors (for example a compass with a constant offset) are not modelled; an unknown common offset should be entered as image-axes bearings.

## Validation evidence

T-GEO-001 to T-GEO-003: frames, decimal boundaries, geodesic round trips, agreement between GeographicLib and PROJ, and the local frame. T-SIM-001 and T-SIM-002: scenarios reproducible byte for byte, truth hidden from the public view, simulated observations valid records, noise-free bearings equal to geodesic azimuths, gross errors at the stated rate. T-MOD-001 and T-MOD-002: coded input checks, likelihood peaking at the truth for noise-free data in every mode, heading invariance of image-axes bearings, resistance to a gross error, widening with point uncertainty. T-MOD-003 (the Phase 3 exit gate): over seeded scenarios the 50 and 95 per cent regions contain the truth within three binomial standard errors of their levels, and the truth's credible levels pass a Kolmogorov-Smirnov test against the uniform distribution at 1 per cent, for resection, intersection, gross errors, uncertain points and image-axes bearings. T-MOD-004: digests are deterministic and change with grid and parameters. Larger runs (400 scenarios per configuration, 200 for image-axes bearings, seeds from 1000) are recorded in `docs/validation/m1_calibration.json` by `scripts/calibrate_m1.py`.

## Change history

- 2026-12-05: Created with Phase 3 (version 0.5.0).
- 2026-12-05: 1.1.0 (version 0.7.0): exact heading integration for normal relative bearings. Measured image bearings have standard deviations near 0.1 degree, for which the heading grid needed some 10 000 steps; the exact form agrees with a fine grid to 1e-12 in log-likelihood and is several hundred times faster.
