"""Scenario generators and their files.

A scenario file is canonical JSON (RFC 8785) holding only strings, integers, booleans and nulls, so it
hashes the same everywhere. Its ``truth`` block is what the module must not see; ``observations`` is what
it does see. ``scenario_id`` is the SHA-256 of the canonical form without that field.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from functools import lru_cache
from typing import Callable

import numpy as np

from geoworkosint_verifier.canonical import canonicalize

from .. import __version__
from ..geo import GeoPoint, decimal_str, direct
from ..modules.m0_metadata import MetadataModule
from ..modules.m1_geometry import GeometryModule

FORMAT = "geoworkosint/scenario/v1"


@dataclass(frozen=True)
class Scenario:
    generator: str
    generator_version: str
    seed: int
    params: dict
    truth: dict
    noise: dict
    observations: list
    module_params: dict

    def body(self) -> dict:
        return {"format": FORMAT, "generator": self.generator, "generator_version": self.generator_version,
                "seed": self.seed, "params": self.params, "truth": self.truth, "noise": self.noise,
                "observations": self.observations, "module_params": self.module_params}

    @property
    def scenario_id(self) -> str:
        return hashlib.sha256(canonicalize(self.body())).hexdigest()

    def to_bytes(self) -> bytes:
        return canonicalize({**self.body(), "scenario_id": self.scenario_id})

    def public(self) -> dict:
        """What an analyst (or a module) is allowed to see: no truth, no noise draws."""
        return {"scenario_id": self.scenario_id, "observations": self.observations,
                "module_params": self.module_params}


def _rng(generator: str, seed: int) -> np.random.Generator:
    """A generator seeded from the scenario's generator name and seed, so generators never share streams."""
    digest = hashlib.sha256(f"{generator}\x00{seed}".encode()).digest()
    return np.random.default_rng(np.frombuffer(digest[:16], dtype="<u4").tolist())


def _d(value: float, places: int = 6) -> str:
    return decimal_str(float(value), places)


# --------------------------------------------------------------------------- geometry scenarios
GEOMETRY_DEFAULTS = {
    "mode": "resection",            # or "intersection"
    "frame": "true_north",          # or "image_axes" (resection only)
    "points": 5,
    "min_distance_m": "500",
    "max_distance_m": "5000",
    "sigma_deg": "1",
    "outlier_probability": "0",
    "point_sigma_m": "0",
    "region": {"lat_deg": "3.139", "lon_deg": "101.6869", "radius_m": "20000"},
}


def geometry(seed: int, params: dict | None = None) -> Scenario:
    """A hidden point and known points around it, with bearings drawn by M1's ``simulate``.

    The hidden point is placed uniformly within ``region``; the known points at azimuths spread evenly
    with random jitter (so the geometry is never degenerate by construction) and at distances drawn
    uniformly between ``min_distance_m`` and ``max_distance_m``.
    """
    p = {**GEOMETRY_DEFAULTS, **(params or {})}
    if p["mode"] not in ("resection", "intersection") or p["frame"] not in ("true_north", "image_axes"):
        raise ValueError("unknown mode or frame")
    if p["frame"] == "image_axes" and p["mode"] != "resection":
        raise ValueError("image-axes bearings are only meaningful for resection")
    n = int(p["points"])
    if not 2 <= n <= 50:
        raise ValueError("points must be between 2 and 50")
    rng = _rng("geometry", seed)
    region = p["region"]
    centre = GeoPoint(float(Decimal(region["lat_deg"])), float(Decimal(region["lon_deg"])))
    r = float(Decimal(region["radius_m"])) * float(np.sqrt(rng.random()))
    hidden, _ = direct(centre, float(rng.uniform(0, 360)), r)
    lo, hi = float(Decimal(p["min_distance_m"])), float(Decimal(p["max_distance_m"]))
    if not 0 < lo <= hi:
        raise ValueError("need 0 < min_distance_m <= max_distance_m")
    start = float(rng.uniform(0, 360))
    points = []
    for k in range(n):
        az = start + 360.0 * k / n + float(rng.uniform(-0.3, 0.3)) * 360.0 / n
        q, _ = direct(hidden, az % 360.0, float(rng.uniform(lo, hi)))
        points.append({"point_id": f"P{k + 1:02d}", **q.to_record()})
    truth = {"mode": p["mode"], "frame": p["frame"],
             "unknown": {k: v for k, v in hidden.to_record().items() if k != "h_m"}, "points": points}
    if p["frame"] == "image_axes":
        truth["heading_deg"] = _d(rng.uniform(0, 360))
    noise = {"sigma_deg": p["sigma_deg"], "outlier_probability": p["outlier_probability"],
             "point_sigma_m": p["point_sigma_m"]}
    observations = GeometryModule().simulate(truth, noise, rng)
    module_params = {"mode": p["mode"], "outlier_probability": p["outlier_probability"]}
    return Scenario("geometry", GeometryModule.version, seed, p, truth, noise, observations, module_params)


