"""Diagnostics for a model run (INFER-05).

* **Leave one out.** Each constraint is removed in turn; the overlap (Bhattacharyya coefficient) between
  the full and the reduced posterior and the shift of the most likely cell show how much the result rests
  on it.
* **Conflict.** Each constraint alone (with the prior) is compared with all the others together. Two
  sources that each point somewhere confidently but share almost no probability are in conflict; the run
  is flagged, never silently resolved. A low overlap alone is not enough: a vague source and a precise
  one overlap little even when they agree (the precise one is simply inside the vague one). So a conflict
  also needs each side to put less than 5 per cent of its probability inside the other's 99 per cent
  region (added in Phase 5, after a broad solar constraint was flagged against a sharp fix it contained).
* **Gross bearings.** Within M1, a bearing whose residual at the most likely cell exceeds four standard
  deviations is flagged as a suspected gross error.
* **Sensitivity.** Every stated uncertainty is halved and doubled; the change in region area and the
  shift of the most likely cell are reported.
* **Tamper robustness.** For metadata constraints, the stated tamper probability is replaced by 0.01, 0.1
  and 0.5 in turn.
* **Forgery check.** For each metadata position, the probability that it was forged given all the other
  evidence: tau/A divided by (tau/A + (1 - tau) times the genuine density averaged over the posterior of
  the other constraints). Above 0.9 the position is flagged as a suspected forgery.

All diagnostics are evaluated on the run's final cells (the grid is not re-adapted), so they compare like
with like; a variant whose probability lies mostly outside the refined area is reported as such.
"""

from __future__ import annotations

import copy
from decimal import Decimal

import numpy as np

from ..geo import angle_difference, decimal_str, inverse, inverse_many
from .fusion import Constraint, Posterior, fuse
from .regions import credible_region, map_point

CONFLICT_OVERLAP = 0.01
CONFLICT_CONTAINED = 0.05
GROSS_SIGMA = 4.0


def overlap(a: Posterior, b: Posterior) -> float:
    """Bhattacharyya coefficient of two posteriors on the same cells: 1 identical, 0 disjoint."""
    if a.cells is not b.cells:
        raise ValueError("posteriors must share cells")
    return float(np.sqrt(a.probabilities * b.probabilities).sum())


def _shift(a: Posterior, b: Posterior) -> float:
    return inverse(map_point(a), map_point(b)).distance_m


def _area95(p: Posterior) -> float:
    return float(p.cells.area_m2[credible_region(p, 0.95)].sum())


def leave_one_out(post: Posterior) -> list[dict]:
    out = []
    if len(post.constraints) < 2:
        return out
    for k, c in enumerate(post.constraints):
        rest = post.without(k)
        out.append({"constraint": c.label or c.module.name, "overlap": decimal_str(overlap(post, rest), 4),
                    "map_shift_m": decimal_str(_shift(post, rest), 1)})
    return out


def conflicts(post: Posterior, threshold: float = CONFLICT_OVERLAP) -> list[dict]:
    out = []
    if len(post.constraints) < 2:
        return out
    for k, c in enumerate(post.constraints):
        alone, rest = post.only(k), post.without(k)
        bc = overlap(alone, rest)
        in_rest = float(alone.probabilities[credible_region(rest, 0.99)].sum())
        rest_in = float(rest.probabilities[credible_region(alone, 0.99)].sum())
        out.append({"constraint": c.label or c.module.name, "overlap_with_rest": decimal_str(bc, 4),
                    "mass_inside_rest99": decimal_str(in_rest, 4), "rest_mass_inside99": decimal_str(rest_in, 4),
                    "conflict": bc < threshold and max(in_rest, rest_in) < CONFLICT_CONTAINED})
    return out


def gross_bearings(post: Posterior) -> list[dict]:
    """Bearings whose residual at the most likely cell exceeds ``GROSS_SIGMA`` standard deviations."""
    best = map_point(post)
    out = []
    for c in post.constraints:
        if c.module.name != "M1_geometry":
            continue
        parsed, _ = c.module.parse(c.observations, c.params)
        relative = parsed["relative"]
        resid = []
        for b in parsed["bearings"]:
            p = parsed["points"][b.point_id]
            if parsed["mode"] == "resection":
                az, _ = inverse_many(best.lat_deg, best.lon_deg, p.lat, p.lon)
            else:
                az, _ = inverse_many(p.lat, p.lon, best.lat_deg, best.lon_deg)
            resid.append((b, float(angle_difference(b.azimuth, float(az)))))
        if relative and resid:   # remove the best-fitting heading before judging residuals
            ang = np.radians([r for _, r in resid])
            h = float(np.degrees(np.arctan2(np.median(np.sin(ang)), np.median(np.cos(ang)))))
            resid = [(b, float(angle_difference(r, h))) for b, r in resid]
        for b, r in resid:
            z = abs(r) / b.spread
            out.append({"observation": b.index, "point_id": b.point_id, "residual_deg": decimal_str(r, 3),
                        "standard_deviations": decimal_str(z, 2), "suspected_gross_error": z > GROSS_SIGMA})
    return out


