"""Everything the interface can do, as plain functions that return JSON-ready values.

The server (``ui.server``) only routes requests here, so the same functions can be called from tests or
the command line. Inspection reads cases without opening them. Since Phase 9 a case can also be opened for
work (``CaseSessions``): with the person's own signing key, every action is recorded in the ledger under
their name and checked against their roles there (UI-08), exactly as from Python.
"""

from __future__ import annotations

import importlib.metadata as md
import platform
import sys
import threading
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .. import CURRENT_PHASE, __version__
from ..geo import GeoPoint, LocalFrame, decimal_str, direct, inverse
from ..geo.frames import FrameError
from ..infer.fusion import ENGINE_VERSION
from ..modules import MODULES, GeometryModule
from ..sim import generate
from ..sim.calibration import run_combined_calibration
from ..sim.scenario import GEOMETRY_DEFAULTS, Scenario, load_scenario
from . import i18n

M1 = GeometryModule()
MAX_SEEDS = 2000


class ApiError(Exception):
    """A request the API refuses. ``code`` is translated in the interface (``error.<code>``)."""

    def __init__(self, code: str, message: str, status: int = 400, **params: Any):
        super().__init__(message)
        self.code, self.message, self.status, self.params = code, message, status, params

    def as_dict(self) -> dict:
        return {"error": self.code, "message": self.message, "params": self.params}


def _num(value: Any, name: str, lo: float | None = None, hi: float | None = None) -> float:
    try:
        x = float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        raise ApiError("not_a_number", f"{name} is not a number", field=name) from None
    if not np.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ApiError("out_of_range", f"{name} is out of range", field=name, lo=lo, hi=hi)
    return x


# --------------------------------------------------------------------------- about
def _version(dist: str) -> str | None:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return None


def about() -> dict:
    import pyproj

    from ..extract import tools
    found = []
    for name, exe, args in (("exiftool", "exiftool", ("-ver",)), ("ffprobe", "ffprobe", ("-version",)),
                            ("mediainfo", "mediainfo", ("--Version",))):
        info = tools.discover(name, exe, args)
        found.append({"name": name, "found": info is not None,
                      "version": info.version if info else None, "path": info.path if info else None,
                      "sha256": info.binary_sha256 if info else None,
                      "launcher": info.launcher.record() | {"path": info.launcher.path} if info and info.launcher else None})
    return {
        "application": "geoworkosint", "version": __version__, "phase": CURRENT_PHASE,
        "python": platform.python_version(), "platform": platform.platform(),
        "libraries": {"geographiclib": _version("geographiclib"), "pyproj": _version("pyproj"),
                      "proj": pyproj.proj_version_str, "numpy": _version("numpy"), "cryptography": _version("cryptography")},
        "tools": found,
        "modules": [{"name": m.name, "version": m.version, "method_card": m.method_card} for m in (cls() for cls in MODULES.values())],
        "engine": ENGINE_VERSION,
    }


# --------------------------------------------------------------------------- geodesy calculator
def geodesic_inverse(body: dict) -> dict:
    try:
        p = GeoPoint(_num(body.get("lat1"), "lat1", -90, 90), _num(body.get("lon1"), "lon1", -180, 180))
        q = GeoPoint(_num(body.get("lat2"), "lat2", -90, 90), _num(body.get("lon2"), "lon2", -180, 180))
    except FrameError as exc:
        raise ApiError("position_invalid", str(exc)) from None
    line = inverse(p, q)
    return {"distance_m": decimal_str(line.distance_m, 3), "azimuth1_deg": decimal_str(line.azimuth1_deg, 6),
            "azimuth2_deg": decimal_str(line.azimuth2_deg, 6),
            "frames": {"position": "WGS84 (EPSG:4326)", "azimuth": "true_north", "distance": "metre, ellipsoid"}}


def geodesic_direct(body: dict) -> dict:
    p = GeoPoint(_num(body.get("lat"), "lat", -90, 90), _num(body.get("lon"), "lon", -180, 180))
    q, azi2 = direct(p, _num(body.get("azimuth"), "azimuth", -360, 360), _num(body.get("distance"), "distance", 0, 20_000_000))
    return {"lat_deg": decimal_str(q.lat_deg, 9), "lon_deg": decimal_str(q.lon_deg, 9), "azimuth2_deg": decimal_str(azi2, 6)}


# --------------------------------------------------------------------------- scenarios
SCENARIO_FIELDS = {"mode": ("resection", "intersection"), "frame": ("true_north", "image_axes"),
                   "metadata": ("yes", "no"), "force_tamper": ("none", "genuine", "tampered")}
PRIOR_OPTIONS = ("uniform", "demo_land")
#: Generators the workbench and calibration offer. The M1 and M0 settings apply to "combined" only; the others
#: use their generator's defaults (M2 solar, M3 terrain, M4 acoustic, M5 Doppler).
WORKBENCH_GENERATORS = ("combined", "solar", "terrain", "acoustic", "doppler", "tracks")


def _generator(body: dict) -> str:
    g = body.get("generator", "combined")
    if g not in WORKBENCH_GENERATORS:
        raise ApiError("out_of_range", f"generator must be one of {WORKBENCH_GENERATORS}", field="generator")
    return g


def _scenario_params(body: dict) -> tuple[int, dict]:
    seed = body.get("seed", 1)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 53:
        raise ApiError("seed_invalid", "seed must be a whole number from 0")
    raw = body.get("params") or {}
    p: dict[str, Any] = {}
    for k, allowed in SCENARIO_FIELDS.items():
        if k in raw:
            if raw[k] not in allowed:
                raise ApiError("out_of_range", f"{k} must be one of {allowed}", field=k)
            p[k] = raw[k]
    limits = {"points": (2, 30), "min_distance_m": (10, 100_000), "max_distance_m": (10, 100_000),
              "sigma_deg": (0.01, 30), "outlier_probability": (0, 0.5), "point_sigma_m": (0, 1000),
              "metadata_sigma_m": (1, 10_000), "tamper_probability": (0.001, 0.999)}
    for k, (lo, hi) in limits.items():
        if k in raw:
            x = _num(raw[k], k, lo, hi)
            p[k] = int(x) if k == "points" else decimal_str(x, 6)
    if p.get("frame") == "image_axes" and p.get("mode", "resection") != "resection":
        raise ApiError("relative_needs_resection", "image-axes bearings are only used for resection")
    lo_d = float(p.get("min_distance_m", GEOMETRY_DEFAULTS["min_distance_m"]))
    hi_d = float(p.get("max_distance_m", GEOMETRY_DEFAULTS["max_distance_m"]))
    if lo_d > hi_d:
        raise ApiError("distance_order", "the smallest distance is larger than the largest")
    return seed, p


def _round_list(a: np.ndarray, places: int) -> list:
    return np.round(np.asarray(a, dtype=float), places).ravel().tolist()


def _segments(geom) -> list[list[float]]:
    """Boundary segments of a shapely geometry in local metres, rounded for drawing."""
    import shapely
    segs = []
    for line in shapely.get_parts(shapely.boundary(geom)) if geom.geom_type in ("Polygon", "MultiPolygon") else shapely.get_parts(geom):
        xy = np.asarray(line.coords)
        for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:]):
            segs.append([round(float(x0), 2), round(float(y0), 2), round(float(x1), 2), round(float(y1), 2)])
    return segs


def _region_outline(post, mask) -> list[list[float]]:
    import shapely
    e, n = post.cells.enu()
    h = post.cells.size_m / 2
    boxes = shapely.box(e[mask] - h[mask], n[mask] - h[mask], e[mask] + h[mask], n[mask] + h[mask])
    return _segments(shapely.union_all(boxes, grid_size=0.01))


def _layer_segments(layer: dict, frame: LocalFrame) -> list[list[float]]:
    import shapely

    from ..geodata.priors import layer_geometries
    segs = []
    for g in layer_geometries(layer):
        def proj(xy):
            e, n, _ = frame.to_enu(xy[:, 1], xy[:, 0], 0.0)
            return np.column_stack([e, n])
        segs += _segments(shapely.transform(g, proj))
    return segs


def _priors_for(option: str, sc: Scenario):
    """The interface's prior choices: none, or the invented land-and-lake layer around the region."""
    from ..infer import UniformPrior
    if option == "uniform":
        return [UniformPrior()], None
    if option != "demo_land":
        raise ApiError("out_of_range", "unknown prior", field="prior")
    import hashlib

    from geoworkosint_verifier.canonical import canonicalize

    from ..geodata.demo import land_with_lake
    from ..geodata.priors import MaskPrior
    reg = sc.truth["region"]
    half = float(reg["half_width_m"])
    layer = land_with_lake(GeoPoint(float(reg["lat_deg"]), float(reg["lon_deg"])), half * 0.8, (half * 0.25, -half * 0.15), half * 0.2)
    sha = hashlib.sha256(canonicalize(layer)).hexdigest()
    return [UniformPrior(), MaskPrior(layer, sha, leak="0.01")], layer


