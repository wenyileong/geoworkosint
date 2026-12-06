"""End-to-end synthetic case (the Phase 5 exit gate): images to measurements to M1, M2 and M3 to a report.

An invented camera stands in the synthetic landscape. Two images are drawn from the hidden truth:

* a level photograph whose skyline is the true horizon of the (fine) synthetic elevation model and in
  which surveyed landmarks appear as red posts, with the camera's heading unknown;
* a north-up overhead photograph of a pole's shadow, with a survey staff of the pole's height lying on
  the ground for scale, taken at a stated time.

The images are ingested into a case, each becomes a frame derivative, and the measurements are taken from
the pixels by simple colour rules standing in for an investigator's clicks. The analysis uses a coarser
elevation grid than the one the image was drawn from, so terrain model error is real. All of this is
invented: no real place, person or event is depicted.
"""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str, direct, inverse
from .scenario import TERRAIN_DEFAULTS, _rng, _terrain_tiff

SKY, GROUND, POST = (200, 220, 240), (112, 128, 96), (255, 0, 0)
BASE, TIP, STAFF0, STAFF1, SHADOW, LAWN = (255, 255, 0), (255, 0, 255), (0, 0, 255), (0, 255, 255), (40, 40, 40), (150, 170, 120)
W, H, FOV = 1600, 900, 70.0
OVER = 800
REGION_HALF = 6000.0


@dataclass
class Truth:
    camera: GeoPoint
    heading_deg: float
    unix_s: float
    landmarks: list[dict]


def _png(img: np.ndarray) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(img.astype("uint8")).save(buf, format="PNG")
    return buf.getvalue()


def _pick(seed: int, centre: GeoPoint) -> Truth:
    from ..geo.sun import sun_altaz
    rng = _rng("e2e", seed)
    e, n = rng.uniform(-0.5 * REGION_HALF, 0.5 * REGION_HALF, 2)
    lat, lon, _ = LocalFrame(centre).to_geodetic(e, n, 0.0)
    cam = GeoPoint(float(lat), float(lon))
    heading = float(rng.uniform(0, 360))
    lms = []
    for k, rel in enumerate((-27.0, -9.0, 8.0, 26.0)):
        d = float(rng.uniform(900, 3000))
        p, _ = direct(cam, heading + rel + float(rng.uniform(-3, 3)), d)
        lms.append({"point_id": f"L{k + 1}", "lat_deg": decimal_str(p.lat_deg, 8), "lon_deg": decimal_str(p.lon_deg, 8)})
    start = calendar.timegm((2026, 1, 1, 0, 0, 0))
    for _ in range(2000):
        t = start + float(rng.uniform(0, 365 * 86400))
        alt, _ = sun_altaz(cam.lat_deg, cam.lon_deg, t)
        if 25 <= float(alt[0]) <= 60:
            break
    return Truth(cam, heading, round(t), lms)


def _dem(seed_spec: dict, step: float):
    from ..geodata.terrain import prepare_dem
    reach = REGION_HALF + float(seed_spec["max_range_m"]) + 500
    data = _terrain_tiff(int(seed_spec["dem_seed"]), seed_spec["region"]["lat_deg"], seed_spec["region"]["lon_deg"], reach)
    return data, prepare_dem(data, "synthetic_dem.tif", hashlib.sha256(data).hexdigest(),
                             GeoPoint(float(seed_spec["region"]["lat_deg"]), float(seed_spec["region"]["lon_deg"])), reach - 300, step)


def render_panorama(truth: Truth, dem_fine, centre: GeoPoint) -> bytes:
    """The level photograph: sky above the true horizon, ground below, landmarks as red posts."""
    from ..geodata.terrain import horizon
    f = W / 2 / math.tan(math.radians(FOV / 2))
    cx, cy = W / 2, H / 2
    e0, n0, _ = LocalFrame(centre).to_enu(truth.camera.lat_deg, truth.camera.lon_deg)
    cols = np.arange(W) + 0.5
    rel = np.degrees(np.arctan2(cols - cx, f))
    el = horizon(dem_fine, [float(e0)], [float(n0)], list((truth.heading_deg + rel) % 360), eye_height_m=1.6,
                 max_range_m=float(TERRAIN_DEFAULTS["max_range_m"]), refraction=0.13)[0]
    sky_row = cy - np.tan(np.radians(el)) * np.hypot(cols - cx, f)       # inverse of measure.skyline_point at pitch 0
    rows = np.arange(H)[:, None] + 0.5
    img = np.where((rows < sky_row[None, :])[..., None], np.array(SKY), np.array(GROUND)).astype(float)
    for lm in truth.landmarks:
        az = inverse(truth.camera, GeoPoint(float(lm["lat_deg"]), float(lm["lon_deg"]))).azimuth1_deg
        x = cx + f * math.tan(math.radians(((az - truth.heading_deg + 180) % 360) - 180))
        c = int(round(x - 0.5))
        top = int(math.ceil(sky_row[c])) + 12
        img[top:top + 70, c - 1:c + 2] = POST
    return _png(img)


