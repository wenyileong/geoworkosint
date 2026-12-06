# Method card: M5 Doppler (satellite-received frequencies and FDOA)

## Purpose

Turns the frequencies at which a satellite received a ground transmitter's carrier over a pass (Doppler), and frequency differences between two satellites receiving the same signal (FDOA), into a likelihood over the transmitter's place. It does not identify the transmitter, and it does not establish that the readings are of the signal claimed.

## Method version

1.0.0 (Phase 7, version 0.9.0).

## Model

1. **Ephemeris.** Satellite positions and velocities come from two-line elements (TLE) through Skyfield's SGP4 propagator (`sgp4`), in ITRS (Earth-fixed), with the transmitter at rest in that frame (`geo.orbit`). Range and range rate agree with Skyfield's own topocentric computation to 1e-6 m/s.
2. **Received frequency.** f0 + d + b (t - tm) - (f0 / c) rr(x, t + tau): nominal frequency f0, the transmitter oscillator's offset d and drift b, the range rate rr, and the satellite's along-track timing error tau.
3. **Frequency difference.** -(f0 / c) (rr_a - rr_b); the oscillator cancels.
4. **Nuisances.** Offset (normal, width `offset_sigma_hz`, default 10 kHz), drift (normal, width `drift_sigma_hz_per_s`, off by default), each satellite's timing error (normal, width the uncertainty stated with its elements, entering through the range acceleration) and the place within the cell (as M4) are integrated out exactly at every cell; at most one gross reading is set aside (`outlier_probability`).
5. **Simulation.** Invented near-circular low orbits from `sgp4`'s own initialiser; a pass over a hidden transmitter; hidden offset, drift and timing errors; readings every 10 s above 10 degrees; optionally a second satellite trailing in the same orbit for FDOA.

## Assumptions

- **Ephemeris.** SGP4 from published elements is accurate to about a kilometre near the elements' epoch and degrades by kilometres per day after it. That error is modelled only as an along-track timing error of the stated size; cross-track and radial errors are not modelled and must be small against the result. Record the elements' epoch and use the set closest to the readings.
- **Oscillator.** The transmitter's offset and (optionally) linear drift are unknowns; a drift that is not linear over the pass (temperature steps, frequency hopping, deliberate changes) is outside the model, as are receiver oscillator errors other than a shared offset.
- **Neglected effects** at 400 MHz for a low orbit: light travel time (under 0.1 Hz), the product of offset and Doppler shift (about 0.05 Hz for 2 kHz), relativistic shifts (tenths of a hertz, nearly constant, largely absorbed by the offset). Ionospheric refraction (worse at lower frequencies), multipath and frequency-measurement errors must be covered by the stated uncertainty.
- The transmitter is at the stated height above the ellipsoid (`emitter_height_m`, default 0).
- Mirror ambiguity: a single pass constrains the place to either side of the ground track; the Earth's rotation during the pass breaks the symmetry (the mirror fits far worse with readings to a few hertz), but short passes, passes near the poles or loose readings can leave two regions.

## Inputs

Observations `orbital_elements` (one per satellite), `frequency`, `frequency_difference`; parameters `nominal_frequency_hz` (required), `emitter_height_m`, `offset_sigma_hz`, `drift_sigma_hz_per_s`, `outlier_probability`, `outlier_range_hz`. Coded checks: malformed elements or checksums, elements missing or duplicated, unused satellites (warning), times not in UTC, invalid readings, too few readings beyond the oscillator's unknowns, short series (warning).

## Outputs

A log-likelihood field with its digest and parameters (including the satellites and the propagator).

## Uncertainty treatment

Frequency uncertainty is the investigator's; ephemeris and oscillator uncertainties are integrated rather than fixed.

## Known failure modes

- Old elements (days from epoch) with a small stated timing error give confident wrong places.
- A drifting or hopping oscillator modelled as constant biases the place along the track.
- Readings of another signal on a nearby frequency.

## Validation evidence

T-ORBIT-001: invented elements valid and reproducible, range and range rate against Skyfield's topocentric rates at three places, ECEF from PROJ, bad elements refused. T-MOD-009: input checks, records valid, noise-free readings (Doppler and FDOA) peaking within 30 m, the offset integrated out, the mirror place fitting far worse, a gross reading set aside. T-CAL-005: seeded passes (default, FDOA, drift with 0.3 s timing error, gross readings) within three binomial standard errors and a Kolmogorov-Smirnov test at 1 per cent. Larger runs in `docs/validation/phase7_calibration.json`. T-INT-001: M5 fused with M0 to M4 on one invented place.

## Change history

- 2026-12-05: Created with Phase 7 (version 0.9.0).