COMBINED_DEFAULTS = {**GEOMETRY_DEFAULTS, "metadata": "yes", "metadata_sigma_m": "30", "tamper_probability": "0.2",
                     "force_tamper": "none", "region_factor": "1.5"}


def combined(seed: int, params: dict | None = None) -> Scenario:
    """A geometry scenario plus a GPS position from metadata (M0) for the same hidden point.

    The analysis region is a square around the mean of the known points, ``region_factor`` times their
    largest distance from it; a forged position is spread uniformly over that square, which is also the
    area the M0 likelihood assumes. ``force_tamper`` (``none``, ``genuine`` or ``tampered``) fixes the draw,
    to build deliberate forgeries for diagnostics.
    """
    p = {**COMBINED_DEFAULTS, **(params or {})}
    if p["force_tamper"] not in ("none", "genuine", "tampered"):
        raise ValueError("force_tamper must be none, genuine or tampered")
    if p["metadata"] not in ("yes", "no"):
        raise ValueError("metadata must be yes or no")
    geo_params = {k: v for k, v in p.items() if k in GEOMETRY_DEFAULTS}
    g = geometry(seed, geo_params)
    from ..geo import inverse
    pts = [GeoPoint.from_record(q) for q in g.truth["points"]]
    centre = GeoPoint(float(np.mean([q.lat_deg for q in pts])), float(np.mean([q.lon_deg for q in pts])))
    half = float(Decimal(p["region_factor"])) * max(inverse(centre, q).distance_m for q in pts)
    region = {**{k: v for k, v in centre.to_record().items() if k != "h_m"}, "half_width_m": _d(half, 3)}
    truth = {**g.truth, "region": region}
    noise = {"sigma_m": p["metadata_sigma_m"], "tamper_probability": p["tamper_probability"]}
    if p["force_tamper"] != "none":
        noise["force"] = p["force_tamper"]
    meta = MetadataModule().simulate(truth, noise, _rng("combined", seed)) if p["metadata"] == "yes" else []
    module_params = {"M1_geometry": g.module_params,
                     "M0_metadata": {"tamper_region_area_m2": _d((2 * half) ** 2, 0)}}
    return Scenario("combined", MetadataModule.version, seed, p, truth, {**g.noise, **noise}, g.observations + meta, module_params)


SOLAR_DEFAULTS = {"region": {"lat_deg": "3.139", "lon_deg": "101.6869", "half_width_m": "60000"}, "objects": 1,
                  "azimuth_sigma_deg": "0.5", "ratio_sigma": "0.01", "time_sigma_s": "60", "time_half_width_s": None,
                  "outlier_probability": "0", "year": 2026}


