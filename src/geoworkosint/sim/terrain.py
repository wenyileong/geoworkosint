"""Synthetic elevation models for terrain scenarios (invented landscapes, no real data).

Hills are sums of seeded Gaussian bumps and ridges on a gentle plain, written as a GeoTIFF in the UTM zone
of the centre, so that M3 is tested through the same import and resampling path as a real model.
"""

from __future__ import annotations

import hashlib

import numpy as np
from pyproj import Transformer

from ..geo import GeoPoint


def utm_epsg(p: GeoPoint) -> int:
    zone = int((p.lon_deg + 180) // 6) + 1
    return (32600 if p.lat_deg >= 0 else 32700) + zone


def _rng(seed: int) -> np.random.Generator:
    digest = hashlib.sha256(f"terrain\x00{seed}".encode()).digest()
    return np.random.default_rng(np.frombuffer(digest[:16], dtype="<u4").tolist())


def heights(seed: int, east: np.ndarray, north: np.ndarray, half_width_m: float) -> np.ndarray:
    """Synthetic heights (metres) at local east and north offsets from the centre."""
    rng = _rng(seed)
    z = 40.0 + 0.002 * east + 0.001 * north
    for _ in range(14):
        cx, cy = rng.uniform(-half_width_m, half_width_m, 2)
        amp, w = rng.uniform(150, 900), rng.uniform(800, 3500)
        z = z + amp * np.exp(-((east - cx) ** 2 + (north - cy) ** 2) / (2 * w * w))
    for _ in range(4):
        cx, cy = rng.uniform(-half_width_m, half_width_m, 2)
        ang = rng.uniform(0, np.pi)
        amp, w, length = rng.uniform(200, 600), rng.uniform(400, 1200), rng.uniform(4000, 12000)
        u = (east - cx) * np.cos(ang) + (north - cy) * np.sin(ang)
        v = -(east - cx) * np.sin(ang) + (north - cy) * np.cos(ang)
        z = z + amp * np.exp(-(v ** 2) / (2 * w * w)) * np.exp(-(u ** 2) / (2 * length * length))
    return z


def synthetic_dem(seed: int, centre: GeoPoint, half_width_m: float, step_m: float = 30.0) -> bytes:
    """A GeoTIFF (UTM, float32, metres) covering a square of ``half_width_m`` around ``centre``."""
    import rasterio
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    from ..geo import LocalFrame
    epsg = utm_epsg(centre)
    to_utm = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    cx, cy = to_utm.transform(centre.lon_deg, centre.lat_deg)
    n = int(np.ceil(2 * half_width_m / step_m))
    west, north = cx - n * step_m / 2, cy + n * step_m / 2
    xs = west + (np.arange(n) + 0.5) * step_m
    ys = north - (np.arange(n) + 0.5) * step_m
    X, Y = np.meshgrid(xs, ys)
    # heights are defined in the centre's local frame, so the landscape is the same whichever grid samples it
    to_ll = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    lon, lat = to_ll.transform(X.ravel(), Y.ravel())
    e, nn, _ = LocalFrame(centre).to_enu(lat, lon)
    z = heights(seed, np.asarray(e), np.asarray(nn), half_width_m).reshape(X.shape).astype("float32")
    with MemoryFile() as mem:
        with mem.open(driver="GTiff", width=n, height=n, count=1, dtype="float32", crs=f"EPSG:{epsg}",
                      transform=from_origin(west, north, step_m, step_m), nodata=-9999.0) as ds:
            ds.write(z, 1)
            ds.update_tags(1, UNITS="metre")
        return mem.read()
