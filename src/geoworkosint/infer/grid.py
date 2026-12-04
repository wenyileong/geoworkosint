"""The adaptive grid of the inference engine (INFER-01).

A square region in a local east-north frame (``geo.LocalFrame``, tangent to WGS84 at the region's centre)
is covered by square cells. Cells holding most of the posterior, and their neighbours, are split into
four, level by level, so resolution goes where the probability is. Cell areas are those of the tangent
plane; for regions up to 100 km across they differ from areas on the ellipsoid by less than 0.1 per cent,
and the region size is capped at 200 km across for that reason. A global first stage is not provided in
Phase 4 (analyses here are regional); it is listed as a known limitation in the method card.

A ``CellSet`` has the interface modules expect of a grid: ``latlon()``, ``shape`` and ``describe()``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str

MAX_HALF_WIDTH_M = 100_000.0
MAX_CELLS = 200_000


@dataclass
class CellSet:
    """Leaf cells of a quadtree over ``[-half, half]`` squared metres around ``centre``.

    Cell k has level ``level[k]`` and integer position ``(i[k], j[k])`` at that level (``i`` east, ``j``
    north); its side is ``base_step / 2**level``.
    """

    centre: GeoPoint
    half_width_m: float
    base_cells: int
    level: np.ndarray
    i: np.ndarray
    j: np.ndarray
    _cache: dict = field(default_factory=dict, repr=False)

    @classmethod
    def regular(cls, centre: GeoPoint, half_width_m: float, base_cells: int = 64) -> "CellSet":
        if not 0 < half_width_m <= MAX_HALF_WIDTH_M:
            raise ValueError(f"half_width_m must be above 0 and at most {MAX_HALF_WIDTH_M:g}")
        if not 4 <= base_cells <= 512:
            raise ValueError("base_cells must be between 4 and 512")
        ii, jj = np.meshgrid(np.arange(base_cells), np.arange(base_cells))
        return cls(GeoPoint(centre.lat_deg, centre.lon_deg), float(half_width_m), int(base_cells),
                   np.zeros(ii.size, dtype=np.int64), ii.ravel().astype(np.int64), jj.ravel().astype(np.int64))

    # ---------------------------------------------------------------- geometry
    @property
    def base_step(self) -> float:
        return 2 * self.half_width_m / self.base_cells

    @property
    def shape(self) -> tuple[int]:
        return (int(self.level.size),)

    @property
    def size_m(self) -> np.ndarray:
        return self.base_step / (2.0 ** self.level)

    @property
    def area_m2(self) -> np.ndarray:
        return self.size_m ** 2

    @property
    def total_area_m2(self) -> float:
        return (2 * self.half_width_m) ** 2

    def enu(self) -> tuple[np.ndarray, np.ndarray]:
        s = self.size_m
        return -self.half_width_m + (self.i + 0.5) * s, -self.half_width_m + (self.j + 0.5) * s

    @property
    def frame(self) -> LocalFrame:
        if "frame" not in self._cache:
            self._cache["frame"] = LocalFrame(self.centre)
        return self._cache["frame"]

    def latlon(self) -> tuple[np.ndarray, np.ndarray]:
        if "latlon" not in self._cache:
            e, n = self.enu()
            lat, lon, _ = self.frame.to_geodetic(e, n, 0.0)
            self._cache["latlon"] = (lat, lon)
        return self._cache["latlon"]

    @property
    def finest_m(self) -> float:
        return float(self.size_m.min())

    def locate(self, e, n) -> np.ndarray:
        """Index of the leaf containing each point (east and north in metres), or -1 outside the region."""
        e, n = np.atleast_1d(np.asarray(e, dtype=float)), np.atleast_1d(np.asarray(n, dtype=float))
        out = np.full(e.shape, -1, dtype=np.int64)
        inside = (np.abs(e) < self.half_width_m) & (np.abs(n) < self.half_width_m)
        keys, order = self._keys()
        for lv in range(int(self.level.max()), -1, -1):
            todo = np.flatnonzero(inside & (out < 0))
            if todo.size == 0:
                break
            sz = self.base_step / 2 ** lv
            ci = np.floor((e[todo] + self.half_width_m) / sz).astype(np.int64)
            cj = np.floor((n[todo] + self.half_width_m) / sz).astype(np.int64)
            q = _key(lv, ci, cj)
            pos = np.clip(np.searchsorted(keys, q), 0, keys.size - 1)
            hit = keys[pos] == q
            out[todo[hit]] = order[pos[hit]]
        return out

    def locate_point(self, p: GeoPoint) -> int:
        e, n, _ = self.frame.to_enu(p.lat_deg, p.lon_deg, 0.0)
        return int(self.locate(float(e), float(n))[0])

    def _keys(self) -> tuple[np.ndarray, np.ndarray]:
        if "keys" not in self._cache:
            k = _key(self.level, self.i, self.j)
            order = np.argsort(k, kind="stable")
            self._cache["keys"] = (k[order], order)
        return self._cache["keys"]

    # ---------------------------------------------------------------- refinement
    def neighbours(self, idx: np.ndarray) -> np.ndarray:
        """The cells touching the given cells (eight directions), found by point location."""
        e, n = self.enu()
        s = self.size_m[idx]
        offs = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
        qe = np.concatenate([e[idx] + dx * (s * 0.5 + 1e-6) for dx, _ in offs])
        qn = np.concatenate([n[idx] + dy * (s * 0.5 + 1e-6) for _, dy in offs])
        found = self.locate(qe, qn)
        return np.unique(found[found >= 0])

    def split(self, idx: np.ndarray) -> "CellSet":
        """A new set in which the given cells are replaced by their four children."""
        idx = np.unique(np.asarray(idx, dtype=np.int64))
        keep = np.ones(self.level.size, dtype=bool)
        keep[idx] = False
        lv, a, b = self.level[idx] + 1, self.i[idx] * 2, self.j[idx] * 2
        kids_lv = np.repeat(lv, 4)
        kids_i = np.concatenate([a, a + 1, a, a + 1]).reshape(4, -1).T.ravel()
        kids_j = np.concatenate([b, b, b + 1, b + 1]).reshape(4, -1).T.ravel()
        out = CellSet(self.centre, self.half_width_m, self.base_cells,
                      np.concatenate([self.level[keep], kids_lv]), np.concatenate([self.i[keep], kids_i]),
                      np.concatenate([self.j[keep], kids_j]))
        if out.level.size > MAX_CELLS:
            raise ValueError("refinement would exceed the cell limit")
        return out

    # ---------------------------------------------------------------- records
    def layout_digest(self) -> str:
        h = hashlib.sha256()
        for arr in (self.level, self.i, self.j):
            h.update(np.ascontiguousarray(arr, dtype="<i8").tobytes())
        return h.hexdigest()

    def describe(self) -> dict:
        return {"kind": "adaptive_local_enu", "centre": self.centre.to_record(), "half_width_m": decimal_str(self.half_width_m, 3),
                "base_cells": self.base_cells, "max_level": int(self.level.max()), "cells": int(self.level.size),
                "finest_m": decimal_str(self.finest_m, 3), "layout_sha256": self.layout_digest()}


def refine(cells: CellSet, log_density: Callable[[CellSet], np.ndarray], *, levels: int = 8, mass: float = 0.999,
           target_m: float | None = None, min_cells: int = 400) -> tuple[CellSet, np.ndarray]:
    """Split, level by level, the cells holding ``mass`` of the probability and their neighbours.

    ``log_density`` returns the log posterior density (per square metre, up to a constant) of each cell.
    Stops when ``min_cells`` cells hold ``mass`` of the probability (the region is resolved), after
    ``levels`` rounds, or when cells would become smaller than ``target_m``. Returns the final cells and
    their log densities.
    """
    logd = log_density(cells)
    for _ in range(levels):
        p = _probabilities(logd, cells.area_m2)
        order = np.argsort(-p, kind="stable")
        k = int(np.searchsorted(np.cumsum(p[order]), mass, side="left")) + 1
        if k >= min_cells:
            break
        chosen = order[:k]
        chosen = np.union1d(chosen, cells.neighbours(chosen))
        if target_m is not None:
            chosen = chosen[cells.size_m[chosen] / 2 >= target_m]
        if chosen.size == 0:
            break
        cells = cells.split(chosen)
        logd = log_density(cells)
    return cells, logd


def _key(level, i, j) -> np.ndarray:
    """One integer per cell: level in the top bits, then east and north indices (up to 2**28 each)."""
    return (np.asarray(level, dtype=np.int64) << 56) | (np.asarray(i, dtype=np.int64) << 28) | np.asarray(j, dtype=np.int64)


def _probabilities(log_density: np.ndarray, area: np.ndarray) -> np.ndarray:
    lp = log_density + np.log(area)
    top = np.max(lp)
    if not np.isfinite(top):
        raise ValueError("the posterior is zero everywhere in the region")
    p = np.exp(lp - top)
    return p / p.sum()
