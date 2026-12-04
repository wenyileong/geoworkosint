# Changelog

## 0.1.0 (Phase 0: specification and governance)

- JSON Schemas (draft 2020-12) for ledger events, evidence items, derivatives, extraction runs, metadata assertions, observations, constraints, model runs, claims and reviews, with valid examples and 28 deliberately invalid mutation cases.
- Compliance artefacts: frameworks list, feature list, requirements traceability matrix, licence register with tier policy, threat model, method-card template and a worked method card for the audit ledger, clean-room log.
- `geoworkosint.compliance` checker that cross-validates all of the above against each other, against `pyproject.toml` and against the test suite.
- Findings while building Phase 0:
  - The checker found a schema bug: observation values used `oneOf` over "decimal string" and "string", so every decimal matched both branches and valid observations were rejected. Changed to `anyOf`.
  - The checker found that the append-only store feature (LEDGER-08) was not justified by any requirement; it now supports R-005.
