# Method card: M0 Metadata (promoted positions that may be forged)

## Purpose

Lets a position read from embedded or platform metadata (for example a GPS tag) inform a location without letting it decide one. The tag is treated as either genuine, with measurement error, or forged, in which case it says nothing about the true location. It does not establish whether a tag is genuine; it states how much the result depends on assuming so, and the diagnostics estimate the chance of forgery given the other evidence.

## Method version

1.0.0 (Phase 4, version 0.6.0).

## Model

1. **Promotion.** An extracted metadata assertion becomes a `promoted_metadata` observation only when an investigator states its horizontal uncertainty (metres) and a tamper probability tau strictly between 0 and 1.
2. **Genuine component.** The true location is within an isotropic normal distribution of the stated standard deviation around the tagged position, applied to the geodesic distance: density exp(-d^2 / 2 sigma^2) / (2 pi sigma^2) per square metre.
3. **Forged component.** A forged tag is placed anywhere in the analysis region with equal probability: density 1 / A, where A is the area of the region (recorded as `tamper_region_area_m2`).
4. **Likelihood.** log((1 - tau) genuine + tau / A), summed over tags (tags are treated as independent).
5. **Simulation.** `simulate()` draws a forged position uniformly over the scenario's square region with probability tau, otherwise the truth plus normal error; `force` fixes the draw for tests.

## Assumptions

- A forger places the tag without regard to the true location (uniform over the region). A forger who knows the true location and places the tag nearby is indistinguishable from a genuine tag; that case is not a threat to accuracy.
- The stated standard deviation covers GPS error, rounding and datum differences.
- Different tags on the same item are independent; tags copied from one another should be entered once.

## Inputs

Observations of kind `promoted_metadata` with `lat_deg`, `lon_deg` (WGS84), `units` `metre`, a normal uncertainty of at most 50 km and `tamper_probability`. Errors and warnings are coded (`tamper_missing`, `tamper_range`, `tamper_low` below 1 per cent, `sigma_range_m`).

## Outputs

A log-likelihood field on the engine's cells with the module version and the forgery area, combined with other constraints by the inference engine.

## Uncertainty treatment

The tamper probability bounds the tag's influence: however precise the tag, at most (1 - tau) of the evidence can rest on it. Diagnostics report the posterior forgery probability given the other constraints and the result under tau of 0.01, 0.1 and 0.5.

## Known failure modes

- A stated tamper probability far too low lets a forged tag dominate; the module warns below 1 per cent and the forgery check still flags a tag the other evidence contradicts.
- With no other constraint the forgery probability cannot be checked.
- A forgery placed by chance close to the truth is not flagged (correctly, since it does no harm).

## Validation evidence

T-MOD-005: input checks, the mixture's floor equal to tau / A, forgeries drawn at the stated rate, and records valid against the observation schema. T-INFER-004: forged tags flagged and genuine tags not, at tamper probabilities 0.05 and 0.3. T-CAL-001: M0 with M1 calibrated on the adaptive grid. Larger runs are recorded in `docs/validation/infer_calibration.json` by `scripts/calibrate_infer.py`.

## Change history

- 2026-12-05: Created with Phase 4 (version 0.6.0).
