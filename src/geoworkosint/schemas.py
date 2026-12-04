"""Loading and validating geoworkosint JSON Schemas.

All schemas are resolved from the package directory through a local registry,
so validation never fetches anything from the network.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource

SCHEMA_DIR = Path(__file__).parent / "schemas"
EXAMPLES_DIR = SCHEMA_DIR / "examples"

#: Record types that have a schema file ``<name>.schema.json``.
SCHEMA_NAMES = (
    "ledger-event",
    "evidence-item",
    "derivative",
    "extraction-run",
    "metadata-assertion",
    "observation",
    "constraint",
    "model-run",
    "claim",
    "review",
)


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def registry() -> Registry:
    """A registry holding every schema file, keyed by its ``$id``."""
    resources = []
    for path in sorted(SCHEMA_DIR.glob("*.schema.json")):
        contents = _load_json(path)
        resources.append((contents["$id"], Resource.from_contents(contents)))
    return Registry().with_resources(resources)


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict[str, Any]:
    if name not in SCHEMA_NAMES and name != "common":
        raise KeyError(f"unknown schema {name!r}")
    return _load_json(SCHEMA_DIR / f"{name}.schema.json")


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(name), registry=registry())


def errors(name: str, instance: Any) -> list[ValidationError]:
    """All validation errors for ``instance`` against schema ``name``."""
    return sorted(validator(name).iter_errors(instance), key=lambda e: list(e.absolute_path))


def validate(name: str, instance: Any) -> None:
    """Raise ``jsonschema.ValidationError`` if ``instance`` is invalid."""
    errs = errors(name, instance)
    if errs:
        raise errs[0]


def schema_for_example(example_name: str) -> str:
    """Map an example file stem such as ``ledger-event-ingest`` to its schema name."""
    matches = [n for n in SCHEMA_NAMES if example_name == n or example_name.startswith(n + "-")]
    if not matches:
        raise KeyError(f"no schema for example {example_name!r}")
    return max(matches, key=len)
