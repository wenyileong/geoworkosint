"""An invented reference layer for trying priors in the interface: land with a lake, around a point.

The layer is written as GeoJSON and read back through the same isolated worker as any imported file, so
the demonstration exercises the real import path. Nothing in it describes a real place.
"""

from __future__ import annotations

import json

from ..geo import GeoPoint, LocalFrame
from .layers import normalise

META = {"title": "Invented land and lake (demonstration)", "source": "geoworkosint demonstration (invented)",
        "licence": "CC0-1.0", "retrieved_on": "2026-01-01", "positional_accuracy_m": "10"}


def land_with_lake(centre: GeoPoint, half_width_m: float, lake_centre_en: tuple[float, float], lake_half_m: float) -> dict:
    """A normalised layer: a square of land of the given half-width with a square lake inside it."""
    frame = LocalFrame(centre)

    def ring(cx, cy, h):
        pts = [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h), (cx - h, cy - h)]
        out = []
        for e, n in pts:
            lat, lon, _ = frame.to_geodetic(e, n, 0.0)
            out.append([round(float(lon), 7), round(float(lat), 7)])
        return out

    doc = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "land"},
           "geometry": {"type": "Polygon", "coordinates": [ring(0, 0, half_width_m), ring(*lake_centre_en, lake_half_m)]}}]}
    return normalise(json.dumps(doc).encode("utf-8"), "demo_land.geojson", META)