def scenario_view(sc: Scenario, prior: str = "uniform") -> dict:
    """A scenario for the interface: observations, issues, the adaptive posterior and its diagnostics.

    Drawing coordinates are metres east and north of the centre of the analysis region; positions are
    also given as WGS84 decimals. The truth is included (the interface hides it until asked).
    """
    from ..infer.diagnostics import run_all
    from ..infer.regions import credible_region, map_point, summarise, truth_level
    from ..sim.calibration import infer_any, scenario_constraints
    obs = sc.observations
    meta_obs = [o for o in obs if o["kind"] == "promoted_metadata"]
    constraints = scenario_constraints(sc)
    issues = [i.as_dict() | {"module": c.module.name} for c in constraints for i in c.module.validate_inputs(c.observations, c.params)]
    reg = sc.truth["region"]
    origin = GeoPoint(float(reg["lat_deg"]), float(reg["lon_deg"]))
    frame = LocalFrame(origin)

    def en(rec):
        g = GeoPoint.from_record(rec)
        e, n, _ = frame.to_enu(g.lat_deg, g.lon_deg)
        return float(e), float(n)

    points = []
    for o in obs:
        if o["kind"] == "position":
            x, y = en(o["value"])
            points.append({"id": o["value"]["point_id"], "x": x, "y": y, "lat_deg": o["value"]["lat_deg"],
                           "lon_deg": o["value"]["lon_deg"], "sigma_m": o["uncertainty"].get("sigma")})
    bearings = [{"id": o["value"]["point_id"], "azimuth_deg": o["value"]["azimuth_deg"], "sigma_deg": o["uncertainty"].get("sigma"),
                 "frame": o["reference_frame"]["angle"]} for o in obs if o["kind"] == "bearing"]
    metadata = []
    for o in meta_obs:
        x, y = en(o["value"])
        metadata.append({"x": x, "y": y, "lat_deg": o["value"]["lat_deg"], "lon_deg": o["value"]["lon_deg"],
                         "sigma_m": o["uncertainty"]["sigma"], "tamper_probability": o["tamper_probability"]})
    tracks, sightings = [], []
    tp = [o for o in obs if o["kind"] == "track_point"]
    if tp:
        from ..modules.m6_tracks import TracksModule
        by: dict[str, list] = {}
        for o in tp:
            v = o["value"]
            by.setdefault(v["track_id"], []).append((float(v["time_s"]), float(v["lat_deg"]), float(v["lon_deg"]), float(o["uncertainty"]["sigma"]), 0))
        for tid, pts in sorted(by.items()):
            pts.sort()
            xy = [en({"lat_deg": a, "lon_deg": b}) for _, a, b, _, _ in pts]
            tracks.append({"id": tid, "segments": [[*xy[k], *xy[k + 1]] for k in range(len(xy) - 1)]})
        for o in obs:
            if o["kind"] == "platform_sighting" and o["value"]["track_id"] in by:
                v = o["value"]
                la, lo, _ = TracksModule.platform_at(sorted(by[v["track_id"]]), [float(v["time_s"])], 0.5)
                x, y = en({"lat_deg": float(la[0]), "lon_deg": float(lo[0])})
                sightings.append({"id": v["track_id"], "x": x, "y": y, "time_s": v["time_s"], "bearing_deg": v.get("bearing_deg"),
                                  "range_m": v.get("range_m"), "max_range_m": v.get("max_range_m")})
    tx, ty = en(sc.truth["unknown"])
    out: dict[str, Any] = {
        "scenario_id": sc.scenario_id, "generator": sc.generator, "seed": sc.seed, "params": sc.params, "module_params": sc.module_params,
        "origin": origin.to_record(), "half_width_m": reg["half_width_m"], "points": points, "bearings": bearings,
        "metadata": metadata, "tracks": tracks, "sightings": sightings, "issues": issues, "observations": obs, "file": sc.to_bytes().decode("utf-8"), "prior": prior,
        "truth": {"x": tx, "y": ty, **sc.truth["unknown"], "heading_deg": sc.truth.get("heading_deg"),
                  "forged": sc.noise.get("force") == "tampered"},
    }
    if any(i["level"] == "error" for i in issues):
        return out
    priors, layer = _priors_for(prior, sc)
    post = infer_any(sc, priors=priors)
    p = post.probabilities
    dens = p / post.cells.area_m2
    e, n = post.cells.enu()
    keep = dens >= dens.max() * 1e-4          # cells too faint to see are not sent
    best = map_point(post)
    bx, by, _ = frame.to_enu(best.lat_deg, best.lon_deg)
    truth = GeoPoint.from_record(sc.truth["unknown"])
    cell = post.cells.locate_point(truth)
    summary = summarise(post)
    out["fit"] = {
        "cells": {"x": _round_list(e[keep], 2), "y": _round_list(n[keep], 2), "size": _round_list(post.cells.size_m[keep], 3),
                  "value": _round_list(dens[keep] / dens.max(), 5), "total": int(p.size)},
        "outline50": _region_outline(post, credible_region(post, 0.5)),
        "outline95": _region_outline(post, credible_region(post, 0.95)),
        "map": {"x": float(bx), "y": float(by), **best.to_record(), "error_m": decimal_str(inverse(best, truth).distance_m, 1)},
        "area_m2": {r["level"]: r["area_m2"] for r in summary["regions"]},
        "truth_level": None if cell < 0 else decimal_str(truth_level(post, cell), 4),
        "grid": post.cells.describe(), "digest": summary["posterior_sha256"], "prior": post.prior_record(),
        "constraints": [c.describe() for c in post.constraints], "diagnostics": run_all(post),
        "layer": None if layer is None else {"title": layer["title"], "licence": layer["licence"], "segments": _layer_segments(layer, frame)},
    }
    out["fit"]["geojson"] = _geo_overlay(post, frame, {"0.5": out["fit"]["outline50"], "0.95": out["fit"]["outline95"]},
        [{"role": "point", "label": q["id"], "lat_deg": q["lat_deg"], "lon_deg": q["lon_deg"]} for q in points]
        + [{"role": "map", "label": "", "lat_deg": best.lat_deg, "lon_deg": best.lon_deg},
           {"role": "truth", "label": "", "lat_deg": truth.lat_deg, "lon_deg": truth.lon_deg}])
    return out


def scenario_generate(body: dict) -> dict:
    seed, params = _scenario_params(body)
    gen = _generator(body)
    prior = body.get("prior", "uniform")
    if prior not in PRIOR_OPTIONS:
        raise ApiError("out_of_range", "unknown prior", field="prior")
    return scenario_view(generate(gen, seed, params if gen == "combined" else {}), prior)


def scenario_open(body: dict) -> dict:
    """Open a scenario file's text (as downloaded earlier); its identifier is checked."""
    text = body.get("file")
    if not isinstance(text, str) or len(text) > 5_000_000:
        raise ApiError("file_invalid", "no scenario file given")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "s.json"
        path.write_text(text, encoding="utf-8")
        try:
            sc = load_scenario(path)
        except (ValueError, TypeError, KeyError) as exc:
            raise ApiError("file_invalid", str(exc)) from None
    if sc.generator not in WORKBENCH_GENERATORS:
        raise ApiError("file_invalid", "this scenario was made by an earlier version; generate it again")
    prior = body.get("prior", "uniform")
    if prior not in PRIOR_OPTIONS:
        raise ApiError("out_of_range", "unknown prior", field="prior")
    return scenario_view(sc, prior)


