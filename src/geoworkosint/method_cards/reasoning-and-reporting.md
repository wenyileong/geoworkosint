# Method card: claims, review, reports and export bundles

## Purpose

Turn recorded analyses into findings that a reader can weigh and check: claims stated in the words of a fixed confidence scale, reviewed by a second person before they are final, reported with everything needed to reproduce them, and exported in a form that can be verified without this software. The method does not decide whether a claim is right; it records how it was reached, who agreed with it and what was set aside.

## Method version

Reasoning, review and reporting 1.0 (GeoWork OSINT 0.10.0). Record formats: `geoworkosint/claim/v1`, `geoworkosint/review/v1`, `geoworkosint/case-report/v1`, `geoworkosint/export-bundle/v1`; confidence scale `geoworkosint/confidence-scale/v1`.

## Model

A claim is an immutable record stored as a derivative of the model runs (and any reference layer) it rests on; each change is a new version superseding the last. Its confidence band is one of six words, each standing for a closed interval of probability with deliberate gaps between them, modelled on the Probability Yardstick of the UK Professional Head of Intelligence Assessment (check the current edition): remote chance 0 to 0.05; unlikely 0.10 to 0.35; realistic possibility 0.40 to 0.50; likely 0.55 to 0.75; highly likely 0.80 to 0.90; almost certain 0.95 to 1. This installation merges the yardstick's "highly unlikely" into "unlikely".

Where a claim has a computed basis, the probability is taken from the stored posterior: for a credible region it is the region's level by construction; for a reference layer it is the summed posterior probability of the cells whose centres lie inside the layer's areas. The band must contain that probability.

Review follows the four-eyes principle: a claim becomes final only by a version that cites an approving review of the previous version, signed by the key of a user other than the author and still in force. Challenges and answers are separate signed records.

The claims map is the subgraph of the ledger's derive events that leads to claims and reviews. The report and bundles are rendered from the ledger and vault by verified reads.

## Assumptions

- Each person holds their own key. If keys are shared, the four-eyes rule is defeated and attribution fails (TM-06).
- The model behind a run is adequate. A computed basis is exact for the stated model only; model error is not in the number.
- Centre-in-area membership is adequate at the grid's resolution. A layer whose features are small compared with the finest cell gives a coarse probability.
- The verbal scale is understood by readers as stated. The report prints the scale every time so the words are not read with their everyday meanings.

## Inputs

- Model runs recorded in the case (posterior, constraint set, observation set, diagnostics).
- Optional normalised reference layers (WGS 84 longitude and latitude) for a within-layer basis.
- Statements, bands, challenges and responses typed by people, each attributed to the signer of its event.

## Outputs

- Claim and review records (role `claim`, `review`), each in a signed derive event.
- The case report in Markdown and self-contained HTML (role `report`), citing as inputs every object it relies on.
- Export bundles: manifest with file hashes, the signed ledger, inclusion proofs of each supplied object's event against a checkpoint, keys, anchors, supplied objects, the report, method cards and a copy of the standalone verifier; by profile a disclosure schedule, a statement supporting a certificate under section 90A of the Evidence Act 1950 (Malaysia), or a tribunal index.
- An `object.export` event recording each bundle's manifest hash.

Uncertainty is expressed by the band word and, where computed, the probability behind it.

## Uncertainty treatment

The band is a coarsening of a probability, not an added uncertainty. A probability falling in a gap between bands has no word: the author must either restate the claim (for example a different credible region) or leave it without a computed basis and say that the band is a judgement. The report distinguishes computed bases from judgements.

## Known failure modes

- A claim without a computed basis carries only its author's judgement; review is then the only check.
- A reviewer can approve carelessly. The record shows who approved and what they challenged, not how hard they looked.
- A report reproduces each run only when written with reproduction on; the preview in the interface does not re-run models and says so.
- Records a run rests on may be removed after a claim is made (for example for data protection). The claim stands, the report says what was removed and when, and the run can no longer be reproduced.
- A standard bundle withholds objects the report does not rely on; their existence is visible in the ledger, but their content is not supplied. Use the disclosure profile where everything must be supplied.
- The section 90A statement is a draft drawn from the ledger. It is not the certificate, cannot attest to the computer's operation beyond what was recorded, and must be adopted by a responsible person; the tribunal index is generic and must be checked against the tribunal's own protocol.

## Validation evidence

- T-REASON-001: the scale's bands are ordered, non-overlapping, match the claim schema and leave gaps.
- T-REASON-002: bands that disagree with a computed basis are refused; the scale is recorded once; within-layer probabilities come from the posterior and the layer is an input of the claim.
- T-REASON-003: every node and edge of the claims map is a ledger object or event; tombstoned material is off the default map and marked on the full map.
- T-REVIEW-001: authors cannot review their own claims, finalising needs an approving review of the current version, rejections block, challenges and responses are kept.
- T-REVIEW-002: the standalone verifier fails a final claim without an independent approving review, and a review signed by someone other than the reviewer it names.
- T-REPORT-001: the report is deterministic, contains the scale, claims, reviews, map, appendix and disclosure note, has no scripts or remote resources, and records reproduction outcomes.
- T-EXPORT-001, T-EXPORT-002, T-EXPORT-003: bundles verify and every tested alteration is detected; the section 90A statement carries incidents, configuration changes and keys; the disclosure schedule lists tombstoned material, withdrawn claims and rejecting reviews.
- T-EXIT-003: a disclosure bundle verified by its own copy of the verifier in a separate interpreter in which GeoWork OSINT cannot be imported; the CI clean-machine job repeats this on Windows with only `cryptography` installed.

## Change history

- 2026-12-05: first version (Phase 8).
- 2026-12-06: claims, reviews and reports can no longer be removed; reports and bundles state which run records were removed, and when; bundle anchors can be checked against a supplied root (0.10.1).