def solar(seed: int, params: dict | None = None) -> Scenario:
    """A hidden place in a square region and a hidden instant when the Sun is 15 to 70 degrees high, with
    shadow measurements and a capture time drawn by M2's ``simulate``."""
    from ..geo import LocalFrame
    from ..geo.sun import sun_altaz
    from ..modules.m2_solar import SolarModule
    import calendar
    p = {**SOLAR_DEFAULTS, **(params or {})}
    rng = _rng("solar", seed)
    reg = p["region"]
    centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
    half = float(Decimal(reg["half_width_m"]))
    e, n = rng.uniform(-0.9 * half, 0.9 * half, 2)
    lat, lon, _ = LocalFrame(centre).to_geodetic(e, n, 0.0)
    hidden = GeoPoint(float(lat), float(lon))
    start = calendar.timegm((int(p["year"]), 1, 1, 0, 0, 0))
    for _ in range(1000):
        t = start + float(rng.uniform(0, 365 * 86400))
        alt, _ = sun_altaz(hidden.lat_deg, hidden.lon_deg, t)
        if 15 <= float(alt[0]) <= 70:
            break
    else:
        raise ValueError("no daylight time found")
    truth = {"unknown": {k: v for k, v in hidden.to_record().items() if k != "h_m"}, "unix_s": _d(round(t), 0),
             "objects": [{"object_id": f"O{k + 1}"} for k in range(int(p["objects"]))],
             "region": {**{k: v for k, v in centre.to_record().items() if k != "h_m"}, "half_width_m": _d(half, 3)}}
    noise = {"azimuth_sigma_deg": p["azimuth_sigma_deg"], "ratio_sigma": p["ratio_sigma"], "outlier_probability": p["outlier_probability"]}
    if p.get("time_half_width_s"):
        noise["time_half_width_s"] = p["time_half_width_s"]
    else:
        noise["time_sigma_s"] = p["time_sigma_s"]
    obs = SolarModule().simulate(truth, noise, rng)
    return Scenario("solar", SolarModule.version, seed, p, truth, noise, obs,
                    {"M2_solar": {"outlier_probability": p["outlier_probability"]}})


TERRAIN_DEFAULTS = {"region": {"lat_deg": "3.139", "lon_deg": "101.6869", "half_width_m": "6000"}, "frame": "true_north",
                    "points": 12, "field_of_view_deg": "70", "elevation_sigma_deg": "0.2", "pitch_sigma_deg": "0.1", "outlier_probability": "0",
                    "eye_height_m": "1.6", "max_range_m": "15000", "dem_seed": 1, "dem_step_m": "60", "truth_step_m": "30"}


def terrain_dem(spec: dict, step: str | None = None):
    """The elevation grid of a terrain scenario (synthetic GeoTIFF resampled by the worker), cached."""
    return _terrain_dem(int(spec["dem_seed"]), spec["region"]["lat_deg"], spec["region"]["lon_deg"],
                        spec["region"]["half_width_m"], spec["max_range_m"], step or spec["dem_step_m"])


@lru_cache(maxsize=8)
def _terrain_dem(seed, lat, lon, half, max_range, step):
    from ..geodata.terrain import prepare_dem
    from .terrain import synthetic_dem
    centre = GeoPoint(float(lat), float(lon))
    reach = float(half) + float(max_range) + 500
    data = _terrain_tiff(seed, lat, lon, reach)
    return prepare_dem(data, "synthetic_dem.tif", hashlib.sha256(data).hexdigest(), centre, reach - 300, float(step))


@lru_cache(maxsize=4)
def _terrain_tiff(seed, lat, lon, reach):
    from .terrain import synthetic_dem
    return synthetic_dem(int(seed), GeoPoint(float(lat), float(lon)), float(reach) + 600, 30.0)


