"""Synthetic reference layers for tests (no real map data).

A square 'land' polygon with a 'lake' hole, a 'road' line and three mapped 'landmarks', around a centre
near Kuala Lumpur, written as GeoJSON (WGS84), GeoPackage and zipped Shapefile (UTM zone 47N), and a
GeoTIFF elevation-like raster (UTM zone 47N). All values are invented.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pyogrio.raw
import shapely
from pyproj import Transformer

from geoworkosint.geo import GeoPoint, LocalFrame

CENTRE = GeoPoint(3.139, 101.6869)
UTM = "EPSG:32647"
LANDMARKS = {"tower": (1200.0, 800.0), "mast": (-900.0, 1500.0), "chimney": (300.0, -1700.0)}


def _ll(e, n):
    lat, lon, _ = LocalFrame(CENTRE).to_geodetic(e, n, 0.0)
    return float(lon), float(lat)


def land_polygon_ll():
    outer = [_ll(e, n) for e, n in ((-3000, -3000), (3000, -3000), (3000, 3000), (-3000, 3000), (-3000, -3000))]
    hole = [_ll(e, n) for e, n in ((-500, -500), (500, -500), (500, 500), (-500, 500), (-500, -500))]
    return shapely.Polygon(outer, [hole])


def road_ll():
    return shapely.LineString([_ll(-3000, 2000), _ll(3000, 2000)])


def landmark_points_ll():
    return {k: shapely.Point(_ll(*v)) for k, v in LANDMARKS.items()}


def write_geojson(path: Path, kind: str = "land") -> Path:
    if kind == "land":
        feats = [{"type": "Feature", "properties": {"name": "land", "area_class": 1}, "geometry": json.loads(shapely.to_geojson(land_polygon_ll()))}]
    elif kind == "road":
        feats = [{"type": "Feature", "properties": {"name": "road", "lanes": 2}, "geometry": json.loads(shapely.to_geojson(road_ll()))}]
    else:
        feats = [{"type": "Feature", "properties": {"name": k, "height_m": 40.5}, "geometry": json.loads(shapely.to_geojson(p))}
                 for k, p in landmark_points_ll().items()]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    return path


def _to_utm(geom):
    t = Transformer.from_crs("EPSG:4326", UTM, always_xy=True)
    return shapely.transform(geom, lambda xy: np.column_stack(t.transform(xy[:, 0], xy[:, 1])))


def write_vector(path: Path, driver: str) -> Path:
    geoms = [_to_utm(land_polygon_ll())]
    pyogrio.raw.write(str(path), geometry=np.array([shapely.to_wkb(g) for g in geoms], dtype=object),
                      field_data=[np.array(["land"], dtype=object)], fields=["name"], crs=UTM,
                      geometry_type="Polygon", driver=driver)
    return path


def write_zipped_shapefile(folder: Path) -> Path:
    shp = folder / "land.shp"
    write_vector(shp, "ESRI Shapefile")
    out = folder / "land.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in folder.glob("land.*"):
            if f.suffix != ".zip":
                z.write(f, f.name)
    return out


def write_geotiff(path: Path, size: int = 60, nodata_corner: bool = True) -> Path:
    import rasterio
    from rasterio.transform import from_origin
    t = Transformer.from_crs("EPSG:4326", UTM, always_xy=True)
    cx, cy = t.transform(CENTRE.lon_deg, CENTRE.lat_deg)
    step = 100.0
    west, north = cx - size / 2 * step, cy + size / 2 * step
    xs = west + (np.arange(size) + 0.5) * step
    ys = north - (np.arange(size) + 0.5) * step
    X, Y = np.meshgrid(xs, ys)
    values = (100.0 + (X - cx) / 10.0).astype("float32")     # rises eastwards: 10 m per 100 m
    if nodata_corner:
        values[:5, :5] = -9999.0
    with rasterio.open(path, "w", driver="GTiff", width=size, height=size, count=1, dtype="float32", crs=UTM,
                       transform=from_origin(west, north, step, step), nodata=-9999.0) as ds:
        ds.write(values, 1)
    return path


META = {"title": "Synthetic land layer", "source": "geoworkosint test fixture (invented)", "licence": "CC0-1.0",
        "retrieved_on": "2026-11-30", "positional_accuracy_m": "5"}
