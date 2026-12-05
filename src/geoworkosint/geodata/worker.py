"""Out-of-process reader for reference geodata (pyogrio and rasterio, which bundle GDAL).

Run as ``python -I worker.py <kind> <path>``; prints one JSON document. ``kind`` is ``vector``,
``raster_info`` or ``raster_sample`` (which also reads ``points.json`` beside the file: a list of
[longitude, latitude] pairs in WGS84 degrees).

Parsing map files in a separate process keeps a crash or exploit away from the application (principle
P10). Only named GDAL drivers are allowed, chosen from the file's extension, so a file cannot make GDAL
open other files or network resources (as a VRT can). Coordinates leave this process as decimal strings
in WGS84 longitude and latitude; nothing here imports the application.
"""

import json
import math
import os
import sys

VECTOR_DRIVERS = {".geojson": "GeoJSON", ".json": "GeoJSON", ".gpkg": "GPKG", ".fgb": "FlatGeobuf", ".zip": "ESRI Shapefile"}
RASTER_DRIVERS = {".tif": "GTiff", ".tiff": "GTiff"}
MAX_FEATURES = 200_000
MAX_PIXELS = 100_000_000
PLACES = 7  # about 1 cm in latitude

os.environ.setdefault("GDAL_HTTP_TIMEOUT", "1")
os.environ["CPL_VSIL_CURL_ALLOWED_EXTENSIONS"] = ".none"
os.environ["GDAL_DISABLE_READDIR_ON_OPEN"] = "EMPTY_DIR"


class Refused(Exception):
    pass


def num(x, places=PLACES):
    x = float(x)
    if not math.isfinite(x):
        return None
    text = format(round(x, places), "." + str(places) + "f").rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def coords(value):
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], (int, float)):
            return [num(v) for v in value[:2]]
        return [coords(v) for v in value]
    raise Refused("unexpected coordinate structure")


def prop(value):
    if value is None or isinstance(value, (bool, str)):
        return value[:2000] if isinstance(value, str) else value
    if isinstance(value, int):
        return value if abs(value) <= 2 ** 53 - 1 else str(value)
    if isinstance(value, float):
        return num(value, 9)
    try:
        import numpy as np
        if isinstance(value, np.generic):
            return prop(value.item())
    except ImportError:
        pass
    return str(value)[:2000]


def crs_info(crs):
    if crs is None:
        return None
    from pyproj import CRS
    c = CRS.from_user_input(crs)
    return {"name": c.name, "epsg": c.to_epsg(), "wkt": c.to_wkt()}


def vector(path):
    import numpy as np
    import pyogrio
    import shapely
    from pyproj import Transformer

    ext = os.path.splitext(path)[1].lower()
    if ext not in VECTOR_DRIVERS:
        raise Refused("unsupported vector format " + ext)
    driver = VECTOR_DRIVERS[ext]
    source = "/vsizip/" + path if ext == ".zip" else path
    layers = pyogrio.list_layers(source)
    if len(layers) == 0:
        raise Refused("no layers")
    layer = str(layers[0][0])
    info = pyogrio.read_info(source, layer=layer)
    if int(info.get("features") or 0) > MAX_FEATURES:
        raise Refused("too many features")
    meta, _fids, geometry, fields = pyogrio.raw.read(source, layer=layer, max_features=MAX_FEATURES + 1)
    if geometry is None:
        raise Refused("no geometry column")
    geoms = shapely.from_wkb(geometry)
    crs = meta.get("crs")
    assumed = False
    if crs is None:
        if driver != "GeoJSON":
            raise Refused("the layer does not state its coordinate reference system")
        crs, assumed = "EPSG:4326", True   # RFC 7946: GeoJSON is WGS84 longitude and latitude
    src = crs_info(crs)
    if src["epsg"] != 4326:
        t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        geoms = shapely.transform(geoms, lambda xy: np.column_stack(t.transform(xy[:, 0], xy[:, 1])))
    names = [] if meta.get("fields") is None else list(meta["fields"])
    features, invalid = [], 0
    for k, g in enumerate(geoms):
        if g is None or shapely.is_empty(g):
            continue
        if not shapely.is_valid(g):
            invalid += 1
        gj = json.loads(shapely.to_geojson(g))
        features.append({"id": str(k), "geometry": {"type": gj["type"], "coordinates": coords(gj["coordinates"])} if gj["type"] != "GeometryCollection" else None,
                         "properties": {str(n): prop(fields[i][k]) for i, n in enumerate(names)}})
    features = [f for f in features if f["geometry"] is not None]
    valid = [g for g in geoms if g is not None and not shapely.is_empty(g)]
    b = shapely.total_bounds(np.array(valid, dtype=object)) if valid else [0, 0, 0, 0]
    return {"kind": "vector", "driver": driver, "layer": layer, "layers_in_file": len(layers),
            "source_crs": {"name": src["name"], "epsg": src["epsg"], "wkt": src["wkt"]}, "crs_assumed": assumed,
            "geometry_type": str(meta.get("geometry_type")), "feature_count": len(features), "invalid_geometries": invalid,
            "bounds": {"west": num(b[0]), "south": num(b[1]), "east": num(b[2]), "north": num(b[3])}, "features": features}


def _open_raster(path):
    import rasterio
    ext = os.path.splitext(path)[1].lower()
    if ext not in RASTER_DRIVERS:
        raise Refused("unsupported raster format " + ext)
    ds = rasterio.open(path, driver=RASTER_DRIVERS[ext])
    if ds.driver != "GTiff":
        ds.close()
        raise Refused("not a GeoTIFF")
    if ds.width * ds.height > MAX_PIXELS:
        ds.close()
        raise Refused("raster too large")
    if ds.crs is None:
        ds.close()
        raise Refused("the raster does not state its coordinate reference system")
    return ds


