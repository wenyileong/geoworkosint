"""Claims (REASON-01): findings stated in words, with a confidence band and the model runs supporting them.

A claim is an immutable record (``claim.schema.json``) stored as a derivative of the model runs it rests
on; every change of wording, band or status is a new version that supersedes the last, so the history
(including withdrawn claims and abandoned hypotheses) stays in the case and is disclosable.

A claim may carry its *basis*: how the probability behind the band was obtained from a run. Two kinds
are computed here, from the stored posterior alone:

* ``region``: "the place lies within the run's p credible region" (probability p, by construction);
* ``within_layer``: "the place lies within the features of a reference layer" (the posterior probability
  of the cells whose centres lie inside them).

The band chosen must contain the computed probability, or the claim is refused: words and numbers do not
drift apart. A claim without a basis (for example a judgement over several runs) is allowed, but the
report says that its band is the analyst's judgement.

Statuses: ``draft`` and ``under_review`` may change freely; ``final`` requires an approving review by
another person (``reason.review``); ``withdrawn`` ends a claim (an abandoned hypothesis), and is kept.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import numpy as np

from geoworkosint_verifier.canonical import canonicalize

from .. import __version__
from ..case import new_event_id
from ..inventory import load_events
from ..schemas import errors
from . import scale

CLAIM_FORMAT = "geoworkosint/claim/v1"
TOOL = {"name": "geoworkosint.reason", "version": __version__, "binary_sha256": None, "args": []}


class ClaimError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- reading the case
def _objects_by_role(case_dir, role: str) -> list[tuple[dict, dict]]:
    """(event, output) pairs for objects of a role, in ledger order."""
    events = load_events(case_dir)
    gone = {i["sha256"] for ev in events if ev["type"] == "tombstone" for i in ev.get("inputs") or []}
    out = []
    for ev in events:
        for o in ev.get("outputs") or []:
            if o.get("role") == role and o["sha256"] not in gone:
                out.append((ev, o))
    return out


def _read(case, sha: str, purpose: str) -> dict:
    return json.loads(case.read_for_analysis(sha, purpose))


def model_run_shas(case) -> dict[str, str]:
    """Model run id -> the sha256 of its record object."""
    out = {}
    for ev, o in _objects_by_role(case.case_dir, "model_run"):
        rec = json.loads(case.vault.read_verified(o["sha256"]))
        out[rec["id"]] = o["sha256"]
    return out


def _posterior(case, run_sha: str):
    """Cells (rebuilt) and probabilities of a recorded run."""
    from ..geo import GeoPoint
    from ..infer.grid import CellSet
    ev = next(e for e in load_events(case.case_dir) if any(o["sha256"] == run_sha for o in e.get("outputs") or []))
    post_sha = next(o["sha256"] for o in ev["outputs"] if o["role"] == "posterior")
    layout = json.loads(case.read_for_analysis(post_sha, "claim basis"))
    g = layout["grid"]
    cells = CellSet(GeoPoint(float(g["centre"]["lat_deg"]), float(g["centre"]["lon_deg"])), float(g["half_width_m"]), int(g["base_cells"]),
                    np.asarray(layout["level"], dtype=np.int64), np.asarray(layout["i"], dtype=np.int64), np.asarray(layout["j"], dtype=np.int64))
    return cells, np.array([float(Decimal(p)) for p in layout["probability"]])


def basis_probability(case, basis: dict, run_ids: dict[str, str]) -> Decimal:
    """The probability a claim's basis gives, computed from the stored records."""
    kind = basis.get("kind")
    run_sha = run_ids.get(basis.get("run"))
    if run_sha is None:
        raise ClaimError("run_unknown", "the basis names a model run that is not in this case")
    if kind == "region":
        level = Decimal(str(basis.get("level")))
        ev = next(e for e in load_events(case.case_dir) if any(o["sha256"] == run_sha for o in e.get("outputs") or []))
        if f"{level:f}".rstrip("0").rstrip(".") not in {r["level"] for r in (ev.get("params") or {}).get("regions", [])}:
            raise ClaimError("level_unknown", "that credible region was not recorded with the run")
        return level
    if kind == "within_layer":
        import shapely

        from ..geodata.priors import layer_geometries
        cells, p = _posterior(case, run_sha)
        from ..geodata.layers import LayerError
        try:
            layer = _read(case, basis["layer_sha256"], "claim basis")
            geoms = [g for g in layer_geometries(layer) if g is not None and g.geom_type in ("Polygon", "MultiPolygon")]
        except (LayerError, KeyError, ValueError) as exc:
            raise ClaimError("layer_unusable", f"the basis layer cannot be used: {exc}") from None
        if not geoms:
            raise ClaimError("layer_unusable", "the layer has no areas")
        area = shapely.union_all(geoms)
        lat, lon = cells.latlon()
        inside = shapely.contains_xy(area, np.asarray(lon), np.asarray(lat))
        return Decimal(format(float(p[inside].sum()), ".6f"))
    raise ClaimError("basis_unknown", "basis kind must be region or within_layer")