# --------------------------------------------------------------------------- offline basemaps
class Basemaps:
    """Basemap archives opened in this session, each under an unguessable identifier."""

    MAX_OPEN = 8

    def __init__(self) -> None:
        self._open: dict[str, Any] = {}
        self._lock = threading.Lock()

    def open(self, body: dict) -> dict:
        import secrets

        from ..geodata.layers import LayerError
        from ..geodata.tiles import open_archive
        raw = body.get("path")
        if not isinstance(raw, str) or not raw.strip():
            raise ApiError("path_missing", "no file given")
        try:
            arch = open_archive(raw.strip())
        except LayerError as exc:
            raise ApiError(exc.code, str(exc)) from None
        with self._lock:
            for key, other in list(self._open.items()):     # the same file opened again keeps its identifier
                if other.sha256 == arch.sha256 and other.path == arch.path:
                    arch.close()
                    return {"id": key, **other.describe()}
            if len(self._open) >= self.MAX_OPEN:
                oldest = next(iter(self._open))
                self._open.pop(oldest).close()
            key = secrets.token_urlsafe(12)
            self._open[key] = arch
        return {"id": key, **arch.describe()}

    def get(self, key: str):
        with self._lock:
            arch = self._open.get(key)
        if arch is None:
            raise ApiError("basemap_unknown", "that basemap is not open", 404)
        return arch

    def list(self) -> list[dict]:
        with self._lock:
            return [{"id": k, **a.describe()} for k, a in self._open.items()]

    def style(self, key: str, base_url: str) -> dict:
        from ..geodata.layers import LayerError
        from ..geodata.tiles import style
        try:
            return style(self.get(key), base_url, key)
        except LayerError as exc:
            raise ApiError(exc.code, str(exc)) from None


# --------------------------------------------------------------------------- media (read-only measuring)
class Media:
    """Images and videos opened for measuring in this session. Nothing is written to a case here: the
    measurements are downloaded as a file and recorded with ``media.measure.record_measurement_file``."""

    MAX_BYTES = 500 * 1024 * 1024
    MAX_OPEN = 8

    def __init__(self) -> None:
        self._open: dict[str, dict] = {}
        self._frames: dict[tuple[str, int], bytes] = {}
        self._tracks: dict[tuple[str, int], Any] = {}
        self._lock = threading.Lock()

    def open(self, body: dict) -> dict:
        import hashlib
        import secrets

        from ..media.frames import MediaError, frame_index
        raw = body.get("path")
        if not isinstance(raw, str) or not raw.strip():
            raise ApiError("path_missing", "no file given")
        path = Path(raw.strip()).expanduser()
        if not path.is_file():
            raise ApiError("path_not_file", "that is not a file", path=str(path))
        if path.stat().st_size > self.MAX_BYTES:
            raise ApiError("file_too_large", "the file is larger than 500 MB")
        data = path.read_bytes()
        from ..media.audio import audio_info
        try:
            index = frame_index(data, path.name)
        except MediaError as exc:
            if exc.code != "no_video":
                raise ApiError(exc.code, str(exc)) from None
            index = {"frames": [], "width": None, "height": None, "frame_rate": None}
        try:
            audio = audio_info(data, path.name)["streams"]
        except MediaError as exc:
            if not index["frames"]:
                raise ApiError(exc.code, str(exc)) from None
            audio = []
        sha = hashlib.sha256(data).hexdigest()
        info = {"name": path.name, "sha256": sha, "size": len(data), "frames": len(index["frames"]), "width": index["width"],
                "height": index["height"], "frame_rate": index.get("frame_rate"), "audio": audio,
                "times": [f["time_s"] for f in index["frames"][:20_000]], "keys": [i for i, f in enumerate(index["frames"][:20_000]) if f["key"]]}
        with self._lock:
            for key, other in self._open.items():
                if other["info"]["sha256"] == sha:
                    return {"id": key, **other["info"]}
            if len(self._open) >= self.MAX_OPEN:
                old = next(iter(self._open))
                self._open.pop(old)
                self._frames = {k: v for k, v in self._frames.items() if k[0] != old}
                self._tracks = {k: v for k, v in self._tracks.items() if k[0] != old}
            key = secrets.token_urlsafe(12)
            self._open[key] = {"data": data, "info": info}
        return {"id": key, **info}

    def frame(self, key: str, n: int) -> bytes:
        from ..media.frames import MediaError, extract_frame
        with self._lock:
            item = self._open.get(key)
            cached = self._frames.get((key, n))
        if item is None:
            raise ApiError("media_unknown", "that file is no longer open", 404)
        if cached is not None:
            return cached
        if not 0 <= n < item["info"]["frames"]:
            raise ApiError("frame_invalid", "no such frame", 404)
        try:
            png, _ = extract_frame(item["data"], item["info"]["name"], n)
        except MediaError as exc:
            raise ApiError(exc.code, str(exc)) from None
        with self._lock:
            if len(self._frames) > 16:
                self._frames.pop(next(iter(self._frames)))
            self._frames[(key, n)] = png
        return png

    def describe(self, key: str) -> dict:
        with self._lock:
            item = self._open.get(key)
        if item is None:
            raise ApiError("media_unknown", "that file is no longer open", 404)
        return item["info"]

    def track(self, key: str, rate: int = 16000):
        """The decoded sound of an open file (cached), on the file's own clock."""
        from ..media.audio import audio_track
        from ..media.frames import MediaError
        with self._lock:
            item = self._open.get(key)
            cached = self._tracks.get((key, rate))
        if item is None:
            raise ApiError("media_unknown", "that file is no longer open", 404)
        if cached is not None:
            return cached
        if not item["info"].get("audio"):
            raise ApiError("no_audio", "the file has no sound")
        try:
            tr = audio_track(item["data"], item["info"]["name"], rate=rate)
        except MediaError as exc:
            raise ApiError(exc.code, str(exc)) from None
        with self._lock:
            self._tracks[(key, rate)] = tr
        return tr


def _body_num(body: dict, key: str, default=None, lo=None, hi=None):
    v = body.get(key, default)
    if v is None or v == "":
        return default
    try:
        x = float(Decimal(str(v)))
    except (InvalidOperation, ValueError):
        raise ApiError("not_a_number", f"{key} is not a number") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ApiError("value_range", f"{key} is out of range")
    return x


def audio_view(body: dict, media: Media) -> dict:
    """Waveform, spectrogram and proposed onsets of an open file, for a time span on its clock."""
    from ..media.audio import detect_onsets, envelope, spectrogram
    tr = media.track(str(body.get("id", "")))
    start = _body_num(body, "start_s", tr.t0)
    end = _body_num(body, "end_s", tr.t0 + tr.duration)
    start, end = max(tr.t0, start), min(tr.t0 + tr.duration, end)
    if end - start < 0.01:
        raise ApiError("window_short", "the span is too short")
    env = envelope(tr, int(_body_num(body, "bins", 1600, 50, 5000)), start, end)
    sp = spectrogram(tr, 512, start_s=start, end_s=end, max_frames=600)
    keep = sp["freq_hz"] <= _body_num(body, "fmax", 4000, 100, tr.rate / 2)
    db = sp["db"][:, keep]
    lo = float(np.median(db)) + 6.0                         # the typical background, plus a margin, is left clear
    norm = np.clip((db - lo) / 50.0, 0, 1)                  # 50 dB of range above it
    onsets = detect_onsets(tr, start_s=start, end_s=end, ratio=_body_num(body, "ratio", 10, 2, 1000))
    r6 = lambda a: [round(float(x), 6) for x in a]
    return {"t0": round(tr.t0, 6), "duration": round(tr.duration, 6), "rate": tr.rate, "start_s": round(start, 6), "end_s": round(end, 6),
            "envelope": {"time_s": r6(env["time_s"]), "min": r6(env["min"]), "max": r6(env["max"])},
            "spectrogram": {"time_s": r6(sp["time_s"]), "freq_hz": r6(sp["freq_hz"][keep]), "rows": int(keep.sum()), "cols": int(db.shape[0]),
                            "values": [round(float(x), 4) for x in norm.T.ravel()]},
            "onsets": [{"time_s": round(o["time_s"], 6), "strength": round(o["strength"], 1), "sigma_s": round(o["sigma_s"], 6)} for o in onsets[:500]]}


def audio_event(body: dict) -> dict:
    from ..media.audio import run_event
    from ..media.frames import MediaError
    try:
        return {"observation": run_event(body.get("item") or {})}
    except MediaError as exc:
        raise ApiError(exc.code, str(exc)) from None


def audio_file(body: dict, media: Media) -> dict:
    from ..media.audio import event_file
    from ..media.frames import MediaError
    info = media.describe(str(body.get("id", "")))
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise ApiError("items_missing", "nothing has been marked")
    try:
        return event_file({"file": info["name"], "sha256": info["sha256"]}, {"rate": 16000, "stream": 0}, items)
    except MediaError as exc:
        raise ApiError(exc.code, str(exc)) from None