def terrain(seed: int, params: dict | None = None) -> Scenario:
    """A hidden observer in a synthetic landscape and skyline points seen from it, drawn by M3's
    ``simulate`` on a finer elevation grid than the one used to analyse them."""
    from ..geo import LocalFrame
    from ..modules.m3_terrain import TerrainModule
    p = {**TERRAIN_DEFAULTS, **(params or {})}
    if p["frame"] not in ("true_north", "image_axes"):
        raise ValueError("frame must be true_north or image_axes")
    rng = _rng("terrain", seed)
    reg = p["region"]
    centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
    half = float(Decimal(reg["half_width_m"]))
    e, n = rng.uniform(-0.8 * half, 0.8 * half, 2)
    lat, lon, _ = LocalFrame(centre).to_geodetic(e, n, 0.0)
    hidden = GeoPoint(float(lat), float(lon))
    heading = float(rng.uniform(0, 360))
    fov = float(Decimal(p["field_of_view_deg"]))
    k = int(p["points"])
    az = [heading - fov / 2 + fov * (i + 0.5) / k for i in range(k)]
    truth = {"unknown": {kk: v for kk, v in hidden.to_record().items() if kk != "h_m"},
             "azimuths_deg": [_d(a % 360.0, 6) for a in az], "frame": p["frame"],
             "region": {**{kk: v for kk, v in centre.to_record().items() if kk != "h_m"}, "half_width_m": _d(half, 3)}}
    if p["frame"] == "image_axes":
        truth["heading_deg"] = _d(heading, 6)
    noise = {"elevation_sigma_deg": p["elevation_sigma_deg"], "pitch_sigma_deg": p["pitch_sigma_deg"], "eye_height_m": p["eye_height_m"],
             "max_range_m": p["max_range_m"], "outlier_probability": p["outlier_probability"]}
    fine = TerrainModule(terrain_dem(p, p["truth_step_m"]))
    obs = fine.simulate(truth, noise, rng)
    module_params = {"M3_terrain": {"eye_height_m": p["eye_height_m"], "max_range_m": p["max_range_m"],
                                    "outlier_probability": p["outlier_probability"]}}
    return Scenario("terrain", TerrainModule.version, seed, p, truth, noise, obs, module_params)


ACOUSTIC_DEFAULTS = {"region": {"lat_deg": "3.139", "lon_deg": "101.6869", "half_width_m": "3000"}, "sensors": 5, "events": 2,
                     "onset_sigma_s": "0.005", "sync_sigma_s": "0.003", "position_sigma_m": "3", "temperature_sigma_c": "2",
                     "outlier_probability": "0", "outlier_range_s": "60", "sync_reference": "no", "flash_sensors": 0,
                     "flash_sigma_s": "0.02", "sync_error_s": "0", "stated_outlier_probability": None}


def acoustic(seed: int, params: dict | None = None) -> Scenario:
    """A hidden sound source, recorders 300 m to 2.5 km from it on unsynchronised clocks, and their arrival
    times, synchronisation readings, a temperature and (optionally) flash-to-bang delays, drawn by M4's
    ``simulate``. ``sync_error_s`` injects an error into one synchronisation reading beyond its stated
    uncertainty; ``stated_outlier_probability`` is what the analysis is told (default: the true one)."""
    from ..geo import LocalFrame
    from ..modules.m4_acoustic import AcousticModule
    p = {**ACOUSTIC_DEFAULTS, **(params or {})}
    rng = _rng("acoustic", seed)
    reg = p["region"]
    centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
    half = float(Decimal(reg["half_width_m"]))
    frame = LocalFrame(centre)
    e0, n0 = rng.uniform(-0.6 * half, 0.6 * half, 2)
    lat, lon, _ = frame.to_geodetic(e0, n0, 0.0)
    hidden = GeoPoint(float(lat), float(lon))
    sensors = []
    for k in range(int(p["sensors"])):
        r, a = rng.uniform(300, 2500), rng.uniform(0, 2 * np.pi) if k == 0 else (2 * np.pi * k / int(p["sensors"]) + rng.uniform(-0.5, 0.5))
        la, lo, _ = frame.to_geodetic(e0 + r * np.sin(a), n0 + r * np.cos(a), 0.0)
        sensors.append({"sensor_id": f"S{k + 1}", "lat_deg": _d(float(la), 9), "lon_deg": _d(float(lo), 9)})
    truth = {"unknown": {k: v for k, v in hidden.to_record().items() if k != "h_m"}, "sensors": sensors, "events": int(p["events"]),
             "temperature_c": _d(float(rng.uniform(0, 35)), 3),
             "region": {**{k: v for k, v in centre.to_record().items() if k != "h_m"}, "half_width_m": _d(half, 3)}}
    if p["sync_reference"] == "yes":
        la, lo, _ = frame.to_geodetic(e0 + rng.uniform(3000, 6000), n0 + rng.uniform(-3000, 3000), 0.0)
        truth["sync_reference"] = {"lat_deg": _d(float(la), 9), "lon_deg": _d(float(lo), 9)}
    if int(p["flash_sensors"]):
        truth["flash_sensors"] = [s["sensor_id"] for s in sensors[: int(p["flash_sensors"])]]
    noise = {k: p[k] for k in ("position_sigma_m", "onset_sigma_s", "sync_sigma_s", "temperature_sigma_c", "flash_sigma_s",
                                "outlier_probability", "outlier_range_s", "sync_error_s")}
    obs = AcousticModule().simulate(truth, noise, rng)
    stated = p["stated_outlier_probability"] if p["stated_outlier_probability"] is not None else p["outlier_probability"]
    return Scenario("acoustic", AcousticModule.version, seed, p, truth, noise, obs,
                    {"M4_acoustic": {"outlier_probability": stated, "outlier_range_s": p["outlier_range_s"]}})