def _history(case_dir) -> dict[str, list[tuple[dict, dict]]]:
    """Claim versions by lineage (the id of the first version), oldest first, from the ledger and vault."""
    from ..vault import Vault
    v = Vault(case_dir)
    versions = []
    for ev, o in _objects_by_role(case_dir, "claim"):
        versions.append((ev, json.loads(v.read_verified(o["sha256"])) | {"_sha256": o["sha256"]}))
    root = {}
    lineages: dict[str, list] = {}
    for ev, rec in versions:
        first = root.get(rec["supersedes"], rec["id"]) if rec["supersedes"] else rec["id"]
        root[rec["id"]] = first
        lineages.setdefault(first, []).append((ev, rec))
    return lineages


def claims(case_dir) -> list[dict]:
    """The latest version of every claim, with its lineage id and number of versions."""
    out = []
    for first, vers in _history(case_dir).items():
        ev, rec = vers[-1]
        out.append({**{k: v for k, v in rec.items() if not k.startswith("_")}, "lineage": first, "versions": len(vers),
                    "sha256": rec["_sha256"], "event_id": ev["event_id"], "seq": ev["seq"], "time_utc": ev["time_utc"],
                    "signed_by": ev["actor"]["user_id"], "justification": ev.get("justification")})
    return out


def latest(case_dir, claim_id: str) -> dict:
    for c in claims(case_dir):
        if c["id"] == claim_id or c["lineage"] == claim_id:
            return c
    raise ClaimError("claim_unknown", "no such claim in this case")


# --------------------------------------------------------------------------- writing
def _store(case, record: dict, extra: dict, parents: list[str], action: str, justification: str, event_id: str) -> dict:
    errs = errors("claim", record)
    if errs:
        raise ClaimError("record_invalid", "; ".join(e.message for e in errs[:5]))
    blob = canonicalize({"format": CLAIM_FORMAT, **record, **extra})
    ev = case.derive_many(parents, [(blob, "claim")], TOOL, params={"action": action, "claim_id": record["id"], "status": record["status"],
                                                                     "confidence_band": record["confidence_band"]},
                          justification=justification, event_id=event_id)
    return {"claim": record, "sha256": ev["outputs"][0]["sha256"], "event": ev}


def create_claim(case, statement: str, band: str, runs: list[str], *, basis: dict | None = None,
                 justification: str = "") -> dict:
    """A new claim (status ``draft``) by the case's current operator. ``runs`` are model run ids."""
    scale.ensure_recorded(case)
    run_ids = model_run_shas(case)
    missing = [r for r in runs if r not in run_ids]
    if missing:
        raise ClaimError("run_unknown", f"model runs not in this case: {', '.join(missing)}")
    if basis is not None:
        p = basis_probability(case, basis, run_ids)
        lo, hi = scale.bounds(band)
        if not lo <= p <= hi:
            raise ClaimError("band_mismatch", f"the basis gives {p}, which is outside the band {band} ({lo} to {hi})")
        basis = {**basis, "probability": str(p)}
        if basis.get("run") not in runs:
            raise ClaimError("run_unknown", "the basis's run must be among the supporting runs")
    event_id = new_event_id()
    rec = {"id": f"clm_{uuid.uuid4().hex}", "case_id": case.case_id, "created_event_id": event_id, "supersedes": None,
           "statement": statement, "confidence_band": band, "supporting_runs": sorted(set(runs)), "status": "draft",
           "author": case.signer.user_id}
    parents = [run_ids[r] for r in sorted(set(runs))] + ([basis["layer_sha256"]] if basis and basis.get("layer_sha256") else [])
    return _store(case, rec, {"basis": basis, "scale": scale.SCALE_ID}, parents, "claim.create",
                  justification or "claim drafted", event_id)