def _scaled(observations: list[dict], factor: float) -> list[dict]:
    obs = copy.deepcopy(observations)
    for o in obs:
        u = o.get("uncertainty") or {}
        for key in ("sigma", "half_width"):
            if key in u:
                u[key] = decimal_str(float(Decimal(u[key])) * factor, 9)
        if o.get("kind") == "bearing" and "sigma" in u and float(u["sigma"]) > 30:
            u["sigma"] = "30"
    return obs


def sensitivity(post: Posterior) -> list[dict]:
    out = []
    base_area = _area95(post)
    for factor in (0.5, 2.0):
        cons = [Constraint(c.module, _scaled(c.observations, factor), c.params, c.label) for c in post.constraints]
        var = fuse(post.cells, cons, post.priors)
        out.append({"uncertainty_factor": decimal_str(factor, 2), "area95_ratio": decimal_str(_area95(var) / base_area, 3),
                    "map_shift_m": decimal_str(_shift(post, var), 1), "overlap": decimal_str(overlap(post, var), 4)})
    return out


def tamper_robustness(post: Posterior) -> list[dict]:
    out = []
    for k, c in enumerate(post.constraints):
        if c.module.name != "M0_metadata":
            continue
        for tau in ("0.01", "0.1", "0.5"):
            obs = copy.deepcopy(c.observations)
            for o in obs:
                o["tamper_probability"] = tau
            cons = list(post.constraints)
            cons[k] = Constraint(c.module, obs, c.params, c.label)
            var = fuse(post.cells, cons, post.priors)
            out.append({"constraint": c.label or c.module.name, "tamper_probability": tau,
                        "map_shift_m": decimal_str(_shift(post, var), 1), "overlap": decimal_str(overlap(post, var), 4)})
    return out


FORGERY_FLAG = 0.9


def forgery_check(post: Posterior) -> list[dict]:
    out = []
    lat, lon = post.cells.latlon()
    for k, c in enumerate(post.constraints):
        if c.module.name != "M0_metadata":
            continue
        parsed, _ = c.module.parse(c.observations, c.params)
        area = float(Decimal(c.params["tamper_region_area_m2"])) if c.params.get("tamper_region_area_m2") else post.cells.total_area_m2
        for j, (idx, plat, plon, sigma, tau) in enumerate(parsed):
            others = [o for i, o in enumerate(c.observations) if i != idx]
            cons = [x for i, x in enumerate(post.constraints) if i != k]
            if others:
                cons.append(Constraint(c.module, others, c.params, c.label))
            rest = fuse(post.cells, cons, post.priors) if cons else None
            p_rest = rest.probabilities if rest is not None else post.cells.area_m2 / post.cells.area_m2.sum()
            _, d = inverse_many(plat, plon, lat, lon)
            genuine = float((p_rest * np.exp(-0.5 * (d / sigma) ** 2) / (2 * np.pi * sigma * sigma)).sum())
            forged = tau / area
            prob = forged / (forged + (1 - tau) * genuine)
            out.append({"constraint": c.label or c.module.name, "observation": idx, "stated_tamper_probability": decimal_str(tau, 6),
                        "posterior_tamper_probability": decimal_str(prob, 4), "suspected_forgery": prob > FORGERY_FLAG})
    return out


def run_all(post: Posterior) -> dict:
    report = {"leave_one_out": leave_one_out(post), "conflicts": conflicts(post), "gross_bearings": gross_bearings(post),
              "sensitivity": sensitivity(post), "tamper_robustness": tamper_robustness(post), "forgery": forgery_check(post)}
    report["flags"] = sorted({"conflict" for c in report["conflicts"] if c["conflict"]}
                             | {"gross_bearing" for g in report["gross_bearings"] if g["suspected_gross_error"]}
                             | {"suspected_forgery" for f in report["forgery"] if f["suspected_forgery"]})
    return report
