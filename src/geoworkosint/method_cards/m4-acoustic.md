# Method card: M4 Acoustic (arrival-time differences and flash-to-bang)

## Purpose

Turns the times at which the sound of one or more events reaches several recorders, the offsets between the recorders' clocks, an air temperature and (optionally) delays between seeing and hearing an event into a likelihood over the place the sound came from. It says nothing about what made the sound, and it does not detect echoes or mistaken event matching on its own.

## Method version

1.0.0 (Phase 6, version 0.8.0).

## Model

1. **Speed of sound.** v = 331.3 sqrt(1 + T / 273.15) m/s in dry, still air. The temperature is a stated observation with its uncertainty (15 +/- 10 C with a warning if none is given), integrated out by 7-point Gauss-Hermite quadrature.
2. **Readings.** An onset at recorder s of event k, read on clock c: t0_k + d(x, s) / v - o_c, with t0_k the unknown emission time and o_c the unknown offset of clock c from the reference clock. A synchronisation between clocks a and b: o_a - o_b, plus (d(r, b) - d(r, a)) / v when the common sound came from a known place r. A flash-to-bang delay: d(x, s) / v (light's travel time neglected).
3. **Nuisances.** Emission times and clock offsets have a broad normal prior (1000 s) centred on their least-squares values from the readings alone; recorder positions their stated normal errors, entering through the distance derivatives. The model is linear Gaussian in all of them, and they are integrated out exactly (information form, Cholesky factorisation) at every cell and temperature node.
4. **Cell averaging.** The source's place within a cell is a further nuisance, uniform over the cell (side / sqrt(12) per axis, linearised), so that coarse cells carry their average likelihood rather than their centre value and narrow peaks are not missed before refinement.
5. **Gross errors.** With outlier_probability e, at most one timing reading (onset, synchronisation or delay) is wrong, uniform over outlier_range_s; the mixture over "none" and "reading i" is computed by rank-one updates. `outlier_weights` gives, at a place, the probability that each reading is the wrong one.
6. **Simulation.** A hidden source, recorders 300 m to 2.5 km away on clocks up to 30 s apart, a hidden temperature, readings with the stated noise, at most one gross reading, and optionally an injected synchronisation error.

## Assumptions

- Sound travels in straight lines at one speed: no wind, temperature gradients, humidity effect, obstruction or echo. A 5 m/s wind changes travel times by about 1.5 per cent; its effect must be covered by the stated uncertainties.
- The source and recorders are at about the same height (distances are horizontal).
- The same event is matched across recordings (event names are the investigator's).
- A recording's sound and pictures share one clock as the file states (see the media card); clocks do not drift over the span used.

## Inputs

Observations `position` (recorders), `acoustic_onset`, `clock_offset`, `air_temperature`, `flash_to_bang`; parameters `outlier_probability`, `outlier_range_s`, `nuisance_sigma_s`, `reference_clock`. Coded checks: unknown or duplicate recorders, onsets not on a media clock, duplicate onsets, invalid offsets or temperatures, too few time differences, unlinked clocks (warning), an unknown reference clock, out-of-range parameters.

## Outputs

A log-likelihood field with its digest and parameters; gross-reading probabilities at a place.

## Uncertainty treatment

Onset uncertainty is the investigator's (or the proposal's, at least 1 ms); synchronisation uncertainty comes from the scatter of offsets across parts of the window. Temperature, clock offsets, emission times and recorder positions are integrated out rather than fixed.

## Known failure modes

- Mismatched events (the first shot at one recorder taken for the second at another) give a confident wrong answer; check event matching by ear.
- Echoes from buildings or hillsides arrive later and may be marked instead of the direct sound.
- With only as many recorders as the geometry needs, one wrong synchronisation can be explained in more than one way; regions then split into several parts, which should be read as such.
- Two or more gross readings are outside the model.
- Recorders nearly in a line give elongated regions along the line's perpendicular.

## Validation evidence

T-MOD-008: speed of sound, input checks, records valid against the schema, noise-free readings peaking at the source (with and without a known synchronisation source), flash-to-bang alone giving a ring, a wrong synchronisation set aside, rank-one updates against direct computation. T-CAL-004: seeded scenarios (default; an injected 0.2 s synchronisation error; three recorders with a known synchronisation source and two flash-to-bang delays) within three binomial standard errors and a Kolmogorov-Smirnov test at 1 per cent. Larger runs in `docs/validation/phase6_calibration.json`. T-EXIT-002: synthetic multi-video case with and without an injected synchronisation error.

## Change history

- 2026-12-05: Created with Phase 6 (version 0.8.0).
