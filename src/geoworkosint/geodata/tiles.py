"""Offline basemaps (GEODATA-05): MBTiles and PMTiles archives on this computer, shown with MapLibre.

Nothing here contacts the internet. An archive is opened read-only, its SHA-256 is computed so that what
was displayed can be named in notes and reports, and a MapLibre style is generated that refers only to
this computer's interface server: no glyphs, sprites or remote sources, so labels are not drawn.

* MBTiles (SQLite, tiles stored in TMS row order) are served tile by tile;
* PMTiles (version 3) are served whole with HTTP range requests, which the vendored ``pmtiles`` script
  reads in the browser; only the header and metadata are parsed here.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .layers import LayerError

RASTER_FORMATS = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
VECTOR_FORMATS = {"pbf": "application/x-protobuf", "mvt": "application/x-protobuf"}
PMTILES_TYPES = {1: "pbf", 2: "png", 3: "jpg", 4: "webp", 5: "avif"}
PMTILES_COMPRESSION = {0: "unknown", 1: "none", 2: "gzip", 3: "brotli", 4: "zstd"}
#: Muted colours for vector layers, chosen to stay readable under the analysis overlays.
PALETTE = ("#94a3b8", "#a8a29e", "#86a789", "#7fa7c9", "#c8a27c", "#b59ab8", "#9ca3af", "#a3b18a")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class TileArchive:
    path: Path
    kind: str                      # "mbtiles" or "pmtiles"
    format: str                    # png, jpg, webp, pbf
    minzoom: int
    maxzoom: int
    bounds: tuple[float, float, float, float]     # west, south, east, north
    name: str
    attribution: str
    vector_layers: list[dict] = field(default_factory=list)
    sha256: str = ""
    size: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _db: sqlite3.Connection | None = field(default=None, repr=False)

    @property
    def is_vector(self) -> bool:
        return self.format in VECTOR_FORMATS

    @property
    def centre(self) -> tuple[float, float]:
        w, s, e, n = self.bounds
        return (w + e) / 2, (s + n) / 2

    def describe(self) -> dict[str, Any]:
        return {"kind": self.kind, "format": self.format, "minzoom": self.minzoom, "maxzoom": self.maxzoom,
                "bounds": list(self.bounds), "centre": list(self.centre), "name": self.name, "attribution": self.attribution,
                "vector_layers": [v.get("id") for v in self.vector_layers], "sha256": self.sha256, "size": self.size,
                "file": self.path.name}

    # ---------------------------------------------------------------- MBTiles
    def tile(self, z: int, x: int, y: int) -> tuple[bytes, dict[str, str]] | None:
        """One MBTiles tile in XYZ numbering, with the headers it needs (or None if absent)."""
        if self.kind != "mbtiles":
            raise LayerError("tiles_kind", "only MBTiles archives are served tile by tile")
        if not (0 <= z <= 30 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return None
        with self._lock:
            row = self._db.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                                   (z, x, (1 << z) - 1 - y)).fetchone()
        if row is None or row[0] is None:
            return None
        data = bytes(row[0])
        headers = {"Content-Type": RASTER_FORMATS.get(self.format) or VECTOR_FORMATS.get(self.format, "application/octet-stream")}
        if data[:2] == b"\x1f\x8b":
            headers["Content-Encoding"] = "gzip"
        return data, headers

    # ---------------------------------------------------------------- PMTiles
    def read_range(self, start: int, end: int) -> bytes:
        """Bytes ``start`` to ``end`` inclusive of a PMTiles archive."""
        if self.kind != "pmtiles":
            raise LayerError("tiles_kind", "only PMTiles archives are served by range")
        with self.path.open("rb") as fh:
            fh.seek(start)
            return fh.read(max(0, end - start + 1))

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None


def open_archive(path: str | Path) -> TileArchive:
    p = Path(path).expanduser()
    if not p.is_file():
        raise LayerError("tiles_missing", "that is not a file")
    with p.open("rb") as fh:
        head = fh.read(16)
    if head.startswith(b"PMTiles"):
        arch = _open_pmtiles(p)
    elif head.startswith(b"SQLite format 3"):
        arch = _open_mbtiles(p)
    else:
        raise LayerError("tiles_format", "not an MBTiles or PMTiles archive")
    arch.sha256, arch.size = file_sha256(p), p.stat().st_size
    return arch


def _open_mbtiles(p: Path) -> TileArchive:
    db = sqlite3.connect(p.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, check_same_thread=False)
    try:
        meta = dict(db.execute("SELECT name, value FROM metadata").fetchall())
        db.execute("SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles LIMIT 1").fetchall()
    except sqlite3.DatabaseError:
        db.close()
        raise LayerError("tiles_format", "the SQLite file has no MBTiles metadata and tiles tables") from None
    fmt = str(meta.get("format", "png")).lower()
    if fmt not in RASTER_FORMATS and fmt not in VECTOR_FORMATS:
        db.close()
        raise LayerError("tiles_format", f"tile format {fmt} is not supported")
    zooms = db.execute("SELECT MIN(zoom_level), MAX(zoom_level) FROM tiles").fetchone()
    try:
        bounds = tuple(float(v) for v in str(meta.get("bounds", "-180,-85.0511,180,85.0511")).split(","))
        assert len(bounds) == 4
    except (ValueError, AssertionError):
        bounds = (-180.0, -85.0511, 180.0, 85.0511)
    layers = []
    if fmt in VECTOR_FORMATS:
        try:
            layers = list(json.loads(meta.get("json", "{}")).get("vector_layers") or [])
        except (json.JSONDecodeError, AttributeError):
            layers = []
    return TileArchive(p, "mbtiles", fmt, int(meta.get("minzoom", zooms[0] or 0)), int(meta.get("maxzoom", zooms[1] or 0)),
                       bounds, str(meta.get("name", p.stem))[:200], str(meta.get("attribution", ""))[:500], layers, _db=db)


def _open_pmtiles(p: Path) -> TileArchive:
    with p.open("rb") as fh:
        h = fh.read(127)
        if len(h) < 127 or h[7] != 3:
            raise LayerError("tiles_format", "only PMTiles version 3 is supported")
        (_, _, meta_off, meta_len, _, _, _, _, _, _, _) = struct.unpack_from("<11Q", h, 8)
        clustered, internal_c, tile_c, tile_type, minz, maxz = struct.unpack_from("<6B", h, 96)
        w, s, e, n = (v / 1e7 for v in struct.unpack_from("<4i", h, 102))
        fh.seek(meta_off)
        raw = fh.read(min(meta_len, 16 * 1024 * 1024))
    if tile_type not in PMTILES_TYPES or tile_type == 5:
        raise LayerError("tiles_format", "unsupported PMTiles tile type")
    if PMTILES_COMPRESSION.get(internal_c) == "gzip":
        raw = gzip.decompress(raw)
    elif PMTILES_COMPRESSION.get(internal_c) not in ("none", "unknown"):
        raise LayerError("tiles_format", "PMTiles internal compression other than gzip is not supported")
    try:
        meta = json.loads(raw or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        meta = {}
    return TileArchive(p, "pmtiles", PMTILES_TYPES[tile_type], minz, maxz, (w, s, e, n), str(meta.get("name", p.stem))[:200],
                       str(meta.get("attribution", ""))[:500], list(meta.get("vector_layers") or []))


def style(arch: TileArchive, base_url: str, archive_id: str) -> dict:
    """A MapLibre style for ``arch``, whose sources point only at ``base_url`` (this computer)."""
    if not base_url.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise LayerError("tiles_origin", "basemaps are served from this computer only")
    root = f"{base_url}/api/basemaps/{archive_id}"
    src: dict[str, Any] = {"minzoom": arch.minzoom, "maxzoom": arch.maxzoom, "bounds": list(arch.bounds),
                           "attribution": arch.attribution}
    if arch.kind == "pmtiles":
        src["url"] = f"pmtiles://{root}/archive"
    else:
        src["tiles"] = [f"{root}/tiles/{{z}}/{{x}}/{{y}}"]
    layers: list[dict] = [{"id": "background", "type": "background", "paint": {"background-color": "#f4f4f2"}}]
    if arch.is_vector:
        src["type"] = "vector"
        for i, vl in enumerate(arch.vector_layers):
            lid, colour = str(vl.get("id")), PALETTE[i % len(PALETTE)]
            layers += [
                {"id": f"{lid}-fill", "type": "fill", "source": "basemap", "source-layer": lid,
                 "filter": ["==", ["geometry-type"], "Polygon"], "paint": {"fill-color": colour, "fill-opacity": 0.35}},
                {"id": f"{lid}-line", "type": "line", "source": "basemap", "source-layer": lid,
                 "paint": {"line-color": colour, "line-width": 1}},
                {"id": f"{lid}-point", "type": "circle", "source": "basemap", "source-layer": lid,
                 "filter": ["==", ["geometry-type"], "Point"], "paint": {"circle-color": colour, "circle-radius": 2}}]
    else:
        src.update({"type": "raster", "tileSize": 256})
        layers.append({"id": "basemap", "type": "raster", "source": "basemap"})
    w, s, e, n = arch.bounds
    return {"version": 8, "name": arch.name, "sources": {"basemap": src}, "layers": layers,
            "center": [(w + e) / 2, (s + n) / 2], "zoom": max(arch.minzoom, min(arch.maxzoom, 12)),
            "metadata": {"geoworkosint:sha256": arch.sha256, "geoworkosint:file": arch.path.name, "geoworkosint:kind": arch.kind}}


def style_urls(doc: Any) -> list[str]:
    """Every URL in a style (for checking that nothing points off this computer)."""
    found: list[str] = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            if k in ("url", "glyphs", "sprite") and isinstance(v, str):
                found.append(v)
            elif k == "tiles" and isinstance(v, list):
                found += [str(t) for t in v]
            else:
                found += style_urls(v)
    elif isinstance(doc, list):
        for v in doc:
            found += style_urls(v)
    return found
