"""A regular grid in a local east-north frame, for evaluating likelihoods.

This is the Phase 3 grid: square cells of a stated size around a stated centre, on the ellipsoid surface
(height zero). The adaptive geodesic grid of the inference engine (INFER-01) replaces it in Phase 4.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np

from .frames import GeoPoint, decimal_str
from .local import LocalFrame


@dataclass(frozen=True)
class LocalGrid:
    centre: GeoPoint
    half_width_m: float
    step_m: float
    _cache: dict = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not (self.step_m > 0 and self.half_width_m >= self.step_m):
            raise ValueError("need step_m > 0 and half_width_m >= step_m")
        if self.half_width_m / self.step_m > 1000:
            raise ValueError("grid too fine: more than 2001 cells a side")

    @property
    def frame(self) -> LocalFrame:
        if "frame" not in self._cache:
            self._cache["frame"] = LocalFrame(GeoPoint(self.centre.lat_deg, self.centre.lon_deg))
        return self._cache["frame"]

    @property
    def axis(self) -> np.ndarray:
        """Cell centres along east (and north), metres from the centre."""
        k = int(round(self.half_width_m / self.step_m))
        return np.arange(-k, k + 1, dtype=float) * self.step_m

    @property
    def shape(self) -> tuple[int, int]:
        n = len(self.axis)
        return (n, n)  # (north, east)

    def enu(self) -> tuple[np.ndarray, np.ndarray]:
        """East and north of every cell centre, each of shape ``shape`` (rows are north, columns east)."""
        e, n = np.meshgrid(self.axis, self.axis)
        return e, n

    def latlon(self) -> tuple[np.ndarray, np.ndarray]:
        if "latlon" not in self._cache:
            e, n = self.enu()
            lat, lon, _ = self.frame.to_geodetic(e, n, 0.0)
            self._cache["latlon"] = (lat, lon)
        return self._cache["latlon"]

    @property
    def cell_area_m2(self) -> float:
        return self.step_m * self.step_m

    def describe(self) -> dict:
        return {"kind": "local_enu_square", "centre": self.centre.to_record(),
                "half_width_m": decimal_str(self.half_width_m, 3), "step_m": decimal_str(self.step_m, 3),
                "cells": self.shape[0] * self.shape[1]}

    def nearest_cell(self, point: GeoPoint) -> tuple[int, int] | None:
        """Row and column of the cell containing ``point``, or None if it is outside the grid."""
        e, n, _ = self.frame.to_enu(point.lat_deg, point.lon_deg, 0.0)
        k = len(self.axis) // 2
        col = int(np.floor(float(e) / self.step_m + 0.5)) + k
        row = int(np.floor(float(n) / self.step_m + 0.5)) + k
        if 0 <= row < self.shape[0] and 0 <= col < self.shape[1]:
            return row, col
        return None

    def digest(self) -> str:
        from geoworkosint_verifier.canonical import canonicalize
        return hashlib.sha256(canonicalize(self.describe())).hexdigest()