def audio_sync(body: dict, media: Media) -> dict:
    """Cross-correlate two open recordings; the offset is clock b's reading minus clock a's."""
    from ..media.frames import MediaError
    from ..media.sync import cross_correlate, offset_observation
    a, b = media.track(str(body.get("id_a", ""))), media.track(str(body.get("id_b", "")))
    window = None
    if body.get("start_s") not in (None, "") or body.get("end_s") not in (None, ""):
        window = (_body_num(body, "start_s", a.t0), _body_num(body, "end_s", a.t0 + a.duration))
    try:
        res = cross_correlate(a, b, max_lag_s=_body_num(body, "max_lag_s", 10, 0.01, 600), window=window)
        ob = offset_observation(str(body.get("clock_a") or "A"), str(body.get("clock_b") or "B"), res["offset_s"], max(res["sigma_s"], 1e-4))
    except MediaError as exc:
        raise ApiError(exc.code, str(exc)) from None
    from ..media.sync import sync_file
    ia, ib = media.describe(str(body.get("id_a"))), media.describe(str(body.get("id_b")))
    settings = {"rate": 16000, "max_lag_s": str(_body_num(body, "max_lag_s", 10)),
                "start_s": None if window is None else str(window[0]), "end_s": None if window is None else str(window[1])}
    doc = sync_file({"file": ia["name"], "sha256": ia["sha256"]}, {"file": ib["name"], "sha256": ib["sha256"]}, settings, res, ob)
    return {"file": doc, "offset_s": round(res["offset_s"], 6), "sigma_s": round(res["sigma_s"], 6), "ambiguous": res["ambiguous"],
            "peak_ratio": round(res["second_peak"] / res["peak"], 4) if res["peak"] else None, "plain_peak_ratio": round(res["plain_peak_ratio"], 4),
            "part_offsets_s": [round(v, 6) for v in res["part_offsets_s"]], "observation": ob,
            "media_a": media.describe(str(body.get("id_a")))["sha256"], "media_b": media.describe(str(body.get("id_b")))["sha256"]}


def _lens(body: dict | None, width: int | None = None, height: int | None = None):
    from ..media.measure import Lens, MeasureError
    if not body:
        return None
    try:
        w, h = int(body.get("width") or width), int(body.get("height") or height)
        if body.get("focal_px") not in (None, ""):
            return Lens(w, h, float(Decimal(str(body["focal_px"]))), float(Decimal(str(body.get("focal_sigma_px") or "0"))), source="stated")
        return Lens.from_horizontal_fov(w, h, str(body.get("fov_deg")), fov_sigma_deg=str(body.get("fov_sigma_deg") or "0"), source="estimated")
    except MeasureError as exc:
        raise ApiError(exc.code, str(exc)) from None
    except (TypeError, ValueError, InvalidOperation):
        raise ApiError("lens_invalid", "the lens settings are not numbers") from None


def media_measure(body: dict) -> dict:
    """One measured item and the observation it gives."""
    from ..media.measure import MeasureError, canonical_lens, run_item
    lens = canonical_lens(_lens(body.get("lens")))
    try:
        obs = run_item(body.get("item") or {}, lens)
    except MeasureError as exc:
        raise ApiError(exc.code, str(exc)) from None
    return {"observation": obs, "lens": lens.record() if lens else None}


def media_file(body: dict, media: Media) -> dict:
    """The measurement file to download for a frame of an open media file."""
    from ..media.measure import MeasureError, measurement_file
    info = media.describe(str(body.get("id", "")))
    try:
        n = int(body.get("frame", 0))
    except (TypeError, ValueError):
        raise ApiError("frame_invalid", "no such frame") from None
    lens = _lens(body.get("lens"), info["width"], info["height"])
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise ApiError("items_missing", "nothing has been measured")
    try:
        return measurement_file({"file": info["name"], "sha256": info["sha256"], "frame": n,
                                 "time_s": info["times"][n] if n < len(info["times"]) else None}, lens, items)
    except MeasureError as exc:
        raise ApiError(exc.code, str(exc)) from None


def _geo_overlay(post, frame: LocalFrame, outlines: dict[str, list], points: list[dict]) -> dict:
    """Credible-region outlines and points as WGS84 GeoJSON, for drawing over a basemap."""
    feats = []
    for level, segs in outlines.items():
        if not segs:
            continue
        a = np.asarray(segs, dtype=float).reshape(-1, 4)
        lat0, lon0, _ = frame.to_geodetic(a[:, 0], a[:, 1], 0.0)
        lat1, lon1, _ = frame.to_geodetic(a[:, 2], a[:, 3], 0.0)
        lines = [[[round(float(x0), 7), round(float(y0), 7)], [round(float(x1), 7), round(float(y1), 7)]]
                 for x0, y0, x1, y1 in zip(lon0, lat0, lon1, lat1)]
        feats.append({"type": "Feature", "properties": {"role": "region", "level": level},
                      "geometry": {"type": "MultiLineString", "coordinates": lines}})
    for p in points:
        feats.append({"type": "Feature", "properties": {"role": p["role"], "label": p.get("label", "")},
                      "geometry": {"type": "Point", "coordinates": [round(float(p["lon_deg"]), 7), round(float(p["lat_deg"]), 7)]}})
    return {"type": "FeatureCollection", "features": feats}


# --------------------------------------------------------------------------- background jobs
class Jobs:
    """Background work with progress and cancellation (one thread per job)."""

    def __init__(self) -> None:
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, work: Callable[[Callable[[int, int], None], Callable[[], bool]], Any]) -> str:
        job_id = uuid.uuid4().hex
        job = {"id": job_id, "kind": kind, "state": "running", "done": 0, "total": 0, "result": None, "error": None,
               "cancel": False}
        with self._lock:
            self._jobs[job_id] = job

        def progress(done: int, total: int) -> None:
            job["done"], job["total"] = done, total

        def run() -> None:
            try:
                job["result"] = work(progress, lambda: job["cancel"])
                job["state"] = "finished"
            except InterruptedError:
                job["state"] = "cancelled"
            except Exception as exc:  # reported to the interface, never swallowed silently
                job["state"], job["error"] = "failed", f"{type(exc).__name__}: {exc}"

        threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
        return job_id

    def get(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise ApiError("job_unknown", "no such job", 404)
        return {k: v for k, v in job.items() if k != "cancel"}

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise ApiError("job_unknown", "no such job", 404)
        job["cancel"] = True
        return {"id": job_id, "cancelling": True}


def calibration_job(body: dict, jobs: Jobs) -> dict:
    _, params = _scenario_params({"seed": 0, "params": body.get("params") or {}})
    runs = body.get("runs", 100)
    first = body.get("first_seed", 0)
    if isinstance(runs, bool) or not isinstance(runs, int) or not 10 <= runs <= MAX_SEEDS:
        raise ApiError("out_of_range", "runs must be between 10 and 2000", field="runs", lo=10, hi=MAX_SEEDS)
    if isinstance(first, bool) or not isinstance(first, int) or not 0 <= first < 2 ** 52:
        raise ApiError("seed_invalid", "first_seed must be a whole number from 0")

    gen = _generator(body)

    def work(progress, cancelled):
        if gen == "combined":
            res = run_combined_calibration(params, range(first, first + runs), progress=progress, cancelled=cancelled)
        else:
            from ..sim.calibration import run_generic_calibration
            res = run_generic_calibration(gen, {}, range(first, first + runs), progress=progress, cancelled=cancelled)
        return {"generator": gen, "params": params if gen == "combined" else {}, "first_seed": first, **res.summary(), "calibrated": res.calibrated(),
                "truth_levels": [round(x, 5) for x in res.truth_levels],
                "errors_m": [round(x, 2) for x in res.errors_m],
                "engine": {"name": "geoworkosint.infer", "version": ENGINE_VERSION}}

    return {"job_id": jobs.start("calibration", work)}


# --------------------------------------------------------------------------- reference geodata (read-only preview)
def geodata_preview(body: dict) -> dict:
    """Read a reference file in the isolated worker and show what an import would record. Nothing is
    stored: importing into a case is done with ``geoworkosint.geodata.import_layer``."""
    from ..geodata.layers import LayerError, normalise
    raw = body.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError("path_missing", "no file given")
    path = Path(raw.strip()).expanduser()
    if not path.is_file():
        raise ApiError("path_not_file", "that is not a file", path=str(path))
    if path.stat().st_size > 200 * 1024 * 1024:
        raise ApiError("file_too_large", "the file is larger than 200 MB")
    meta = body.get("meta") or {}
    try:
        layer = normalise(path.read_bytes(), path.name, meta)
    except LayerError as exc:
        raise ApiError(exc.code, str(exc)) from None
    b = layer["bounds"]
    centre = GeoPoint((float(b["south"]) + float(b["north"])) / 2, (float(b["west"]) + float(b["east"])) / 2)
    frame = LocalFrame(centre)
    out = {"layer": {k: v for k, v in layer.items() if k != "features"}, "centre": centre.to_record()}
    if layer["kind"] == "vector":
        import shapely

        from ..geodata.priors import layer_geometries
        try:
            geoms = layer_geometries(layer)
        except LayerError as exc:
            raise ApiError(exc.code, str(exc)) from None
        pts, segs = [], []
        for g, f in zip(geoms, [f for f in layer["features"]]):
            if g.geom_type == "Point":
                e, n, _ = frame.to_enu(g.y, g.x)
                pts.append({"x": float(e), "y": float(n), "label": str(f["properties"].get("name") or f["id"])[:40]})
            else:
                def proj(xy):
                    e, n, _ = frame.to_enu(xy[:, 1], xy[:, 0], 0.0)
                    return np.column_stack([e, n])
                segs += _segments(shapely.transform(g, proj))
                if len(segs) > 200_000:
                    break
        import json as _json
        gj = [{"type": "Feature", "properties": {"_tip": str(f["properties"].get("name") or f["id"])[:80]},
               "geometry": _json.loads(shapely.to_geojson(shapely.set_precision(g, 1e-7)))}
              for g, f in zip(geoms[:20_000], layer["features"][:20_000])]
        out.update({"points": pts, "segments": segs[:200_000], "geojson": {"type": "FeatureCollection", "features": gj},
                    "properties": [f["properties"] for f in layer["features"][:200]]})
    else:
        corners = [(b["west"], b["south"]), (b["east"], b["south"]), (b["east"], b["north"]), (b["west"], b["north"])]
        xy = [frame.to_enu(float(la), float(lo)) for lo, la in corners]
        xy = [(float(e), float(n)) for e, n, _ in xy]
        ring = [[float(lo), float(la)] for lo, la in corners + corners[:1]]
        out.update({"points": [], "segments": [[*xy[i], *xy[(i + 1) % 4]] for i in range(4)], "properties": [],
                    "geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"_tip": layer["title"]},
                                "geometry": {"type": "Polygon", "coordinates": [ring]}}]}})
    return out


