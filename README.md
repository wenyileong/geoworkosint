# geoworkosint

An evidence-grade workbench for open-source geolocation and chronolocation, built around one principle: every location estimate must be traceable, reproducible and open to challenge.

The full design is in [`docs/build-plan.md`](docs/build-plan.md). Development and validation use synthetic data only; no real case or dataset is used.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | Specification and governance: schemas, requirements traceability, licence policy, threat model, method cards | Complete (0.1.0) |
| 1 | Evidence vault, audit ledger, standalone verifier | Complete (0.2.0) |
| 1+ | File management: inventory, moving and copying cases and objects safely | Complete (0.3.0) |
| 2 | Acquisition and metadata extraction | Complete (0.4.0) |
| 3 | Simulator and geometry core | Next |
| 4 to 10 | inference, media, acoustic, Doppler, reporting, hardening, external validation | Planned |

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

## Using the ledger (Phase 1)

```python
from geoworkosint.case import Case
from geoworkosint.keys import Signer

signer = Signer.generate("u_investigator")
signer.save("investigator-key.pem", "a long passphrase")   # keep outside the case folder

case = Case.create("cases/example", "Example case", signer, "Investigator name")
event = case.ingest("photo.jpg", justification="Received from source")
sha = event["outputs"][0]["sha256"]
data = case.read_for_analysis(sha, "measure shadow")       # hash re-checked, access logged
case.anchor(RFC3161Provider("https://your-tsa.example"))   # from geoworkosint.anchor
```

Verify a case independently (exit status 0 pass, 2 warnings, 1 failure):

```
python -m geoworkosint_verifier cases/example --tsa-root tsa-root.pem --witness 120:<root>
```

## Managing files (inventory and transfers)

```python
from geoworkosint.inventory import build_inventory, write_csv, locate
from geoworkosint.custody import transfer_case, export_bundle, import_bundle, transfer_objects

write_csv(build_inventory("cases/example"), "inventory.csv")       # what is held and how it was used
locate("cases/example", "D:/Downloads/some-file.jpg")               # is this file (by content) in the case?

transfer_case(case, "E:/cases/example", mode="handoff")            # move custody to another folder
transfer_case(case, "F:/disclosure/example", mode="copy")          # read-only copy
export_bundle(case, "example.gwbundle", mode="handoff")             # to another device ...
import_bundle("example.gwbundle", "C:/cases/example", receiver=me)  # ... and receive it there
```

Never copy a case folder by hand while you keep working in the original: two live copies fork the record. Use a handoff (move) or a copy (read-only).

## Extracting metadata (Phase 2)

Install the optional tools you want to use: ExifTool, MediaInfo and FFmpeg (separate programs), `pip install -e ".[extract]"` for pikepdf, c2pa-python and warcio, and optionally yt-dlp, gallery-dl and a local Apache Tika server.

```python
from geoworkosint.extract.runner import extract
from geoworkosint.extract.adapters.exiftool import ExifToolAdapter
from geoworkosint.extract.adapters.mediainfo import MediaInfoAdapter
from geoworkosint.extract.adapters.ffprobe import FFprobeAdapter
from geoworkosint.extract.checks import consistency_report
from geoworkosint.acquire import capture_web, download_platform

for adapter in (ExifToolAdapter(), MediaInfoAdapter(), FFprobeAdapter()):
    extract(case, sha, adapter)                 # raw output, run record and assertions, all logged
report = consistency_report(case, sha)          # flags where the tools disagree

capture_web(case, "https://example.org/page")   # WARC of the full HTTP exchange
download_platform(case, url, "yt-dlp")          # media plus platform metadata as claims
```

Metadata is recorded as claims by a source, never as fact.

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
