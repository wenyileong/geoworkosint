"""Elevation models on a local grid, and horizon profiles (for M3).

``prepare_dem`` asks the isolated worker to resample band 1 of a GeoTIFF (an imported reference layer)
bilinearly onto a square grid in a local east-north frame (``geo.LocalFrame``) around the analysis region,
wide enough to hold every horizon ray. Heights are metres as stored in the file; the file's vertical datum
is recorded by the layer, not converted.

``horizon`` marches outward along each azimuth from an observer at ``eye_height_m`` above the ground and
returns the largest apparent elevation angle of the terrain. Rays are straight lines in the local plane
(over 20 km the difference from a geodesic is under a metre). The Earth's curvature and refraction lower a
point at distance d by d^2 (1 - k) / (2 R), with R the mean Earth radius (6,371,008.8 m) and k the stated
refraction coefficient (0.13 by default, a common value for daytime visible light). Samples are every grid
step to 100 steps, then 2 per cent further each time, to ``max_range_m``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str
from .layers import LayerError, run_worker

EARTH_RADIUS_M = 6_371_008.8
DEFAULT_REFRACTION = 0.13


@dataclass
class DemGrid:
    centre: GeoPoint
    half_width_m: float
    step_m: float
    heights: np.ndarray            # (size, size), row 0 is the southern edge, NaN where unknown
    source_sha256: str
    _cache: dict = field(default_factory=dict, repr=False)

    @property
    def size(self) -> int:
        return self.heights.shape[0]

    def digest(self) -> str:
        h = hashlib.sha256()
        h.update(json.dumps(self.describe(), sort_keys=True).encode())
        h.update(np.ascontiguousarray(self.heights, dtype="<f4").tobytes())
        return h.hexdigest()

    def describe(self) -> dict:
        return {"centre": self.centre.to_record(), "half_width_m": decimal_str(self.half_width_m, 3),
                "step_m": decimal_str(self.step_m, 3), "size": self.size, "source_sha256": self.source_sha256}

    def offset_from(self, frame: LocalFrame) -> tuple[float, float]:
        """East and north of this grid's centre in another local frame (for grids centred elsewhere)."""
        e, n, _ = frame.to_enu(self.centre.lat_deg, self.centre.lon_deg)
        return float(e), float(n)

    def height(self, e, n) -> np.ndarray:
        """Bilinear height at local east and north (metres from this grid's centre); NaN outside."""
        e, n = np.asarray(e, dtype=float), np.asarray(n, dtype=float)
        x = (e + self.half_width_m) / self.step_m
        y = (n + self.half_width_m) / self.step_m
        x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
        fx, fy = x - x0, y - y0
        s = self.size
        inside = (x0 >= 0) & (y0 >= 0) & (x0 + 1 < s) & (y0 + 1 < s)
        x0c, y0c = np.where(inside, x0, 0), np.where(inside, y0, 0)
        H = self.heights
        v = (H[y0c, x0c] * (1 - fx) * (1 - fy) + H[y0c, x0c + 1] * fx * (1 - fy)
             + H[y0c + 1, x0c] * (1 - fx) * fy + H[y0c + 1, x0c + 1] * fx * fy)
        return np.where(inside, v, np.nan)


def prepare_dem(data: bytes, name: str, source_sha256: str, centre: GeoPoint, half_width_m: float, step_m: float) -> DemGrid:
    if not (0 < step_m <= 1000 and step_m <= half_width_m and half_width_m / step_m <= 2000):
        raise LayerError("dem_grid_invalid", "the elevation grid must have a step of at most 1 km and at most 4001 cells a side")
    grid = json.dumps({"lat_0": float(centre.lat_deg), "lon_0": float(centre.lon_deg), "half_width_m": float(half_width_m),
                       "step_m": float(step_m)}).encode("ascii")
    doc = run_worker("raster_grid", data, name, {"grid.json": grid})
    n = int(doc["size"])
    values = np.frombuffer(base64.b64decode(doc["values_b64"]), dtype="<f4").astype(float)
    if values.size != n * n:
        raise LayerError("layer_unreadable", "the elevation grid has the wrong size")
    heights = values.reshape(n, n)
    if np.isnan(heights).all():
        raise LayerError("dem_no_overlap", "the elevation model does not cover the analysis region")
    return DemGrid(GeoPoint(centre.lat_deg, centre.lon_deg), float(half_width_m), float(step_m), heights, source_sha256)


def ray_distances(step_m: float, max_range_m: float) -> np.ndarray:
    near = np.arange(1, 101) * step_m
    if near[-1] >= max_range_m:
        return near[near <= max_range_m]
    far = near[-1] * 1.02 ** np.arange(1, 1 + int(np.ceil(np.log(max_range_m / near[-1]) / np.log(1.02))))
    return np.concatenate([near, far[far <= max_range_m]])


def horizon(dem: DemGrid, e0, n0, azimuths_deg, *, eye_height_m: float = 1.6, max_range_m: float = 15_000.0,
            refraction: float = DEFAULT_REFRACTION, chunk: int = 4_000_000) -> np.ndarray:
    """Apparent horizon elevation (degrees) for observers at (e0, n0) along each azimuth.

    ``e0`` and ``n0`` are arrays (N,) in the DEM grid's frame; ``azimuths_deg`` is (A,) shared by all
    observers or (N, A) per observer. Returns (N, A); NaN where the observer's ground height is unknown.
    """
    e0, n0 = np.atleast_1d(np.asarray(e0, float)), np.atleast_1d(np.asarray(n0, float))
    az = np.asarray(azimuths_deg, float)
    if az.ndim == 1:
        az = np.broadcast_to(az, (e0.size, az.size))
    d = ray_distances(dem.step_m, max_range_m)
    drop = d ** 2 * (1 - refraction) / (2 * EARTH_RADIUS_M)
    ground = dem.height(e0, n0)
    out = np.full(az.shape, np.nan)
    rad = np.radians(az)
    sin_a, cos_a = np.sin(rad), np.cos(rad)
    per_obs = az.shape[1] * d.size
    step = max(1, chunk // max(per_obs, 1))
    for a in range(0, e0.size, step):
        sl = slice(a, min(e0.size, a + step))
        ee = e0[sl, None, None] + sin_a[sl, :, None] * d[None, None, :]
        nn = n0[sl, None, None] + cos_a[sl, :, None] * d[None, None, :]
        h = dem.height(ee, nn)
        top = ground[sl, None, None] + eye_height_m
        ang = np.degrees(np.arctan2(h - top - drop[None, None, :], d[None, None, :]))
        with np.errstate(invalid="ignore"):
            best = np.nanmax(np.where(np.isnan(ang), -90.0, ang), axis=2)
        best = np.where(np.isnan(ground[sl, None]), np.nan, best)
        out[sl] = best
    return out