# --------------------------------------------------------------------------- cases (read-only)
def case_inspect(body: dict) -> dict:
    """Verify a case folder and list its objects. Reads only; never opens the case for writing."""
    from geoworkosint_verifier.verify import verify_case

    from ..inventory import build_inventory, to_rows
    raw = body.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError("path_missing", "no folder given")
    folder = Path(raw.strip()).expanduser()
    if not folder.is_dir():
        raise ApiError("path_not_folder", "that is not a folder", path=str(folder))
    from geoworkosint_verifier.verify import LEDGER_DB, LEDGER_JSONL
    if not folder.joinpath(*LEDGER_DB).is_file() and not folder.joinpath(*LEDGER_JSONL).is_file():
        raise ApiError("not_a_case", "the folder holds no case ledger", path=str(folder))
    report = verify_case(folder)
    try:
        rows = to_rows(build_inventory(folder))
    except Exception as exc:  # a damaged case still gets its verification report
        rows, inv_error = [], f"{type(exc).__name__}: {exc}"
    else:
        inv_error = None
    claims, cmap, reason_error = [], {"nodes": [], "edges": []}, None
    try:
        from ..reason import claims as list_claims
        from ..reason import claims_map
        from ..reason.claims import _history
        from ..reason.review import reviews_of
        history = _history(folder)
        for c in list_claims(folder):
            revs = [r for _, rec in history[c["lineage"]] for r in reviews_of(folder, rec["id"])]   # every version's reviews
            current = {r["id"] for r in reviews_of(folder, c["id"])}
            claims.append({"id": c["id"], "lineage": c["lineage"], "statement": c["statement"], "band": c["confidence_band"],
                           "status": c["status"], "versions": c["versions"], "author": c["author"], "seq": c["seq"],
                           "basis": (c.get("basis") or {}).get("kind"), "probability": (c.get("basis") or {}).get("probability"),
                           "reviews": [{"id": r["id"], "reviewer": r["reviewer"], "outcome": r["outcome"], "challenge": r["challenge"],
                                        "response": r.get("response"), "current": r["id"] in current} for r in revs]})
        cmap = claims_map(folder)
    except Exception as exc:  # claims are optional; a damaged record still gets its verification report
        from ..vault import VaultLocked
        reason_error = "vault_locked" if isinstance(exc, VaultLocked) else f"{type(exc).__name__}: {exc}"
    from ..vault import VaultLocked, vault_decryptor
    try:
        vault_decryptor(folder)
        locked = False
    except VaultLocked:
        locked = True
    try:
        from ..inventory import load_events
        evs = load_events(folder)
        title, history, members = (evs[0].get("params") or {}).get("title", "") if evs else "", _history_rows(evs), _member_rows(evs)
    except Exception:  # a damaged record still gets its verification report
        title, history, members = "", [], []
    return {"path": str(folder), "outcome": report.outcome, "title": title,
            "findings": [{"level": f.level, "code": f.code, "message": f.message, "seq": f.seq} for f in report.findings],
            "objects": rows, "inventory_error": inv_error, "claims": claims, "claims_map": cmap,
            "reason_error": None if reason_error == "vault_locked" else reason_error, "vault_locked": locked,
            "history": history, "members": members}


class _ReadOnlyCase:
    """What the report generator needs of a case, without opening it for writing (no key, no events added)."""

    def __init__(self, folder: Path, case_id: str) -> None:
        self.case_dir, self.case_id = folder, case_id


def case_report(body: dict) -> dict:
    """The case report (REPORT-01) for preview and download, written without changing the case. The model runs
    are not re-run here, so the appendix says so; the copy stored in a case is written with ``record_case_report``."""
    from ..inventory import load_events
    from ..report import case_report as build
    raw = body.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError("path_missing", "no folder given")
    folder = Path(raw.strip()).expanduser()
    events = load_events(folder) if folder.is_dir() else []
    if not events:
        raise ApiError("not_a_case", "the folder holds no case ledger", path=str(folder))
    from ..vault import VaultLocked
    try:
        r = build(_ReadOnlyCase(folder, events[0]["case_id"]))
    except VaultLocked:
        raise ApiError("vault_locked", "this case's files are encrypted: open the case for work with its vault passphrase",
                       status=409) from None
    except Exception as exc:
        raise ApiError("report_failed", f"the report could not be written: {type(exc).__name__}: {exc}") from None
    return {"markdown": r["markdown"], "html": r["html"], "ledger_head_seq": r["ledger_head_seq"], "relied_on": len(r["relied_on"])}


# --------------------------------------------------------------------------- method cards and locales
def method_cards() -> list[dict]:
    from ..report.case_report import method_card_dir
    root = method_card_dir()
    if root is None:
        return []
    return [{"name": p.stem, "title": p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()}
            for p in sorted(root.glob("*.md")) if p.stem != "TEMPLATE"]


def method_card(name: str) -> dict:
    from ..report.case_report import method_card_dir
    root = method_card_dir()
    if root is None or not name.replace("-", "").replace("_", "").isalnum():
        raise ApiError("card_unknown", "no such method card", 404)
    path = root / f"{name}.md"
    if not path.is_file():
        raise ApiError("card_unknown", "no such method card", 404)
    return {"name": name, "markdown": path.read_text(encoding="utf-8")}