def render_shadow(truth: Truth) -> tuple[bytes, dict]:
    """The overhead photograph (north up): a pole's base and shadow tip, and a staff as long as the pole."""
    from ..geo.sun import sun_altaz
    alt, az = sun_altaz(truth.camera.lat_deg, truth.camera.lon_deg, truth.unix_s)
    alt, az = float(alt[0]), float(az[0])
    pole_px = 110.0
    length = pole_px / math.tan(math.radians(alt))
    sa = math.radians(az + 180)
    x0, y0 = OVER / 2, OVER / 2
    x1, y1 = x0 + length * math.sin(sa), y0 - length * math.cos(sa)
    img = np.empty((OVER, OVER, 3)); img[:] = LAWN
    for t in np.linspace(0, 1, 600):
        xi, yi = int(x0 + t * (x1 - x0)), int(y0 + t * (y1 - y0))
        img[yi - 1:yi + 2, xi - 1:xi + 2] = SHADOW

    def dot(x, y, colour):
        yy, xx = np.mgrid[0:OVER, 0:OVER]
        img[(xx + 0.5 - x) ** 2 + (yy + 0.5 - y) ** 2 <= 16] = colour
    sx, sy = 80.0, OVER - 80.0
    dot(x0, y0, BASE); dot(x1, y1, TIP); dot(sx, sy, STAFF0); dot(sx + pole_px, sy, STAFF1)
    return _png(img), {"sun_altitude_deg": alt, "sun_azimuth_deg": az}


def _centroid(img: np.ndarray, colour) -> tuple[float, float]:
    m = np.all(img == np.array(colour), axis=-1)
    yy, xx = np.nonzero(m)
    if not len(xx):
        raise ValueError(f"colour {colour} not found")
    return float(xx.mean() + 0.5), float(yy.mean() + 0.5)


def measure_panorama(png: bytes, lens):
    """Skyline points and landmark bearings read from the pixels (standing in for clicks)."""
    from PIL import Image
    from ..media.measure import run_item
    img = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    red = np.all(img == np.array(POST), axis=-1)
    post_cols = np.nonzero(red.any(axis=0))[0]
    groups = np.split(post_cols, np.nonzero(np.diff(post_cols) > 1)[0] + 1)
    items, obs = [], []
    for k, g in enumerate(groups):
        x = float(g.mean() + 0.5)
        y = float(np.nonzero(red[:, int(g.mean())])[0].mean() + 0.5)
        items.append({"tool": "column_bearing", "x": decimal_str(x, 2), "y": decimal_str(y, 2), "sigma_px": "1.5", "point_id": f"L{k + 1}"})
        obs.append(run_item(items[-1], lens))
    sky = np.all(img == np.array(SKY), axis=-1)
    for x in np.linspace(60, W - 60, 14):
        c = int(x)
        if red[:, max(0, c - 4):c + 5].any():
            c += 9
        y = float(np.argmin(sky[:, c]))           # first non-sky row from the top: the skyline
        items.append({"tool": "skyline_point", "x": decimal_str(c + 0.5, 2), "y": decimal_str(y, 2), "sigma_px": "2",
                      "pitch_deg": "0", "pitch_sigma_deg": "0.1", "profile_id": "skyline"})
        obs.append(run_item(items[-1], lens))
    return items, obs


def measure_shadow(png: bytes):
    from PIL import Image
    from ..media.measure import run_item
    img = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    b, t, s0, s1 = (_centroid(img, c) for c in (BASE, TIP, STAFF0, STAFF1))
    items = [{"tool": "segment_azimuth", "p0": [decimal_str(v, 2) for v in b], "p1": [decimal_str(v, 2) for v in t], "sigma_px": "1",
              "image_up_azimuth_deg": "0", "image_up_sigma_deg": "0.5", "object_id": "pole"},
             {"tool": "length_ratio", "numerator": [decimal_str(v, 2) for v in (*b, *t)],
              "denominator": [decimal_str(v, 2) for v in (*s0, *s1)], "sigma_px": "1", "object_id": "pole"}]
    return items, [run_item(i, None) for i in items]