DOPPLER_DEFAULTS = {"region": {"lat_deg": "3.139", "lon_deg": "101.6869", "half_width_m": "50000"}, "satellites": 1,
                    "nominal_frequency_hz": "400000000", "frequency_sigma_hz": "2", "timing_sigma_s": "0.05", "step_s": "10",
                    "min_elevation_deg": "10", "drift": "no", "fdoa": "no", "fdoa_sigma_hz": "1", "outlier_probability": "0",
                    "epoch": "1780272000"}


def _pass_times(line1, line2, lat, lon, start, step, min_el):
    """Reading times of the first pass over (lat, lon) after ``start`` rising above 20 degrees, sampled every
    ``step`` seconds while above ``min_el``; None if there is none within two days."""
    from ..geo.orbit import elevation, itrs_states, satellite
    sat = satellite(line1, line2)
    grid = np.arange(start, start + 2 * 86400, 20.0)
    p, _ = itrs_states(sat, grid)
    el = elevation(p, lat, lon)
    above = el > min_el
    k = 0
    while k < grid.size:
        if above[k]:
            j = k
            while j < grid.size and above[j]:
                j += 1
            if el[k:j].max() > 20 and k > 0 and j < grid.size:
                t = np.arange(grid[k - 1], grid[j], step)
                pe, _ = itrs_states(sat, t)
                keep = elevation(pe, lat, lon) > min_el
                return t[keep]
            k = j
        k += 1
    return None