def _repo_compliance() -> Path | None:
    """The compliance folder of a source checkout (method cards are not packaged)."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "compliance" / "method_cards").is_dir():
            return parent / "compliance"
    return None


def locales() -> list[dict]:
    return i18n.available_locales()


def locale(tag: str) -> dict:
    try:
        return i18n.resolved(tag)
    except KeyError:
        raise ApiError("locale_unknown", "no such language", 404) from None


def runtime() -> dict:
    return {"python": sys.version.split()[0]}


# --------------------------------------------------------------------------- history and members (0.12)
def _history_rows(events: list[dict]) -> list[dict]:
    rows = []
    for ev in events:
        p = ev.get("params") or {}
        rows.append({"seq": ev["seq"], "time": ev.get("time_utc") or "", "type": ev["type"],
                     "user": (ev.get("actor") or {}).get("user_id", ""), "justification": ev.get("justification") or "",
                     "inputs": len(ev.get("inputs") or []), "outputs": len(ev.get("outputs") or []),
                     "detail": str(p.get("title") or p.get("original_name") or p.get("action") or p.get("key") or p.get("user_id")
                                   or p.get("method") or p.get("format") or "")[:120]})
    return rows


def _member_rows(events: list[dict]) -> list[dict]:
    from geoworkosint_verifier.events import key_id_for
    from geoworkosint_verifier.roles import RoleBook
    book, users = RoleBook(), {}
    for ev in events:
        book.apply(ev)
        p = ev.get("params") or {}
        if ev["type"] in ("case.create", "key.create") and p.get("public_key"):
            u = users.setdefault(p["user_id"], {"display_name": p.get("display_name", ""), "keys": {}})
            u["keys"][key_id_for(p["public_key"])] = True
        elif ev["type"] == "key.revoke":
            for u in users.values():
                if p.get("key_id") in u["keys"]:
                    u["keys"][p["key_id"]] = False
    return [{"user_id": uid, "display_name": u["display_name"], "roles": sorted(book.of(uid)), "live": any(u["keys"].values()),
             "keys": [{"key_id": k, "live": v} for k, v in u["keys"].items()]} for uid, u in sorted(users.items())]


# --------------------------------------------------------------------------- case sessions (UI-08)
# Actions the interface offers, with the roles that may take them (the ledger decides; this only greys out
# buttons). Mirrors geoworkosint_verifier.roles.
ACTIONS: dict[str, tuple[str, ...]] = {
    "note": ("case_lead", "investigator", "reviewer", "auditor"),
    "claim": ("case_lead", "investigator"),
    "review": ("reviewer",),
    "respond": ("case_lead", "investigator"),
    "finalise": ("case_lead", "investigator"),
    "measure": ("case_lead", "investigator"),
    "export": ("case_lead", "investigator"),
    "checkpoint": ("case_lead", "investigator", "reviewer", "auditor", "read_only"),
    "history": ("case_lead", "investigator", "reviewer", "auditor", "read_only"),
    "members": ("case_lead", "investigator", "reviewer", "auditor", "read_only"),
    "ingest": ("case_lead", "investigator"),
    "analyse": ("case_lead", "investigator"),
    "report": ("case_lead", "investigator"),
    "backup": ("case_lead", "investigator"),
    "manage_people": ("case_lead",),
    "data_protection": ("case_lead",),
    "transfer": ("case_lead", "investigator"),
}
INGEST_FOLDER_LIMIT = 2000          # files taken from one dropped or chosen folder
REVOKE_REASONS = ("superseded", "compromised", "user_left", "other")   # ledger-event schema, key.revoke
SESSION_IDLE_S = 3600


class CaseSessions:
    """Cases opened for work in this interface, each with the signing key of the person working on it.

    Keys and passphrases are used once, to open the case, and never kept, logged or returned; the open case
    holds the key in memory until it is closed, the interface stops, or an hour passes without use.
    """

    def __init__(self, idle_s: float = SESSION_IDLE_S) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, dict] = {}
        self.idle_s = idle_s                     # a case unused this long is closed and its key dropped

    # ---------------------------------------------------------------- opening and closing
    def open(self, body: dict) -> dict:
        folder, case = self._load(body)
        sid = uuid.uuid4().hex
        import time
        with self._lock:
            self._open[sid] = {"case": case, "path": str(folder.resolve()), "used": time.monotonic(), "lock": threading.Lock()}
        return {"session": sid, **self._summary(case)}

    def _load(self, body: dict):
        """Open the case at ``body["path"]`` with the key in ``body["key"]``; refused if already open here or if
        the key belongs to no one in the case. Returns the folder and the open case (not registered)."""
        from ..case import Case, CaseError
        from ..keys import Signer
        from ..vault import VaultLocked, WrongPassphrase
        raw = body.get("path")
        if not isinstance(raw, str) or not raw.strip():
            raise ApiError("path_missing", "no folder given")
        folder = Path(raw.strip()).expanduser()
        if not folder.is_dir():
            raise ApiError("path_not_folder", "that is not a folder", path=str(folder))
        key = body.get("key") or {}
        try:
            if key.get("keyring_id"):
                signer = Signer.load_from_keyring(str(key["keyring_id"]), key.get("passphrase") or None)
            elif key.get("file"):
                if not key.get("user_id"):
                    raise ApiError("user_missing", "say whose key this is (their user id)")
                signer = Signer.load(Path(str(key["file"])).expanduser(), str(key.get("passphrase") or ""), str(key["user_id"]))
            else:
                raise ApiError("key_missing", "choose a key file or a key in this computer's credential store")
        except ApiError:
            raise
        except Exception as exc:  # wrong passphrase, unreadable file, no such keyring entry
            raise ApiError("key_unusable", f"the key could not be used: {type(exc).__name__}", status=403) from None
        with self._lock:
            for sid, s in self._open.items():
                if s["path"] == str(folder.resolve()):
                    raise ApiError("case_open_already", "this case is already open in this interface; close it first", status=409)
        try:
            case = Case.open(folder, signer, vault_passphrase=body.get("vault_passphrase") or None)
        except (VaultLocked, WrongPassphrase):
            raise ApiError("vault_passphrase", "this case's vault is encrypted: give its passphrase", status=403) from None
        except (CaseError, ValueError) as exc:
            raise ApiError("case_unopenable", str(exc), status=409) from None
        except Exception as exc:  # e.g. the database of a server-mode case cannot be reached
            raise ApiError("case_unopenable", f"{type(exc).__name__}: {exc}", status=409) from None
        roles = case.roles_of(signer.user_id)
        if not roles:
            case.close()
            raise ApiError("not_a_member", "this key does not belong to anyone in the case", status=403)
        return folder, case

    def close(self, body: dict) -> dict:
        with self._lock:
            s = self._open.pop(str(body.get("session", "")), None)
        if s is None:
            raise ApiError("session_unknown", "that case is not open", status=404)
        with s["lock"]:
            s["case"].close()
        return {"closed": True}

    def close_all(self) -> None:
        with self._lock:
            items, self._open = list(self._open.values()), {}
        for s in items:
            try:
                s["case"].close()
            except Exception:
                pass

    def reap(self) -> int:
        """Close every case unused for ``idle_s``; the server calls this every few seconds, so a key does not
        stay in memory past the limit waiting for the next request. Returns how many were closed."""
        import time
        now = time.monotonic()
        with self._lock:
            stale = [self._open.pop(sid) for sid in [k for k, v in self._open.items() if now - v["used"] > self.idle_s]]
        for s in stale:
            with s["lock"]:
                try:
                    s["case"].close()
                except Exception:
                    pass
        return len(stale)

    def _get(self, body: dict) -> dict:
        import time
        self.reap()
        now = time.monotonic()
        with self._lock:
            s = self._open.get(str(body.get("session", "")))
            if s is None:
                raise ApiError("session_unknown", "that case is not open (it may have been closed after an hour unused)", status=404)
            s["used"] = now
        return s

    def _summary(self, case) -> dict:
        user = case.signer.user_id
        roles = sorted(case.roles_of(user))
        from ..inventory import load_events
        first = next(iter(load_events(case.case_dir)), {})
        return {"case_id": case.case_id, "path": str(case.case_dir), "user_id": user, "roles": roles,
                "title": (first.get("params") or {}).get("title", ""), "idle_limit_s": self.idle_s,
                "allowed": sorted(a for a, who in ACTIONS.items() if set(who) & set(roles))}

    # ---------------------------------------------------------------- doing things
    def act(self, action: str, body: dict) -> dict:
        from ..case import CaseError
        from ..reason.claims import ClaimError
        s = self._get(body)
        case = s["case"]
        just = str(body.get("justification") or "").strip()
        if action == "transfer.case":
            return self._transfer_case(s, body, just)
        with s["lock"]:
            try:
                result = self._do(case, action, body, just)
            except PermissionError as exc:
                raise ApiError("role_denied", str(exc), status=403) from None
            except ClaimError as exc:                  # refusals about who is acting are 403, the rest 409
                who = exc.code in ("same_person", "not_author", "reviewer_finalising")
                raise ApiError(exc.code, str(exc), status=403 if who else 409) from None
            except (CaseError, ValueError, KeyError) as exc:
                raise ApiError("action_failed", f"{type(exc).__name__}: {exc}", status=409) from None
            except Exception as exc:                   # e.g. dp.DPError, IntegrityError, a schema refusal
                if exc.__class__.__name__ == "ValidationError":
                    raise ApiError("field_invalid", f"not accepted by the case's record: {exc.message}") from None
                if exc.__class__.__name__ in ("DPError", "IntegrityError", "RecordError", "ExportError", "LedgerError"):
                    raise ApiError("action_failed", f"{type(exc).__name__}: {exc}", status=409) from None
                raise
            return {"result": result, "state": case_inspect({"path": str(case.case_dir)}), **self._summary(case)}

    def state(self, body: dict) -> dict:
        s = self._get(body)
        with s["lock"]:
            return {"state": case_inspect({"path": str(s["case"].case_dir)}), **self._summary(s["case"])}

    def _do(self, case, action: str, body: dict, just: str) -> dict:
        from importlib import import_module
        C = import_module("geoworkosint.reason.claims")        # the package also exports functions of these names
        R = import_module("geoworkosint.reason.review")

        def text(name: str, need: bool = True) -> str:
            v = str(body.get(name) or "").strip()
            if need and not v:
                raise ApiError("field_missing", f"{name} is required", field=name)
            return v

        if action == "note":
            return {"seq": case.note(text("text"))["seq"]}
        if action == "checkpoint":
            return {"seq": case.checkpoint()["seq"]}
        if action == "claim.create":
            runs = body.get("runs") or []
            if not isinstance(runs, list) or not all(isinstance(r, str) for r in runs) or not runs:
                raise ApiError("field_missing", "choose at least one model run", field="runs")
            rec = C.create_claim(case, text("statement"), text("band"), runs, justification=just)
            return {"claim": rec["claim"]["id"], "seq": rec["event"]["seq"]}
        if action == "claim.submit":
            return {"claim": C.submit_for_review(case, text("claim"), just)["claim"]["id"]}
        if action == "claim.withdraw":
            return {"claim": C.withdraw(case, text("claim"), text("reason"))["claim"]["id"]}
        if action == "review":
            return {"review": R.review(case, text("claim"), text("outcome"), text("challenge", need=False), just)["review"]["id"]}
        if action == "review.respond":
            return {"review": R.respond(case, text("review"), text("response"), just)["review"]["id"]}
        if action == "finalise":
            return {"claim": R.finalise(case, text("claim"), just)["claim"]["id"]}
        if action == "runs":
            return {"runs": sorted(C.model_run_shas(case))}
        if action == "export":
            from ..report.export import export_bundle
            out = Path(text("out")).expanduser()
            r = export_bundle(case, out, profile=str(body.get("profile") or "standard"), justification=just)
            return {"out": r["path"], "manifest_sha256": r["manifest_sha256"], "seq": r["event"]["seq"],
                    "objects": len((r["manifest"].get("objects") or {}).get("included") or [])}
        return self._do_workspace(case, action, body, just, text)

    # ---------------------------------------------------------------- the case workspace (0.12)
    def _do_workspace(self, case, action: str, body: dict, just: str, text) -> dict:
        from ..inventory import load_events
        if action == "ingest":
            raw = body.get("paths")
            if not isinstance(raw, list) or not raw or not all(isinstance(x, str) for x in raw):
                raise ApiError("field_missing", "choose one or more files or folders", field="paths")
            files: list[Path] = []
            for item in raw:
                q = Path(item.strip()).expanduser()
                if q.is_dir():
                    found = sorted(f for f in q.rglob("*") if f.is_file() and not f.name.startswith("."))
                    if len(files) + len(found) > INGEST_FOLDER_LIMIT:
                        raise ApiError("too_many_files", f"more than {INGEST_FOLDER_LIMIT} files; add the folder in parts")
                    files += found
                elif q.is_file():
                    files.append(q)
                else:
                    raise ApiError("path_not_found", "no such file or folder", path=str(q))
            added = []
            for f in files:
                ev = case.ingest(f)
                added.append({"name": f.name, "sha256": ev["outputs"][0]["sha256"], "seq": ev["seq"]})
            return {"added": added}
        if action == "history":
            return {"events": _history_rows(load_events(case.case_dir))}
        if action == "members":
            return {"members": _member_rows(load_events(case.case_dir))}
        if action == "member.add":
            roles = body.get("roles") or []
            if not isinstance(roles, list) or not roles:
                raise ApiError("field_missing", "choose at least one role", field="roles")
            key = text("public_key").lower()
            if len(key) != 64 or any(ch not in "0123456789abcdef" for ch in key):
                raise ApiError("key_invalid", "the public key must be 64 hexadecimal characters", field="public_key")
            ev = case.add_key(key, text("user_id"), text("display_name"), just or "member added", roles=roles)
            return {"seq": ev["seq"]}
        if action == "member.roles":
            roles = body.get("roles") or []
            if not isinstance(roles, list) or not roles:
                raise ApiError("field_missing", "choose at least one role", field="roles")
            return {"seq": case.set_roles(text("user_id"), roles, just or "roles changed")["seq"]}
        if action == "member.revoke":
            reason = text("reason")
            if reason not in REVOKE_REASONS:
                raise ApiError("field_invalid", "choose why the key is revoked", field="reason", choices=list(REVOKE_REASONS))
            return {"seq": case.revoke_key(text("key_id"), reason, just or "key revoked")["seq"]}
        if action == "analyse":
            sha = text("sha256")
            if case.object_status(sha) != "live":
                raise ApiError("not_in_case", "that object is not a live object of this case")
            import tempfile
            from ..infer.record import record_model_run
            from ..sim.calibration import infer_any
            data = case.read_for_analysis(sha, "analysis of a scenario file")
            with tempfile.TemporaryDirectory() as tmp:
                q = Path(tmp) / "s.json"
                q.write_bytes(data)
                try:
                    sc = load_scenario(q)
                except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
                    raise ApiError("not_a_scenario", f"that object is not a scenario file: {exc}") from None
            try:
                post = infer_any(sc)
            except ValueError as exc:
                raise ApiError("not_analysable", str(exc)) from None
            r = record_model_run(case, post, parents=[sha], justification=just or "analysis run from the interface")
            return {"model_run": r["model_run"]["id"], "seq": r["event"]["seq"]}
        if action == "report":
            from ..report.case_report import record_case_report
            r = record_case_report(case, justification=just or "case report written from the interface")
            return {"markdown": r["markdown"], "html": r["html"], "seq": r["event"]["seq"]}
        if action == "backup":
            from ..backup import BackupError, backup_case
            pw = str(body.get("passphrase") or "")
            if len(pw) < 12:
                raise ApiError("passphrase_short", "the backup passphrase must be at least 12 characters", field="passphrase")
            try:
                out = Path(text("out")).expanduser()
                if not out.suffix:                     # 0.14: so a file association can recognise it
                    from .opening import BACKUP_SUFFIX
                    out = out.with_name(out.name + BACKUP_SUFFIX)
                r = backup_case(case, out, passphrase=pw, justification=just or "backup from the interface")
            except BackupError as exc:
                raise ApiError("backup_failed", str(exc), status=409) from None
            return {"path": str(r.path), "files": r.files}
        from .. import dp
        if action == "dp.restrict":
            shas = body.get("objects") or []
            if not isinstance(shas, list) or not shas:
                raise ApiError("field_missing", "choose the objects to restrict", field="objects")
            return {"seq": dp.restrict(case, shas, text("justification"))["seq"]}
        if action == "dp.lawful_basis":
            ev = dp.record_lawful_basis(case, controller=text("controller"), regime=text("regime"), basis=text("basis"),
                                        purpose=text("purpose"), special_categories=text("special_categories", need=False), justification=just)
            return {"seq": ev["seq"]}
        if action == "dp.retention":
            rules = body.get("rules") or []
            return {"seq": dp.set_retention(case, rules, text("justification"))["seq"]}
        if action == "dp.retention_due":
            return {"due": dp.retention_due(case.case_dir)}
        if action == "dp.apply_retention":
            return {"removed": dp.apply_retention(case)}
        if action == "dp.state":
            return {"lawful_basis": dp.lawful_basis(case.case_dir), "restricted": sorted(dp.restricted(case.case_dir)),
                    "due": dp.retention_due(case.case_dir)}
        if action == "transfer.objects":
            return self._transfer_objects(case, body, just)
        raise ApiError("not_found", "no such action", 404)

    # ---------------------------------------------------------------- custody
    def _transfer_objects(self, case, body: dict, just: str) -> dict:
        """Send live objects of the open case to another case, opened here with the user's key only for this."""
        from ..custody import TransferError, transfer_objects
        shas = body.get("objects")
        if not isinstance(shas, list) or not shas or not all(isinstance(x, str) and len(x) == 64 for x in shas):
            raise ApiError("field_missing", "choose the objects to send", field="objects")
        if not just:
            raise ApiError("field_missing", "a transfer needs a justification", field="justification")
        dest = body.get("destination") or {}
        if not isinstance(dest, dict):
            raise ApiError("field_missing", "choose the case to send to", field="destination")
        folder, other = self._load(dest)
        try:
            if other.case_id == case.case_id:
                raise ApiError("same_case", "that is this case", status=409)
            r = transfer_objects(case, list(shas), other, just, remove_from_source=bool(body.get("move")))
        except TransferError as exc:
            raise ApiError("action_failed", f"TransferError: {exc}", status=409) from None
        finally:
            other.close()
        return {"transfer_id": r["transfer_id"], "to_case": other.case_id, "count": len(shas),
                "moved": bool(body.get("move")), "to_path": str(folder)}

    def _transfer_case(self, s: dict, body: dict, just: str) -> dict:
        """Hand the whole case over (or copy it) to a new folder. A handover closes the case here."""
        from ..custody import TransferError, transfer_case
        if "transfer" not in self._summary(s["case"])["allowed"]:
            raise ApiError("role_denied", "your role does not allow transfers of custody", status=403)
        mode = body.get("mode", "handoff")
        if mode not in ("handoff", "copy"):
            raise ApiError("field_invalid", "mode is handoff or copy")
        raw = str(body.get("dest") or "").strip()
        if not raw:
            raise ApiError("field_missing", "choose a new folder", field="dest")
        dest = Path(raw).expanduser()
        if dest.exists():
            raise ApiError("dest_exists", "the destination must be a new folder", status=409)
        with s["lock"]:
            case = s["case"]
            try:
                r = transfer_case(case, dest, mode=mode, label=just)
            except PermissionError as exc:
                raise ApiError("role_denied", str(exc), status=403) from None
            except (TransferError, OSError, ValueError) as exc:
                raise ApiError("action_failed", f"{type(exc).__name__}: {exc}", status=409) from None
            out = {"transfer_id": r.transfer_id, "mode": mode, "dest": str(r.destination),
                   "manifest_sha256": r.manifest_sha256}
            if mode == "handoff":                           # the case now lives at dest; this session ends
                with self._lock:
                    for sid in [k for k, v in self._open.items() if v is s]:
                        self._open.pop(sid)
                return {"result": out, "closed": True}
            return {"result": out, "state": case_inspect({"path": str(case.case_dir)}), **self._summary(case)}

    def record_measurements(self, body: dict, media: "Media") -> dict:
        """Record the items measured on an open still image as a measurement set of that image in the case."""
        from ..media.measure import MeasureError, measurement_file, record_measurements
        s = self._get(body)
        info = media.describe(str(body.get("id", "")))
        frame = body.get("frame", 0)
        if not isinstance(frame, int) or isinstance(frame, bool) or not 0 <= frame < max(1, info["frames"]):
            raise ApiError("frame_invalid", "no such frame")
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError("items_missing", "nothing has been measured")
        lens = _lens(body.get("lens"), info["width"], info["height"])
        video = info["frames"] > 1
        time_s = (info.get("times") or [None] * (frame + 1))[frame] if video and frame < len(info.get("times") or []) else None
        try:
            doc = measurement_file({"file": info["name"], "sha256": info["sha256"], "frame": frame, "time_s": time_s}, lens, items)
        except MeasureError as exc:
            raise ApiError(exc.code, str(exc)) from None
        case = s["case"]
        just = str(body.get("justification") or "").strip()
        with s["lock"]:
            if case.object_status(info["sha256"]) != "live":
                raise ApiError("not_in_case", "this picture is not an object of the open case: add it to the case first", status=409)
            try:
                target, extracted = info["sha256"], None
                if video:                                   # measure on the frame, stored in the case as its own object
                    target, extracted = self._case_frame(case, info["sha256"], frame, just)
                r = record_measurements(case, target, lens, items, doc["observations"], justification=just)
            except PermissionError as exc:
                raise ApiError("role_denied", str(exc), status=403) from None
            except MeasureError as exc:
                raise ApiError(exc.code, str(exc)) from None
            except Exception as exc:
                if exc.__class__.__name__ == "MediaError":
                    raise ApiError(getattr(exc, "code", "media_failed"), str(exc), status=409) from None
                raise
        return {"measurement_set_sha256": r["measurement_set_sha256"], "seq": r["event"]["seq"], "count": len(doc["observations"]),
                "frame": frame, "frame_sha256": target if video else None, "frame_recorded": extracted}

    @staticmethod
    def _case_frame(case, media_sha: str, frame: int, just: str) -> tuple[str, bool]:
        """The case's object for frame ``frame`` of ``media_sha``: the one already extracted if it is live,
        otherwise extracted now (a ``derive`` event). Returns its hash and whether it was extracted now."""
        from ..inventory import load_events
        from ..media.frames import record_frame
        for ev in load_events(case.case_dir):
            if ev.get("type") != "derive" or (ev.get("params") or {}).get("frame") != frame:
                continue
            if [i.get("sha256") for i in ev.get("inputs") or []] != [media_sha]:
                continue
            for o in ev.get("outputs") or []:
                if o.get("role") == "frame" and case.object_status(o["sha256"]) == "live":
                    return o["sha256"], False
        r = record_frame(case, media_sha, frame, justification=just or f"frame {frame} extracted for measurement")
        return r["frame_sha256"], True


