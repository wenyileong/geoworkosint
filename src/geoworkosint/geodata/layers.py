"""Reference layers: import, normalisation and use (GEODATA-01).

A reference layer is handled like evidence. ``import_layer`` ingests the original file into the case
vault, reads it in an isolated worker (``geodata/worker.py``), and stores the normalised layer as a
derivative whose ledger event records the source, licence, retrieval date and stated positional accuracy.
Those four are required: a map whose origin, terms and age are unknown should not shape a result.

Normalised vector layers are canonical JSON: WGS84 longitude and latitude as decimal strings (7 places),
the source coordinate system, the count of invalid geometries, and the features. Rasters keep the
original GeoTIFF in the vault (it is sampled, through the worker, when used) and store a description.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from geoworkosint_verifier.canonical import canonicalize

from .. import __version__
from ..extract.workers import run_isolated

WORKER = Path(__file__).resolve().parent / "worker.py"
FORMAT = "geoworkosint/reference-layer/v1"
VECTOR_SUFFIXES = (".geojson", ".json", ".gpkg", ".fgb", ".zip")
RASTER_SUFFIXES = (".tif", ".tiff")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class LayerError(ValueError):
    """A layer was refused. ``code`` is translated in the interface (``error.<code>``)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _library_versions() -> dict:
    from importlib.metadata import PackageNotFoundError, version
    out = {}
    for dist in ("pyogrio", "rasterio", "shapely", "pyproj"):
        try:
            out[dist] = version(dist)
        except PackageNotFoundError:
            out[dist] = None
    return out


def worker_tool(kind: str) -> dict:
    """The ``tool`` block for a worker run: the libraries' versions in place of a program hash."""
    versions = _library_versions()
    label = ";".join(f"{k}={v}" for k, v in versions.items() if v)
    return {"name": f"geoworkosint.geodata.worker.{kind}", "version": __version__,
            "binary_sha256": hashlib.sha256(WORKER.read_bytes()).hexdigest(), "args": [kind, label[:4000]]}


def kind_of(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in VECTOR_SUFFIXES:
        return "vector"
    if suffix in RASTER_SUFFIXES:
        return "raster"
    raise LayerError("format_unsupported", f"unsupported reference format {suffix or '(none)'}")


def run_worker(kind: str, data: bytes, name: str, extra: dict[str, bytes] | None = None) -> dict:
    res = run_isolated(lambda p: [sys.executable, "-I", str(WORKER), kind, p], data, name, extra_files=extra)
    try:
        doc = json.loads(res.stdout.decode("utf-8")) if res.stdout else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        doc = {}
    if res.outcome == "ok" and isinstance(doc, dict) and not doc:
        raise LayerError("layer_unreadable", "the reader's output could not be decoded")
    if res.outcome != "ok" or not isinstance(doc, dict) or "refused" in doc:
        reason = doc.get("refused") if isinstance(doc, dict) and doc.get("refused") else (res.stderr or b"").decode("utf-8", "replace")[-500:]
        raise LayerError("layer_unreadable", f"the reference file could not be read ({res.outcome}): {reason.strip()}")
    return doc


def _required(meta: dict) -> dict:
    out = {}
    for key in ("title", "source", "licence"):
        v = meta.get(key)
        if not isinstance(v, str) or not v.strip() or len(v) > 500:
            raise LayerError("metadata_missing", f"{key} is required (up to 500 characters)")
        out[key] = v.strip()
    when = meta.get("retrieved_on")
    if not isinstance(when, str) or not _DATE.match(when):
        raise LayerError("metadata_missing", "retrieved_on is required as YYYY-MM-DD")
    try:
        day = date.fromisoformat(when)
    except ValueError:
        raise LayerError("metadata_invalid", "retrieved_on is not a real date") from None
    if day > date.today():
        raise LayerError("metadata_invalid", "retrieved_on is in the future")
    out["retrieved_on"] = when
    try:
        acc = Decimal(str(meta.get("positional_accuracy_m")))
        if not acc.is_finite() or acc <= 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise LayerError("metadata_missing", "positional_accuracy_m is required as a positive number") from None
    out["positional_accuracy_m"] = format(acc.normalize(), "f")
    return out


def normalise(data: bytes, name: str, meta: dict) -> dict:
    """Read a reference file in the worker and build the normalised layer document (no case needed)."""
    required = _required(meta)
    kind = kind_of(name)
    doc = run_worker("vector" if kind == "vector" else "raster_info", data, name)
    src = doc.pop("source_crs")
    doc["source_crs"] = {"name": src["name"], "epsg": src["epsg"],
                         "wkt_sha256": hashlib.sha256(src["wkt"].encode("utf-8")).hexdigest()}
    layer = {"format": FORMAT, **required, "original_name": Path(name).name[:300],
             "original_sha256": hashlib.sha256(data).hexdigest(), **doc}
    canonicalize(layer)   # refuses floats or anything else that cannot be hashed reliably
    return layer


def import_layer(case, path: Path | str, meta: dict, justification: str = "") -> dict:
    """Ingest a reference file and store its normalised layer. Returns the layer and both hashes."""
    path = Path(path)
    data = path.read_bytes()
    layer = normalise(data, path.name, meta)     # read first: nothing enters the case if it cannot be read
    ingest = case.ingest(path, justification=justification or f"reference geodata: {layer['title']}")
    original = ingest["outputs"][0]["sha256"]
    params = {k: layer[k] for k in ("title", "source", "licence", "retrieved_on", "positional_accuracy_m")}
    params.update({"kind": layer["kind"], "source_crs_epsg": layer["source_crs"]["epsg"]})
    ev = case.derive_many([original], [(canonicalize(layer), "reference_layer")],
                          worker_tool("vector" if layer["kind"] == "vector" else "raster_info"), params=params,
                          justification=justification or "normalised reference layer")
    return {"layer": layer, "original_sha256": original, "layer_sha256": ev["outputs"][0]["sha256"]}


def load_layer(case, layer_sha256: str, purpose: str = "reference layer used in analysis") -> dict:
    """Read a normalised layer from the vault (the read is recorded as a view)."""
    data = case.read_for_analysis(layer_sha256, purpose)
    doc = json.loads(data)
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise LayerError("not_a_layer", "that object is not a normalised reference layer")
    return doc


def sample_raster(data: bytes, name: str, lonlat: list[tuple[float, float]]) -> list[float | None]:
    """Values of band 1 at WGS84 points (None where there is no data), read in the worker."""
    pts = json.dumps([[repr(float(a)), repr(float(b))] for a, b in lonlat]).replace('"', "")
    doc = run_worker("raster_sample", data, name, {"points.json": pts.encode("ascii")})
    return [None if v is None else float(v) for v in doc["values"]]


def describe(layer: dict) -> dict[str, Any]:
    """A short description (no features) for lists and records."""
    return {k: v for k, v in layer.items() if k != "features"}