def raster_info(path):
    import numpy as np
    from rasterio.warp import transform_bounds
    with _open_raster(path) as ds:
        band = ds.read(1, masked=True)
        w, s, e, n = transform_bounds(ds.crs, "EPSG:4326", *ds.bounds, densify_pts=21)
        src = crs_info(ds.crs.to_wkt())
        stats = {"min": None, "max": None, "mean": None}
        if band.count():
            stats = {"min": num(band.min(), 6), "max": num(band.max(), 6), "mean": num(band.mean(), 6)}
        return {"kind": "raster", "driver": ds.driver, "source_crs": {"name": src["name"], "epsg": src["epsg"], "wkt": src["wkt"]},
                "width": ds.width, "height": ds.height, "bands": ds.count, "dtype": str(ds.dtypes[0]),
                "nodata": None if ds.nodata is None else num(ds.nodata, 6),
                "transform": [num(v, 9) for v in list(ds.transform)[:6]], "valid_pixels": int(band.count()),
                "bounds": {"west": num(w), "south": num(s), "east": num(e), "north": num(n)}, "band1": stats,
                "unit_hint": str(ds.units[0] or "") if ds.units else ""}


def raster_sample(path):
    import numpy as np
    from pyproj import Transformer
    pts_path = os.path.join(os.path.dirname(path), "points.json")
    with open(pts_path, encoding="utf-8") as fh:
        pts = json.load(fh)
    if not isinstance(pts, list) or len(pts) > 1_000_000:
        raise Refused("bad points")
    with _open_raster(path) as ds:
        t = Transformer.from_crs("EPSG:4326", ds.crs.to_wkt(), always_xy=True)
        xs, ys = t.transform([float(p[0]) for p in pts], [float(p[1]) for p in pts])
        out = []
        nodata = ds.nodata
        for (v,), x, y in zip(ds.sample(zip(xs, ys), indexes=[1], masked=True), xs, ys):
            r, c = ds.index(x, y)
            inside = 0 <= r < ds.height and 0 <= c < ds.width
            masked = bool(np.ma.is_masked(v)) or (nodata is not None and float(v) == float(nodata))
            out.append(num(v, 6) if inside and not masked else None)
        return {"kind": "raster_sample", "values": out}


def raster_grid(path):
    """Band 1 resampled (bilinearly) onto a square grid in a local east-north frame described by
    ``grid.json`` beside the file: {lat_0, lon_0, half_width_m, step_m}. Values outside the raster or
    with no data are NaN. Returned as base64 little-endian float32, rows from south to north."""
    import base64
    import numpy as np
    from pyproj import Transformer
    with open(os.path.join(os.path.dirname(path), "grid.json"), encoding="utf-8") as fh:
        g = json.load(fh)
    lat0, lon0, half, step = (float(g[k]) for k in ("lat_0", "lon_0", "half_width_m", "step_m"))
    k = int(round(half / step))
    if not (0 < step and 0 < k <= 2000):
        raise Refused("bad grid")
    axis = np.arange(-k, k + 1) * step
    E, N = np.meshgrid(axis, axis)
    local = Transformer.from_pipeline(
        "+proj=pipeline +step +proj=axisswap +order=2,1 +step +proj=unitconvert +xy_in=deg +xy_out=rad "
        "+step +proj=cart +ellps=WGS84 +step +proj=topocentric +ellps=WGS84 "
        "+lat_0=" + repr(lat0) + " +lon_0=" + repr(lon0) + " +h_0=0.0")
    lat, lon, _ = local.transform(E.ravel(), N.ravel(), np.zeros(E.size), direction="INVERSE")
    with _open_raster(path) as ds:
        band = ds.read(1).astype("float64")
        if ds.nodata is not None:
            band[band == ds.nodata] = np.nan
        to_r = Transformer.from_crs("EPSG:4326", ds.crs.to_wkt(), always_xy=True)
        x, y = to_r.transform(np.asarray(lon), np.asarray(lat))
        inv = ~ds.transform
        col, row = inv * (np.asarray(x), np.asarray(y))
        col, row = np.asarray(col) - 0.5, np.asarray(row) - 0.5      # pixel centres
        c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
        fc, fr = col - c0, row - r0
        h, w = band.shape
        inside = (c0 >= 0) & (r0 >= 0) & (c0 + 1 < w) & (r0 + 1 < h)
        out = np.full(col.shape, np.nan)
        c0i, r0i = np.where(inside, c0, 0), np.where(inside, r0, 0)
        v = (band[r0i, c0i] * (1 - fc) * (1 - fr) + band[r0i, c0i + 1] * fc * (1 - fr)
             + band[r0i + 1, c0i] * (1 - fc) * fr + band[r0i + 1, c0i + 1] * fc * fr)
        out[inside] = v[inside]
        unit = str(ds.units[0] or "") if ds.units else ""
    data = out.astype("<f4").tobytes()
    return {"kind": "raster_grid", "size": 2 * k + 1, "values_b64": base64.b64encode(data).decode("ascii"), "unit_hint": unit}


if __name__ == "__main__":
    kind, target = sys.argv[1], sys.argv[2]
    try:
        result = {"vector": vector, "raster_info": raster_info, "raster_sample": raster_sample, "raster_grid": raster_grid}[kind](target)
    except Refused as exc:
        sys.stdout.buffer.write(json.dumps({"refused": str(exc)}).encode("ascii"))
        sys.exit(3)
    # Bytes, not text: on Windows the text stream uses the console code page, which would garble any
    # non-ASCII character (a degree sign in a coordinate system's description is enough).
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=True, sort_keys=True).encode("ascii"))
