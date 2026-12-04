"""Credible regions and summaries (INFER-04).

The region at level L is the set of cells of highest posterior density (probability per square metre)
holding at least L of the probability. On cells of different sizes, ranking by density rather than by
cell probability is what makes the region the smallest by area. The most likely location is reported as
a summary only, never as the result.
"""

from __future__ import annotations

import hashlib

import numpy as np

from ..geo import GeoPoint, decimal_str
from .fusion import Posterior

LEVELS = (0.5, 0.95)


def credible_region(post: Posterior, level: float) -> np.ndarray:
    """Boolean mask over the cells of the highest-density region at ``level``."""
    p = post.probabilities
    density = p / post.cells.area_m2
    order = np.argsort(-density, kind="stable")
    k = int(np.searchsorted(np.cumsum(p[order]), level, side="left")) + 1
    mask = np.zeros(p.size, dtype=bool)
    mask[order[:min(k, p.size)]] = True
    return mask


def truth_level(post: Posterior, cell: int) -> float:
    """Probability of the cells at least as dense as ``cell``: the level at which it enters the region."""
    p = post.probabilities
    density = p / post.cells.area_m2
    return float(min(1.0, p[density >= density[cell]].sum()))


def region_digest(post: Posterior, mask: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(post.cells.layout_digest().encode())
    h.update(np.packbits(mask.astype(np.uint8)).tobytes())
    return h.hexdigest()


def summarise(post: Posterior, levels=LEVELS) -> dict:
    """Record-ready summary: most likely cell, region areas and digests, posterior digest."""
    p = post.probabilities
    density = p / post.cells.area_m2
    k = int(np.argmax(density))
    lat, lon = post.cells.latlon()
    out = {"map_cell": {"lat_deg": decimal_str(float(lat[k]), 7), "lon_deg": decimal_str(float(lon[k]), 7),
                        "size_m": decimal_str(float(post.cells.size_m[k]), 3)},
           "regions": [], "posterior_sha256": post.digest(), "cells": int(p.size),
           "finest_m": decimal_str(post.cells.finest_m, 3)}
    for lv in levels:
        m = credible_region(post, lv)
        out["regions"].append({"level": f"{lv:g}", "area_m2": decimal_str(float(post.cells.area_m2[m].sum()), 0),
                               "cells": int(m.sum()), "region_sha256": region_digest(post, m)})
    return out


def map_point(post: Posterior) -> GeoPoint:
    p = post.probabilities / post.cells.area_m2
    k = int(np.argmax(p))
    lat, lon = post.cells.latlon()
    return GeoPoint(float(lat[k]), float(lon[k]))
