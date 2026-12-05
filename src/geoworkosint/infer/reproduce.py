"""Reproducing a recorded model run from the case alone (INFER-08).

The posterior record holds the cell layout; the constraint and observation records hold every module's
name, version, parameters and observations; the prior record names the layers it was built from. This
module rebuilds all of these from the case's own objects, evaluates the likelihoods again on the recorded
cells, and compares the posterior and credible-region hashes with those recorded. It is the check behind
the summary's line "re-running the same constraints with this engine version gives the same hashes".

A run made with another module or engine version is reported as such rather than as a mismatch: the
comparison is only meaningful with the same code.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

from ..geo import GeoPoint
from ..inventory import load_events
from .fusion import ENGINE_VERSION, Constraint, UniformPrior, fuse
from .grid import CellSet
from .record import LEVELS, RecordError, posterior_bytes, region_bytes

RECORD_FIELDS = ("kind", "value", "units", "uncertainty", "reference_frame")


def _blobs(case, model_run_sha256: str) -> tuple[dict, dict]:
    events = load_events(case.case_dir)
    ev = next((e for e in events if any(o["sha256"] == model_run_sha256 and o["role"] == "model_run" for o in e.get("outputs") or [])), None)
    if ev is None:
        raise RecordError("no model run with that hash in this case")
    roles = {o["role"]: o["sha256"] for o in ev["outputs"]}
    return ev, roles


def _module(case, name: str, params: dict):
    from ..modules import MODULES
    from ..modules.m3_terrain import TerrainModule
    if name not in MODULES:
        raise RecordError(f"module {name} is not known to this version")
    if name == TerrainModule.name:
        return TerrainModule.from_case(case, params)
    return MODULES[name]()


def _prior(case, rec: dict):
    """A prior from its record: uniform, a product, or one built from a reference layer or raster."""
    from ..geodata.priors import DistancePrior, MaskPrior, RasterPrior
    name, p = rec.get("name"), rec.get("params") or {}
    if name == "product":
        return [x for part in p.get("components", []) for x in _prior(case, part)]
    if name == UniformPrior.name:
        return [UniformPrior()]
    if name in (MaskPrior.name, DistancePrior.name):
        layer = json.loads(case.read_for_analysis(p["layer_sha256"], "reproducing a model run"))
        if name == MaskPrior.name:
            return [MaskPrior(layer, p["layer_sha256"], leak=p["leak"], invert=bool(p.get("invert")))]
        return [DistancePrior(layer, p["layer_sha256"], scale_m=p["scale_m"], floor=p["floor"])]
    if name == RasterPrior.name:
        data = case.read_for_analysis(p["raster_sha256"], "reproducing a model run")
        return [RasterPrior(data, "raster.tif", p["raster_sha256"], power=p["power"], floor=p["floor"])]
    raise RecordError(f"prior {name} cannot be rebuilt")


def reproduce_model_run(case, model_run_sha256: str) -> dict:
    """Evaluate a recorded model run again; ``outcome`` is ``identical``, ``different`` or ``version_differs``."""
    ev, roles = _blobs(case, model_run_sha256)
    read = lambda role: case.read_for_analysis(roles[role], "reproducing a model run")    # noqa: E731
    run = json.loads(read("model_run"))
    cons = json.loads(read("constraint_set"))
    obs = {o["id"]: o for o in json.loads(read("observation_set"))}
    layout = json.loads(read("posterior"))
    from ..modules import MODULES
    versions = {c["module"]: (c["module_version"], MODULES[c["module"]].version if c["module"] in MODULES else None) for c in cons}
    if run["engine_version"] != ENGINE_VERSION or any(a != b for a, b in versions.values()):
        return {"outcome": "version_differs", "engine": [run["engine_version"], ENGINE_VERSION], "modules": versions}
    g = layout["grid"]
    cells = CellSet(GeoPoint(float(g["centre"]["lat_deg"]), float(g["centre"]["lon_deg"])), float(g["half_width_m"]), int(g["base_cells"]),
                    np.asarray(layout["level"], dtype=np.int64), np.asarray(layout["i"], dtype=np.int64), np.asarray(layout["j"], dtype=np.int64))
    if cells.layout_digest() != g["layout_sha256"]:
        raise RecordError("the recorded cell layout does not match its digest")
    constraints = []
    for c in cons:
        ob = []
        for oid in c["observations"]:
            o = obs[oid]
            part = {k: o[k] for k in RECORD_FIELDS}
            if o.get("tamper_probability") is not None:
                part["tamper_probability"] = o["tamper_probability"]
            ob.append(part)
        constraints.append(Constraint(_module(case, c["module"], c["params"]), ob, c["params"], c["module"]))
    post = fuse(cells, constraints, _prior(case, run["prior"]))
    sha = lambda b: hashlib.sha256(b).hexdigest()                                       # noqa: E731
    got = sha(posterior_bytes(post))
    regions = {f"{lv:g}": sha(region_bytes(post, lv)) for lv in LEVELS}
    recorded = {r["level"]: r["region_sha256"] for r in run["credible_regions"]}
    same = got == run["posterior_sha256"] and regions == recorded
    return {"outcome": "identical" if same else "different", "posterior_sha256": got, "recorded_posterior_sha256": run["posterior_sha256"],
            "regions": regions, "recorded_regions": recorded, "modules": versions, "event_id": ev["event_id"]}