def build_case(case, seed: int = 1, *, workdir: str | Path | None = None) -> dict:
    """Run the whole synthetic case inside ``case``; returns the model run, the report and the truth."""
    from ..geodata.terrain import horizon  # noqa: F401  (the worker must be available)
    from ..infer import Constraint, infer
    from ..infer.diagnostics import run_all
    from ..infer.record import record_model_run
    from ..media.frames import record_frame
    from ..media.measure import Lens, record_measurements, run_item
    from ..modules import GeometryModule, SolarModule
    from ..modules.m3_terrain import TerrainModule
    from ..report import record_summary
    spec = dict(TERRAIN_DEFAULTS)
    centre = GeoPoint(float(spec["region"]["lat_deg"]), float(spec["region"]["lon_deg"]))
    truth = _pick(seed, centre)
    tiff, dem_fine = _dem(spec, float(spec["truth_step_m"]))
    work = Path(workdir or tempfile.mkdtemp(prefix="gwo-e2e-"))
    work.mkdir(parents=True, exist_ok=True)
    files = {"panorama.png": render_panorama(truth, dem_fine, centre), "shadow.png": render_shadow(truth)[0],
             "synthetic_dem.tif": tiff,
             "landmarks.json": json.dumps({"note": "invented survey of four landmarks (synthetic)", "landmarks": truth.landmarks},
                                          indent=1).encode()}
    shas = {}
    for name, data in files.items():
        (work / name).write_bytes(data)
        shas[name] = case.ingest(work / name, justification=f"synthetic exit-gate case: {name}")["outputs"][0]["sha256"]
    from ..media.measure import canonical_lens
    lens = canonical_lens(Lens.from_horizontal_fov(W, H, str(FOV), source="stated"))
    pano = record_frame(case, shas["panorama.png"], 0)
    over = record_frame(case, shas["shadow.png"], 0)
    p_items, p_obs = measure_panorama(case.read_for_analysis(pano["frame_sha256"], "measurement"), lens)
    s_items, s_obs = measure_shadow(case.read_for_analysis(over["frame_sha256"], "measurement"))
    s_items.append({"tool": "stated_time", "unix_s": decimal_str(truth.unix_s + 25.0, 3), "sigma_s": "60", "source": "stated with the image"})
    time_obs = run_item(s_items[-1], None)
    ms_p = record_measurements(case, pano["frame_sha256"], lens, p_items, p_obs)["measurement_set_sha256"]
    ms_s = record_measurements(case, over["frame_sha256"], None, s_items, s_obs + [time_obs])["measurement_set_sha256"]
    positions = [{"kind": "position", "value": lm, "units": "metre", "uncertainty": {"type": "normal", "sigma": "2"},
                  "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}} for lm in truth.landmarks]
    bearings = [o for o in p_obs if o["kind"] == "bearing"]
    skyline = [o for o in p_obs if o["kind"] == "elevation_angle"]
    from ..geodata.terrain import prepare_dem
    dem = prepare_dem(tiff, "synthetic_dem.tif", shas["synthetic_dem.tif"], centre,
                      REGION_HALF + float(spec["max_range_m"]) + 200, float(spec["dem_step_m"]))
    constraints = [
        Constraint(GeometryModule(), positions + bearings, {"mode": "resection", "outlier_probability": "0.02"}, "M1_geometry"),
        Constraint(SolarModule(), [time_obs] + s_obs, {"outlier_probability": "0"}, "M2_solar"),
        Constraint(TerrainModule(dem), skyline, {"eye_height_m": "1.6", "max_range_m": spec["max_range_m"], "outlier_probability": "0.02",
                                                 **TerrainModule.dem_params(dem)}, "M3_terrain"),
    ]
    post = infer(centre, REGION_HALF, constraints, target_m=2.0)    # the landmark fix is a few metres across
    diag = run_all(post)
    run = record_model_run(case, post, parents=[ms_p, ms_s, shas["landmarks.json"], shas["synthetic_dem.tif"]], diagnostics=diag,
                           justification="synthetic exit-gate case: M1, M2 and M3 fused")
    run_sha = [o["sha256"] for o in run["event"]["outputs"] if o["role"] == "model_run"][0]
    report = record_summary(case, run_sha)
    return {"truth": truth, "posterior": post, "model_run": run, "model_run_sha256": run_sha, "report": report,
            "objects": shas, "frames": {"panorama": pano["frame_sha256"], "shadow": over["frame_sha256"]},
            "measurement_sets": [ms_p, ms_s], "diagnostics": diag}
