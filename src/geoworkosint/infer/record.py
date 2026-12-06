"""Recording a model run in a case: one ledger event, every input and output traceable (INFER-06).

The event's inputs are the objects the run depends on: the evidence or scenario the observations came
from, and every reference layer used as a prior or for landmarks. Its outputs are the observation
records, the constraint records, the posterior (cells and probabilities), one object per credible region,
the diagnostics and the model-run record, which names the others by hash. All records are validated
against their schemas before anything is written.
"""

from __future__ import annotations

import uuid

import numpy as np

from geoworkosint_verifier.canonical import canonicalize

from ..case import new_event_id
from ..geo import decimal_str
from ..schemas import errors
from .fusion import ENGINE_VERSION, Posterior
from .regions import LEVELS, credible_region, summarise

POSTERIOR_FORMAT = "geoworkosint/posterior/v1"
REGION_FORMAT = "geoworkosint/credible-region/v1"


class RecordError(ValueError):
    pass


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _check(schema: str, record: dict) -> None:
    errs = errors(schema, record)
    if errs:
        raise RecordError(f"{schema} record invalid: " + "; ".join(e.message for e in errs[:5]))


def posterior_bytes(post: Posterior) -> bytes:
    """Cells and probabilities as canonical JSON (probabilities as decimal strings, 17 significant digits)."""
    c = post.cells
    probs = post.probabilities
    return canonicalize({"format": POSTERIOR_FORMAT, "grid": c.describe(),
                         "level": c.level.tolist(), "i": c.i.tolist(), "j": c.j.tolist(),
                         "probability": [_prob(float(x)) for x in probs]})


def _prob(x: float) -> str:
    """A probability as a plain decimal string with 15 significant digits; below 1e-30 written as 0."""
    if x < 1e-30:
        return "0"
    from decimal import Decimal
    d = Decimal(format(x, ".15g"))
    text = format(d, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def region_bytes(post: Posterior, level: float) -> bytes:
    mask = credible_region(post, level)
    return canonicalize({"format": REGION_FORMAT, "level": f"{level:g}", "layout_sha256": post.cells.layout_digest(),
                         "cells": np.flatnonzero(mask).tolist(),
                         "area_m2": decimal_str(float(post.cells.area_m2[mask].sum()), 0)})


def record_model_run(case, post: Posterior, *, parents: list[str], diagnostics: dict | None = None, seed: int = 0,
                     justification: str = "") -> dict:
    if not parents:
        raise RecordError("a model run must name the objects its observations come from")
    parents = list(parents)
    for prior in post.priors:          # every layer a prior was built from is an input of the run
        for attr in ("layer_sha256", "sha"):
            sha_ = getattr(prior, attr, None)
            if isinstance(sha_, str) and sha_ not in parents:
                parents.append(sha_)
    for c in post.constraints:         # and every layer landmarks were taken from
        for o in c.observations:
            sha_ = (o.get("value") or {}).get("layer_sha256")
            if isinstance(sha_, str) and sha_ not in parents:
                parents.append(sha_)
    event_id = new_event_id()
    operator = case.signer.user_id
    obs_records, con_records = [], []
    for c in post.constraints:
        ids = []
        for o in c.observations:
            rec = {"id": _id("obs"), "case_id": case.case_id, "created_event_id": event_id, "supersedes": None,
                   "kind": o["kind"], "value": o["value"], "units": o["units"], "uncertainty": o["uncertainty"],
                   "reference_frame": o["reference_frame"], "derived_from": list(parents), "operator": operator,
                   "tamper_probability": o.get("tamper_probability")}
            _check("observation", rec)
            obs_records.append(rec)
            ids.append(rec["id"])
        con = {"id": _id("con"), "case_id": case.case_id, "created_event_id": event_id, "supersedes": None,
               "module": c.module.name, "module_version": c.module.version, "observations": ids, "params": c.params}
        _check("constraint", con)
        con_records.append(con)
    post_blob = posterior_bytes(post)
    region_blobs = {lv: region_bytes(post, lv) for lv in LEVELS}
    import hashlib
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    run = {"id": _id("run"), "case_id": case.case_id, "created_event_id": event_id, "supersedes": None,
           "constraints": [c["id"] for c in con_records], "prior": post.prior_record(),
           "grid": {"kind": "adaptive_local_enu", "resolution_m": decimal_str(post.cells.finest_m, 3)},
           "seed": seed, "engine_version": ENGINE_VERSION, "posterior_sha256": sha(post_blob),
           "credible_regions": [{"level": f"{lv:g}", "region_sha256": sha(b)} for lv, b in region_blobs.items()]}
    _check("model-run", run)
    outputs = [(canonicalize(obs_records), "observation_set"), (canonicalize(con_records), "constraint_set"),
               (post_blob, "posterior")]
    outputs += [(b, "credible_region") for b in region_blobs.values()]
    if diagnostics is not None:
        outputs.append((canonicalize(diagnostics), "diagnostics"))
    outputs.append((canonicalize(run), "model_run"))
    summary = summarise(post)
    params = {"model_run_id": run["id"], "engine_version": ENGINE_VERSION, "posterior_sha256": run["posterior_sha256"],
              "regions": [{"level": r["level"], "area_m2": r["area_m2"]} for r in summary["regions"]],
              "flags": list((diagnostics or {}).get("flags", [])),
              "modules": [f"{c.module.name} {c.module.version}" for c in post.constraints]}
    ev = case.derive_many(list(parents), outputs, {"name": "geoworkosint.infer", "version": ENGINE_VERSION,
                                                    "binary_sha256": None, "args": []},
                          params=params, justification=justification or "model run", event_id=event_id)
    return {"event": ev, "model_run": run, "observations": obs_records, "constraints": con_records, "summary": summary}


def trace_model_run(case_dir, model_run_sha256: str) -> dict:
    """From a stored model-run record back to its inputs: for each reference layer, its source, licence,
    retrieval date and the original file it was normalised from (read from the ledger only)."""
    from ..inventory import load_events
    events = load_events(case_dir)
    producer = {}
    for ev in events:
        for o in ev.get("outputs") or []:
            producer.setdefault(o["sha256"], ev)
    run_ev = producer.get(model_run_sha256)
    if run_ev is None or not any(o["sha256"] == model_run_sha256 and o["role"] == "model_run" for o in run_ev["outputs"]):
        raise RecordError("no model run with that hash in this case")
    inputs = []
    for i in run_ev.get("inputs") or []:
        src = producer.get(i["sha256"])
        entry = {"sha256": i["sha256"], "produced_by": src["type"] if src else None}
        roles = {o["role"] for o in (src or {}).get("outputs", []) if o["sha256"] == i["sha256"]}
        if "reference_layer" in roles:
            prm = src.get("params") or {}
            original = src["inputs"][0]["sha256"]
            ing = producer.get(original) or {}
            entry.update({"kind": "reference_layer", "title": prm.get("title"), "source": prm.get("source"),
                          "licence": prm.get("licence"), "retrieved_on": prm.get("retrieved_on"),
                          "positional_accuracy_m": prm.get("positional_accuracy_m"), "original_sha256": original,
                          "original_name": (ing.get("params") or {}).get("original_name")})
        elif src and src["type"] == "ingest":
            entry.update({"kind": "ingested", "original_name": (src.get("params") or {}).get("original_name")})
        inputs.append(entry)
    return {"model_run_event_seq": run_ev.get("seq"), "event_id": run_ev.get("event_id"), "inputs": inputs}