# --------------------------------------------------------------------------- restoring a backup (0.12)
def case_restore(body: dict) -> dict:
    """Restore a backup into a new folder and verify it. Nothing is signed (no case is open); the restore is
    recorded when the restored case is next opened for work by a case lead, who may record it then."""
    from ..backup import BackupError, read_header, restore_case
    src, dest = str(body.get("backup") or "").strip(), str(body.get("dest") or "").strip()
    if not src or not dest:
        raise ApiError("field_missing", "give the backup file and a new folder to restore into")
    try:
        header = read_header(Path(src).expanduser())
        r = restore_case(Path(src).expanduser(), Path(dest).expanduser(), passphrase=str(body.get("passphrase") or "") or None,
                         vault_passphrase=str(body.get("vault_passphrase") or "") or None)
    except (BackupError, FileNotFoundError, ValueError) as exc:
        raise ApiError("restore_failed", f"{type(exc).__name__}: {exc}", status=409) from None
    return {"path": str(Path(dest).expanduser()), "outcome": r["outcome"], "standalone": bool(r.get("standalone")),
            "backup_id": header.get("backup_id"), "case_id": header.get("case_id")}


# --------------------------------------------------------------------------- native dialogs (0.12)
DIALOG_KINDS = ("open", "open_many", "folder", "save")