def doppler(seed: int, params: dict | None = None) -> Scenario:
    """A hidden ground transmitter with an unknown oscillator offset (and optional drift), received by one or
    two invented satellites on a pass; optionally frequency differences between two satellites in formation.
    The satellites' published elements are propagated with a hidden along-track timing error."""
    from ..geo import LocalFrame
    from ..geo.orbit import make_elements
    from ..modules.m5_doppler import DopplerModule
    p = {**DOPPLER_DEFAULTS, **(params or {})}
    rng = _rng("doppler", seed)
    reg = p["region"]
    centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
    half = float(Decimal(reg["half_width_m"]))
    frame = LocalFrame(centre)
    e0, n0 = rng.uniform(-0.6 * half, 0.6 * half, 2)
    lat, lon, _ = frame.to_geodetic(e0, n0, 0.0)
    hidden = GeoPoint(float(lat), float(lon))
    epoch = float(Decimal(p["epoch"])) + 86400.0 * int(rng.integers(0, 30))
    step, min_el, tsd = float(Decimal(p["step_s"])), float(Decimal(p["min_elevation_deg"])), float(Decimal(p["timing_sigma_s"]))
    fdoa = p["fdoa"] == "yes"
    nsat = max(int(p["satellites"]), 2 if fdoa else 1)
    for attempt in range(50):
        l1, l2 = make_elements(int(seed) * 100 + attempt, epoch)
        times = _pass_times(l1, l2, hidden.lat_deg, hidden.lon_deg, epoch + float(rng.uniform(0, 3600)), step, min_el)
        if times is not None and times.size >= 8:
            break
    else:
        raise RuntimeError("no pass found for this seed")
    sats = [{"satellite_id": "SAT1", "line1": l1, "line2": l2, "timing_error_s": float(rng.normal(0, tsd))}]
    tmap = {"SAT1": [_d(float(t), 3) for t in times]}
    for k in range(1, nsat):
        # a second satellite trailing in the same orbit (as in a formation), its own timing error
        m1, m2 = make_elements(int(seed) * 100 + attempt, epoch, mean_anomaly_offset_deg=-2.0 * k, number_offset=k)
        sats.append({"satellite_id": f"SAT{k + 1}", "line1": m1, "line2": m2, "timing_error_s": float(rng.normal(0, tsd))})
        t2 = _pass_times(m1, m2, hidden.lat_deg, hidden.lon_deg, times[0] - 600, step, min_el)
        tmap[f"SAT{k + 1}"] = [] if fdoa or t2 is None else [_d(float(t), 3) for t in t2]
    truth = {"unknown": {k: v for k, v in hidden.to_record().items() if k != "h_m"},
             "region": {**{k: v for k, v in centre.to_record().items() if k != "h_m"}, "half_width_m": _d(half, 3)},
             "satellites": [{**s, "timing_error_s": _d(s["timing_error_s"], 6)} for s in sats],
             "times": {k: v for k, v in tmap.items() if v}, "nominal_frequency_hz": p["nominal_frequency_hz"],
             "offset_hz": _d(float(rng.uniform(-2000, 2000)), 3),
             "drift_hz_per_s": _d(float(rng.uniform(-0.5, 0.5)) if p["drift"] == "yes" else 0.0, 6)}
    if fdoa:
        truth["fdoa_times"] = [_d(float(t), 3) for t in times[::2]]
        truth["times"] = {"SAT1": tmap["SAT1"]}
    noise = {k: p[k] for k in ("frequency_sigma_hz", "timing_sigma_s", "fdoa_sigma_hz", "outlier_probability")}
    obs = DopplerModule().simulate(truth, noise, rng)
    mp = {"nominal_frequency_hz": p["nominal_frequency_hz"], "outlier_probability": p["outlier_probability"]}
    if p["drift"] == "yes":
        mp["drift_sigma_hz_per_s"] = "1"
    return Scenario("doppler", DopplerModule.version, seed, p, truth, noise, obs, {"M5_doppler": mp})


TRACKS_DEFAULTS = {"region": {"lat_deg": "3.139", "lon_deg": "101.6869", "half_width_m": "20000"}, "tracks": 3, "sightings_per_track": 2,
                   "platform": "aircraft", "fix_interval_s": "10", "track_sigma_m": "20", "time_sigma_s": "2",
                   "bearing_sigma_deg": "4", "range_sigma_m": "", "max_range_m": "12000", "outlier_probability": "0",
                   "epoch": "1780272000"}
SPEEDS = {"aircraft": (60.0, 230.0), "vessel": (3.0, 12.0), "vehicle": (8.0, 30.0)}


