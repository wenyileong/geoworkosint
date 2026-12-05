"""A synthetic offline basemap: shaded relief of the invented landscape, as raster MBTiles.

Used by the demonstration case and the tests, so that the map view can be exercised without any real
map data. Deterministic: the same seed, region and zooms give the same bytes.
"""

from __future__ import annotations

import io
import math
import sqlite3
import tempfile
from pathlib import Path

import numpy as np

from ..geo import GeoPoint, LocalFrame
from .terrain import heights


def _tile_range(lat0, lon0, lat1, lon1, z):
    def xy(lat, lon):
        n = 2 ** z
        x = (lon + 180) / 360 * n
        y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
        return x, y
    x0, y0 = xy(lat1, lon0)
    x1, y1 = xy(lat0, lon1)
    return range(int(x0), int(x1) + 1), range(int(y0), int(y1) + 1)


def _pixel_latlon(z, x, y, size=256):
    n = 2 ** z
    px = (x + (np.arange(size) + 0.5) / size) / n
    py = (y + (np.arange(size) + 0.5) / size) / n
    lon = px * 360 - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * py))))
    return np.meshgrid(lat, lon, indexing="ij")


def hillshade_tile(seed: int, frame: LocalFrame, half: float, z: int, x: int, y: int, span: tuple[float, float]) -> bytes:
    from PIL import Image
    lat, lon = _pixel_latlon(z, x, y)
    e, n, _ = frame.to_enu(lat.ravel(), lon.ravel(), 0.0)
    e, n = e.reshape(lat.shape), n.reshape(lat.shape)
    h = heights(seed, e, n, half)
    gy, gx = np.gradient(h, n[:, 0], e[0, :])
    az, alt = math.radians(315), math.radians(45)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    tint = np.clip((h - span[0]) / max(1.0, span[1] - span[0]), 0, 1)     # one height scale for every tile
    base = np.clip(shade, 0, 1)[..., None] * 150 + 90
    rgb = base * np.stack([0.95 + 0.05 * tint, 0.97 - 0.05 * tint, 0.92 - 0.1 * tint], -1)
    outside = (np.abs(e) > half) | (np.abs(n) > half)
    rgb[outside] = (236, 236, 233)
    buf = io.BytesIO()
    Image.fromarray(np.clip(rgb, 0, 255).astype("uint8")).save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def synthetic_mbtiles(path: str | Path, seed: int = 1, centre: GeoPoint = GeoPoint(3.139, 101.6869),
                      half_width_m: float = 6000.0, zooms: range = range(11, 14)) -> Path:
    """Write a raster MBTiles of the synthetic landscape ``seed`` around ``centre``."""
    path = Path(path)
    frame = LocalFrame(centre)
    lats, lons, _ = frame.to_geodetic(np.array([-half_width_m, half_width_m]), np.array([-half_width_m, half_width_m]), 0.0)
    s, n_, w, e = float(lats[0]), float(lats[1]), float(lons[0]), float(lons[1])
    tmp = Path(tempfile.mkdtemp(prefix="gwo-mbt-")) / "out.mbtiles"
    db = sqlite3.connect(tmp)
    db.executescript("CREATE TABLE metadata (name text, value text);"
                     "CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob);"
                     "CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);")
    meta = {"name": f"Synthetic relief (seed {seed})", "format": "png", "type": "baselayer", "version": "1",
            "description": "Invented landscape for testing; not a real place.", "attribution": "Synthetic data (GeoWork OSINT)",
            "bounds": f"{w:.6f},{s:.6f},{e:.6f},{n_:.6f}", "minzoom": str(zooms.start), "maxzoom": str(zooms.stop - 1),
            "center": f"{centre.lon_deg:.6f},{centre.lat_deg:.6f},{zooms.stop - 1}"}
    db.executemany("INSERT INTO metadata VALUES (?, ?)", sorted(meta.items()))
    g = np.linspace(-half_width_m, half_width_m, 201)
    sample = heights(seed, *np.meshgrid(g, g), half_width_m)
    span = (float(sample.min()), float(sample.max()))
    for z in zooms:
        xs, ys = _tile_range(s, w, n_, e, z)
        for x in xs:
            for y in ys:
                db.execute("INSERT INTO tiles VALUES (?, ?, ?, ?)", (z, x, (1 << z) - 1 - y, hillshade_tile(seed, frame, half_width_m, z, x, y, span)))
    db.commit()
    db.execute("VACUUM")
    db.close()
    path.write_bytes(tmp.read_bytes())
    tmp.unlink()
    return path
