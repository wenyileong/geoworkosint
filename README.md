# geoworkosint

An evidence-grade workbench for open-source geolocation and chronolocation, built around one principle: every location estimate must be traceable, reproducible and open to challenge.

The full design is in [`docs/build-plan.md`](docs/build-plan.md). Development and validation use synthetic data only; no real case or dataset is used.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | Specification and governance: schemas, requirements traceability, licence policy, threat model, method cards | Complete (0.1.0) |
| 1 | Evidence vault, audit ledger, standalone verifier | Next |
| 2 to 10 | Metadata extraction, geometry, inference, media, acoustic, Doppler, reporting, hardening, external validation | Planned |

## Repository layout

```
compliance/                  requirements traceability, licence register, threat model, method cards
docs/build-plan.md           detailed build plan
src/geoworkosint/schemas/    JSON Schemas (draft 2020-12) and examples
src/geoworkosint/            application code
tests/                       test suite (each test declares the requirement tests it covers)
```

## Getting started

Python 3.11 or later.

```
python -m pip install -e ".[test]"
python -m pytest
python -m geoworkosint.compliance .
```

The compliance checker must report zero errors before any commit. It cross-checks the requirements traceability matrix, the feature list, the threat model, the method cards, the licence register, `pyproject.toml`, the schemas and the test suite against each other.

## Design rules in brief

- Originals are never modified; everything is hashed and logged.
- No floating-point numbers in hashed records; decimals are strings.
- Metadata is a claim by a source, never a fact.
- Tampering is made detectable, never claimed to be impossible.
- No first-party cryptography, geodesy or file-format parsers. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Licence

No licence has been chosen yet. Until one is added, all rights are reserved by the author.

## Acknowledgements

Designed and directed by Wen Yi Leong. Code, tests and documentation were written with the assistance of Claude (Anthropic). All commits are made in the author's name.
