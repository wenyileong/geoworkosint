# Method card: Inference engine (adaptive grid, fusion, regions, diagnostics)

## Purpose

Combines the likelihoods of analysis modules with an explicit prior into a posterior over location, reports credible regions and diagnostics, and records the run so it can be checked and repeated. It does not judge which source is right when they disagree: it flags the disagreement for a reviewer.

## Method version

1.0.0 (Phase 4, version 0.6.0).

## Model

1. **Region and grid.** A square region (half-width up to 100 km) in a local east-north frame tangent to WGS84 at its centre is covered by square cells. In rounds, the cells holding 99.9 per cent of the posterior, and their eight neighbours, are split into four; refinement stops when at least 400 cells hold that probability, after eight rounds, or at a stated finest size. Cell areas are those of the tangent plane (within 0.1 per cent of the ellipsoid over 100 km).
2. **Fusion.** Log posterior density = sum of log prior densities + sum of module log-likelihoods. Priors are objects with a name and parameters; with several, the record names a product of components. The uniform prior over the region is explicit (`uniform_region`).
3. **Probabilities.** A cell's probability is its density times its area, normalised over the region.
4. **Credible regions.** The region at level L is the set of cells of highest density holding at least L of the probability (ranking by density, not by cell probability, gives the smallest area on unequal cells). The most likely cell is a summary only.
5. **Diagnostics.** Leave-one-out overlap (Bhattacharyya coefficient) and shift of the most likely cell; conflict when one constraint and the rest overlap below 0.01 and neither holds 5 per cent of its probability inside the other's 99 per cent region; posterior forgery probability of each metadata tag given the other constraints (flag above 0.9); M1 bearings with residuals above four standard deviations at the most likely cell (after removing the heading for image-axes bearings); uncertainties halved and doubled; tamper probabilities of 0.01, 0.1 and 0.5. All on the run's final cells.
6. **Records.** One `derive` event per run, with the source objects and every reference layer used as inputs, and as outputs the observation records, constraint records, the posterior (cells and probabilities as decimal strings), one object per credible region, the diagnostics and the model-run record naming the posterior and regions by SHA-256. Records are validated against their schemas first.

## Assumptions

- Constraints are conditionally independent given the location.
- The region contains the true location; probability outside it is not represented. Region size is the analyst's choice and is recorded.
- Refinement driven by the posterior can miss a very narrow, isolated peak between the centres of coarse cells; the base grid should be fine enough for the narrowest constraint expected (calibration tests show the defaults adequate for the simulated scenarios).

## Inputs

Constraints (a module, its observations and parameters), priors, and the region's centre and half-width.

## Outputs

A posterior on cells with its digest, 50 and 95 per cent regions with areas and digests, diagnostics, and, when recorded, the objects and event described above.

## Uncertainty treatment

Uncertainty is the posterior itself; regions are reported at stated levels and their coverage is tested by calibration. Diagnostics show the result's dependence on each source and on stated uncertainties.

## Known failure modes

- Regions near the edge of the analysis region are truncated by it.
- A global first stage is not provided in Phase 4; analyses are regional.
- Diagnostics are computed on the final cells; a variant whose probability lies mostly in coarse cells is described coarsely.
- Overlap thresholds are conventions; a moderate disagreement can stay below the conflict flag while still deserving review.

## Validation evidence

T-INFER-001: cells tile the region, splitting preserves area and lookup, refinement concentrates cells where the probability is. T-INFER-002: fusion is the sum of logs with named priors recorded. T-INFER-003: regions rank by density and choose dense small cells before larger probable ones. T-INFER-004: forged metadata and a deliberate gross bearing are flagged, genuine inputs are not; leave-one-out and sensitivity are reported. T-INFER-005: runs are deterministic and digests sensitive. T-CAL-001 (exit gate): combined M0 and M1 regions contain the truth at their stated rates with uniform credible levels. T-RUN-001: runs recorded and traced to their reference layers. Larger runs: `docs/validation/infer_calibration.json`.

## Change history

- 2026-12-05: Created with Phase 4 (version 0.6.0).
- 2026-12-05 (version 0.7.0): a conflict now also needs each side to hold less than 5 per cent of its probability inside the other's 99 per cent region. A broad solar constraint was flagged against a sharp fix it contained, because the overlap of a vague and a precise distribution is small even when they agree. Each conflict row reports both shares.