FILE_DIALOG_VALUES = {"OPEN": 10, "FOLDER": 20, "SAVE": 30}      # pywebview's own values (5 and 6)


def native_pick(body: dict, window) -> dict:
    """Show the operating system's own file or folder dialog, when the interface runs in its own window."""
    if window is None:
        raise ApiError("not_native", "file dialogs are available in the program's own window; type the path instead", status=409)
    kind = body.get("kind", "open")
    if kind not in DIALOG_KINDS:
        raise ApiError("kind_invalid", "unknown dialog")
    name = {"open": "OPEN", "open_many": "OPEN", "folder": "FOLDER", "save": "SAVE"}[kind]
    try:
        import webview
    except ImportError:                                  # a window object without pywebview importable: its values
        webview = None
    enum = getattr(webview, "FileDialog", None)          # pywebview 6: an enum (OPEN, FOLDER, SAVE; LOAD in some releases)
    dtype = None
    if enum is not None:
        dtype = getattr(enum, name, None) or (getattr(enum, "LOAD", None) if name == "OPEN" else None)
    if dtype is None:                                    # pywebview 5: module constants; otherwise the values both use
        dtype = getattr(webview, name + "_DIALOG", None) if webview is not None else None
    if dtype is None:
        dtype = FILE_DIALOG_VALUES[name]
    kw = {"allow_multiple": kind == "open_many"}
    if kind == "save" and isinstance(body.get("filename"), str):
        kw["save_filename"] = body["filename"][:200]
    start = body.get("directory")
    if isinstance(start, str) and start and Path(start).expanduser().is_dir():   # Settings > folders start in
        kw["directory"] = str(Path(start).expanduser())
    try:
        result = window.create_file_dialog(dtype, **kw)
    except Exception as exc:                             # the window was closing, or the toolkit refused
        raise ApiError("dialog_failed", f"the file dialog could not be shown ({type(exc).__name__})", status=409) from exc
    if not result:
        return {"paths": []}
    return {"paths": [str(x) for x in ([result] if isinstance(result, str) else result)]}
