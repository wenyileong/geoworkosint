# Method card: M2 Solar (shadows and the Sun's position)

## Purpose

Turns measured shadows (their direction and their length relative to the height of what casts them) and a stated capture time into a likelihood over candidate locations; at a chosen location it also gives a distribution over the capture time (chronolocation). It does not say who took the picture or when it was published, and a single shadow constrains a location only to a long band, not a point.

## Method version

1.0.0 (Phase 5, version 0.7.0).

## Model

1. **Sun position.** Skyfield computes the Sun's apparent geocentric direction (JPL DE421 ephemeris, with aberration and light deflection), shipped by `skyfield-data` so that nothing is downloaded. For many candidate locations at once the direction is rotated into each location's horizon frame with Skyfield's own rotation; topocentric parallax (under 9 arcseconds) is ignored. Standard refraction for 10 °C and 1010 hPa is added to the altitude.
2. **Shadow geometry.** A vertical object on level ground casts its shadow away from the Sun: the shadow azimuth is the Sun's azimuth plus 180 degrees, and the shadow-to-height ratio is 1 / tan(elevation). Shadows are impossible with the Sun below 0.5 degrees.
3. **Capture time.** A time of kind `event_time` in UTC or with a known offset, with a normal or uniform uncertainty, is integrated out on a grid whose step keeps the Sun's movement between steps well under the measurement uncertainties (at most 4001 steps). An unknown time zone is refused: it must be settled first.
4. **Errors.** Azimuth residuals are normal (wrapped), ratio residuals normal; each measurement is mixed with a uniform density at the stated `outlier_probability`.
5. **Likelihood.** For each cell, the log of the time average of the product of the measurement densities.
6. **Simulation.** A hidden place and instant with the Sun 15 to 70 degrees high; shadow measurements and a reported time drawn with the stated noise.

## Assumptions

- Objects are vertical and the ground is level along the shadow; a slope or lean biases the ratio and the direction.
- The image's direction of north (for an overhead image) or the reference length (for the ratio) is known within its stated uncertainty.
- The stated time and its uncertainty are right, including the time zone.
- The Sun is the light source (not a street light or a reflection).

## Inputs

Observations `event_time` (exactly one), `shadow_azimuth` and `shadow_length` per object (frames, units and uncertainty as in the module notes), and the parameter `outlier_probability`. Coded input checks report missing or duplicate times, unknown offsets, unsupported frames, non-numbers, out-of-range uncertainties and measurements that constrain only one direction (warnings).

## Outputs

A log-likelihood field with its digest, the module name, version and parameters; `time_profile` gives the probability over the time grid at one location.

## Uncertainty treatment

Measurement uncertainties are given by the measuring tools (pixel uncertainty propagated through the pinhole model, or the north direction and reference length uncertainties). Time uncertainty is integrated, not fixed at its central value. Regions are credible regions of the full posterior.

## Known failure modes

- A single shadow measured at one time gives a band of possible places that can span many hundreds of kilometres; it is informative only combined with other constraints.
- Near noon in the tropics the azimuth changes quickly and the length little; near sunset the reverse.
- Sloping ground, leaning objects and wrong reference heights bias results beyond their stated uncertainty.
- A wrong time zone shifts the result by about 15 degrees of longitude per hour.

## Validation evidence

T-SUN-001: Sun positions against reference values and the vectorised rotation against Skyfield's own topocentric computation. T-MOD-006: coded input checks, a noise-free likelihood peaking at the truth, time profiles and outliers. T-CAL-002: over seeded scenarios the 50 and 95 per cent regions contain the truth within three binomial standard errors and the credible levels pass a Kolmogorov-Smirnov test at 1 per cent. Larger runs (200 default scenarios, 100 with a one-hour time window, 100 with two objects and gross errors) are in `docs/validation/phase5_calibration.json` from `scripts/calibrate_phase5.py`. T-EXIT-001: M2 in the end-to-end synthetic case.

## Change history

- 2026-12-05: Created with Phase 5 (version 0.7.0).