def tracks(seed: int, params: dict | None = None) -> Scenario:
    """A hidden camera that saw several invented platforms (aircraft, vessels or vehicles) pass, and the
    platforms' reported tracks. Each true path turns gently; fixes are reported every ``fix_interval_s`` with
    position noise; each sighting gives the time read from the picture and, as set, a bearing, a range and a
    visibility limit, drawn by M6's ``simulate``."""
    from ..geo import LocalFrame
    from ..modules.m6_tracks import TracksModule
    p = {**TRACKS_DEFAULTS, **(params or {})}
    rng = _rng("tracks", seed)
    reg = p["region"]
    centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
    half = float(Decimal(reg["half_width_m"]))
    frame = LocalFrame(centre)
    e0, n0 = rng.uniform(-0.5 * half, 0.5 * half, 2)
    lat, lon, _ = frame.to_geodetic(e0, n0, 0.0)
    hidden = GeoPoint(float(lat), float(lon))
    vmin, vmax = SPEEDS[p["platform"]]
    vis = float(Decimal(p["max_range_m"])) if p["max_range_m"] else 12000.0
    t_start = float(Decimal(p["epoch"])) + float(rng.uniform(0, 86400))
    trks, sights = [], []
    for k in range(int(p["tracks"])):
        v = float(rng.uniform(vmin, vmax))
        heading = float(rng.uniform(0, 2 * np.pi))
        turn = float(rng.normal(0, 0.15)) / max(1.0, 2000.0 / v)      # rad per second: gentle
        miss = float(rng.uniform(0.15, 0.7)) * vis * (1 if rng.uniform() < 0.5 else -1)
        duration = 2.4 * vis / v
        # closest approach at the middle of the path, offset sideways by ``miss``
        ce, cn = e0 + miss * np.cos(heading), n0 - miss * np.sin(heading)
        ts = np.arange(0.0, duration + 1e-9, 1.0)
        hs = heading + turn * (ts - duration / 2)
        de, dn = np.cumsum(v * np.sin(hs)), np.cumsum(v * np.cos(hs))
        mid = int(ts.size // 2)
        pe, pn = ce + de - de[mid], cn + dn - dn[mid]
        la, lo, _ = frame.to_geodetic(pe, pn, 0.0)
        t0 = t_start + 600.0 * k
        path = [[_d(t0 + float(t), 3), _d(float(a), 9), _d(float(b), 9)] for t, a, b in zip(ts, la, lo)]
        tid = f"T{k + 1}"
        trks.append({"track_id": tid, "path": path})
        dist = np.hypot(pe - e0, pn - n0)
        seen = np.flatnonzero(dist < vis)
        seen = seen[(seen > 30) & (seen < ts.size - 30)]
        if seen.size:
            for j in sorted(rng.choice(seen, size=min(int(p["sightings_per_track"]), seen.size), replace=False)):
                sights.append({"track_id": tid, "time_s": _d(t0 + float(ts[j]), 3)})
    truth = {"unknown": {k: v for k, v in hidden.to_record().items() if k != "h_m"}, "tracks": trks, "sightings": sights,
             "region": {**{k: v for k, v in centre.to_record().items() if k != "h_m"}, "half_width_m": _d(half, 3)}}
    noise = {k: p[k] for k in ("fix_interval_s", "track_sigma_m", "time_sigma_s", "bearing_sigma_deg", "range_sigma_m",
                                "max_range_m", "outlier_probability")}
    obs = TracksModule().simulate(truth, noise, rng)
    return Scenario("tracks", TracksModule.version, seed, p, truth, noise, obs,
                    {"M6_tracks": {"outlier_probability": p["outlier_probability"]}})


GENERATORS: dict[str, Callable[[int, dict | None], Scenario]] = {"geometry": geometry, "combined": combined, "solar": solar,
                                                                  "terrain": terrain, "acoustic": acoustic, "doppler": doppler,
                                                                  "tracks": tracks}


def generate(generator: str, seed: int, params: dict | None = None) -> Scenario:
    if generator not in GENERATORS:
        raise KeyError(f"unknown generator {generator!r}")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 53:
        raise ValueError("seed must be an integer between 0 and 2**53 - 1")
    return GENERATORS[generator](seed, params)


def save_scenario(scenario: Scenario, folder: Path) -> Path:
    """Write a scenario as ``<scenario_id>.json``. Never overwrites a file with different content."""
    folder.mkdir(parents=True, exist_ok=True)
    data = scenario.to_bytes()
    path = folder / f"{scenario.scenario_id}.json"
    if path.exists():
        if path.read_bytes() != data:
            raise FileExistsError(f"{path} exists with different content")
        return path
    tmp = path.with_suffix(".json.part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


def load_scenario(path: Path) -> Scenario:
    """Read a scenario file and check its identifier and canonical form."""
    raw = Path(path).read_bytes()
    doc = json.loads(raw)
    if doc.get("format") != FORMAT:
        raise ValueError("not a scenario file")
    sid = doc.pop("scenario_id", None)
    doc.pop("format")
    sc = Scenario(**doc)
    if sc.scenario_id != sid or sc.to_bytes() != raw:
        raise ValueError("scenario file does not match its identifier (edited or not canonical)")
    return sc


def generator_info() -> dict:
    return {"application_version": __version__, "generators": sorted(GENERATORS)}