def revise_claim(case, claim_id: str, *, statement: str | None = None, band: str | None = None, runs: list[str] | None = None,
                 basis: dict | None = None, status: str | None = None, justification: str = "", _review_sha: str | None = None) -> dict:
    """A new version of a claim. Changing the wording, band or runs of an ``under_review`` claim returns it to
    ``draft``; a ``final`` claim can only be withdrawn or superseded through a new review."""
    cur = latest(case.case_dir, claim_id)
    if cur["status"] == "withdrawn":
        raise ClaimError("claim_closed", "a withdrawn claim cannot change")
    new_status = status or cur["status"]
    changed = (statement is not None and statement != cur["statement"]) or (band is not None and band != cur["confidence_band"]) \
        or (runs is not None and sorted(set(runs)) != cur["supporting_runs"]) or basis is not None
    if cur["status"] == "final" and new_status != "withdrawn":
        raise ClaimError("claim_final", "a final claim can only be withdrawn; draft a new claim instead")
    if new_status == "final" and _review_sha is None:
        raise ClaimError("review_required", "use reason.review.finalise, which checks the review")
    if changed and new_status in ("under_review", "final"):
        new_status = "draft"
    run_ids = model_run_shas(case)
    runs_ = sorted(set(runs)) if runs is not None else cur["supporting_runs"]
    band_ = band or cur["confidence_band"]
    old = json.loads(case.vault.read_verified(cur["sha256"]))
    basis_ = old.get("basis") if basis is None else basis
    if basis is not None or band is not None:
        if basis_ is not None:
            p = basis_probability(case, basis_, run_ids)
            lo, hi = scale.bounds(band_)
            if not lo <= p <= hi:
                raise ClaimError("band_mismatch", f"the basis gives {p}, which is outside the band {band_}")
            basis_ = {**basis_, "probability": str(p)}
    event_id = new_event_id()
    rec = {"id": f"clm_{uuid.uuid4().hex}", "case_id": case.case_id, "created_event_id": event_id, "supersedes": cur["id"],
           "statement": statement if statement is not None else cur["statement"], "confidence_band": band_,
           "supporting_runs": runs_, "status": new_status, "author": cur["author"]}
    parents = [cur["sha256"]] + [run_ids[r] for r in runs_] + ([_review_sha] if _review_sha else []) \
        + ([basis_["layer_sha256"]] if basis_ and basis_.get("layer_sha256") else [])
    return _store(case, rec, {"basis": basis_, "scale": scale.SCALE_ID}, parents, f"claim.{new_status}",
                  justification or f"claim {new_status}", event_id)


def submit_for_review(case, claim_id: str, justification: str = "") -> dict:
    cur = latest(case.case_dir, claim_id)
    if cur["status"] != "draft":
        raise ClaimError("status_invalid", f"only a draft can be submitted (this one is {cur['status']})")
    if not cur["supporting_runs"]:
        raise ClaimError("runs_missing", "a claim needs at least one supporting model run before review")
    return revise_claim(case, claim_id, status="under_review", justification=justification or "submitted for review")


def withdraw(case, claim_id: str, reason: str) -> dict:
    """Withdraw a claim (an abandoned hypothesis). It stays in the case and in the disclosure schedule."""
    if not reason.strip():
        raise ClaimError("reason_missing", "say why the claim is withdrawn")
    return revise_claim(case, claim_id, status="withdrawn", justification=reason)
