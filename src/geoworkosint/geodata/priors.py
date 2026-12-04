"""Priors and landmarks from reference layers (GEODATA-02, GEODATA-03).

Every prior is a named object whose parameters (decimal strings, including the layer's SHA-256) go into
the model-run record. None of them excludes a location outright: a map can be wrong or out of date, so a
place outside a mask keeps a stated ``leak`` of the density inside it, and distance and raster priors
have a floor.

Frames: containment is tested in WGS84 longitude and latitude (adequate away from the poles and the
antimeridian, which the layer bounds check); distances are measured in the grid's local east-north frame
in metres, after projecting the layer's geometry with PROJ.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import shapely

from ..geo import decimal_str
from .layers import LayerError, sample_raster


def _positive(value: str, name: str, upper: float | None = None) -> float:
    try:
        x = float(Decimal(str(value)))
    except Exception:
        raise LayerError("prior_invalid", f"{name} must be a number") from None
    if not (x > 0 and np.isfinite(x)) or (upper is not None and x > upper):
        raise LayerError("prior_invalid", f"{name} must be above 0" + (f" and at most {upper:g}" if upper else ""))
    return x


def layer_geometries(layer: dict, types: tuple[str, ...] | None = None) -> list:
    if layer.get("kind") != "vector":
        raise LayerError("layer_kind", "a vector layer is needed")
    out = []
    for f in layer["features"]:
        g = f["geometry"]
        if types and g["type"] not in types:
            continue
        coords = _to_float(g["coordinates"])
        out.append(shapely.geometry.shape({"type": g["type"], "coordinates": coords}))
    if not out:
        raise LayerError("layer_empty", "the layer has no geometry of the kind needed")
    if any(abs(float(layer["bounds"][k])) > 85 for k in ("south", "north")) or \
            float(layer["bounds"]["east"]) - float(layer["bounds"]["west"]) > 180:
        raise LayerError("layer_extent", "layers near the poles or crossing the antimeridian are not supported yet")
    return out


def _to_float(c):
    if isinstance(c, list) and c and isinstance(c[0], str):
        return [float(x) for x in c]
    return [_to_float(x) for x in c]


class MaskPrior:
    """Density 1 inside the layer's polygons and ``leak`` outside (for example land, or a search area)."""

    name = "geodata_mask"

    def __init__(self, layer: dict, layer_sha256: str, leak: str = "0.01", invert: bool = False):
        self.layer_sha256 = layer_sha256
        self.leak = _positive(leak, "leak", 1.0)
        self.leak_text = decimal_str(self.leak, 9)
        self.invert = bool(invert)
        self.shape = shapely.union_all(layer_geometries(layer, ("Polygon", "MultiPolygon")))
        shapely.prepare(self.shape)

    def describe(self) -> dict:
        return {"name": self.name, "params": {"layer_sha256": self.layer_sha256, "leak": self.leak_text,
                                              "invert": self.invert}}

    def log_density(self, cells) -> np.ndarray:
        lat, lon = cells.latlon()
        inside = shapely.contains_xy(self.shape, np.asarray(lon), np.asarray(lat))
        if self.invert:
            inside = ~inside
        return np.where(inside, 0.0, np.log(self.leak))


class DistancePrior:
    """Density falling with distance from the layer's features: floor + (1 - floor) exp(-d / scale)."""

    name = "geodata_distance"

    def __init__(self, layer: dict, layer_sha256: str, scale_m: str = "200", floor: str = "0.01"):
        self.layer_sha256 = layer_sha256
        self.scale = _positive(scale_m, "scale_m", 1_000_000)
        self.floor = _positive(floor, "floor", 1.0)
        self.geoms = layer_geometries(layer)

    def describe(self) -> dict:
        return {"name": self.name, "params": {"layer_sha256": self.layer_sha256, "scale_m": decimal_str(self.scale, 3),
                                              "floor": decimal_str(self.floor, 9)}}

    def log_density(self, cells) -> np.ndarray:
        frame = cells.frame
        local = []
        for g in self.geoms:
            def proj(xy, frame=frame):
                e, n, _ = frame.to_enu(xy[:, 1], xy[:, 0], 0.0)
                return np.column_stack([e, n])
            local.append(shapely.transform(g, proj))
        target = shapely.union_all(local)
        e, n = cells.enu()
        d = shapely.distance(target, shapely.points(e, n))
        return np.log(self.floor + (1 - self.floor) * np.exp(-np.asarray(d) / self.scale))


class RasterPrior:
    """Density proportional to floor + (value / max) ** power of band 1 of a GeoTIFF (no data: floor)."""

    name = "geodata_raster"

    def __init__(self, data: bytes, name: str, original_sha256: str, power: str = "1", floor: str = "0.01"):
        self.data, self.file_name, self.sha = data, name, original_sha256
        self.power = _positive(power, "power", 10)
        self.floor = _positive(floor, "floor", 1.0)

    def describe(self) -> dict:
        return {"name": self.name, "params": {"raster_sha256": self.sha, "power": decimal_str(self.power, 6),
                                              "floor": decimal_str(self.floor, 9)}}

    def log_density(self, cells) -> np.ndarray:
        lat, lon = cells.latlon()
        vals = np.array([np.nan if v is None else v for v in sample_raster(self.data, self.file_name, list(zip(np.ravel(lon), np.ravel(lat))))])
        vals = np.clip(vals, 0, None)
        top = np.nanmax(vals) if np.isfinite(vals).any() else 1.0
        rel = np.where(np.isfinite(vals), (vals / (top or 1.0)) ** self.power, 0.0)
        return np.log(self.floor + (1 - self.floor) * rel).reshape(np.shape(lat))


def landmarks(layer: dict, layer_sha256: str, id_property: str | None = None, accuracy_m: str | None = None) -> list[dict]:
    """Point features as position observations (record parts) for M1, at the layer's stated accuracy."""
    acc = decimal_str(_positive(accuracy_m or layer["positional_accuracy_m"], "accuracy_m"), 3)
    out, seen = [], set()
    for f in layer["features"]:
        if f["geometry"]["type"] != "Point":
            continue
        pid = str(f["properties"].get(id_property) if id_property else f["id"])
        if not pid or pid in seen or pid == "None":
            raise LayerError("landmark_id", f"landmark identifiers must be present and unique ({pid!r})")
        seen.add(pid)
        lon, lat = f["geometry"]["coordinates"]
        out.append({"kind": "position", "value": {"point_id": pid[:100], "lat_deg": lat, "lon_deg": lon, "layer_sha256": layer_sha256},
                    "units": "metre", "uncertainty": {"type": "normal", "sigma": acc},
                    "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}})
    if not out:
        raise LayerError("layer_empty", "the layer has no point features")
    return out
