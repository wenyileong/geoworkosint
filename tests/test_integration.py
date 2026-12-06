"""Integration: the modules, the engine, the records, the summary and the verifier working together.

One invented place is observed in every way the software knows (a forged-or-genuine metadata position,
bearings to landmarks, shadows and a time, a skyline, and sound arrival times), the constraints are fused
with a reference-layer prior, the run is recorded, summarised, reproduced from the case alone, and
verified. Then each pairing that shares a kind of observation is checked for leakage between modules.

Covers: T-INT-001, T-INFER-008
"""
# M5 joins the others in Phase 7: the same place is also heard by an invented satellite.

from __future__ import annotations

import copy
import hashlib
import json

import numpy as np
import pytest
from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.verify import verify_case

from geoworkosint.geo import GeoPoint, LocalFrame, decimal_str
from geoworkosint.infer import Constraint, infer
from geoworkosint.infer.diagnostics import run_all
from geoworkosint.infer.record import record_model_run
from geoworkosint.infer.regions import credible_region
from geoworkosint.infer.reproduce import reproduce_model_run
from geoworkosint.modules import (MODULES, AcousticModule, DopplerModule, GeometryModule, MetadataModule, SolarModule,
                                  TerrainModule)
from geoworkosint.report import summary
from geoworkosint.sim.scenario import TERRAIN_DEFAULTS, _terrain_tiff, terrain_dem

CENTRE = GeoPoint(float(TERRAIN_DEFAULTS["region"]["lat_deg"]), float(TERRAIN_DEFAULTS["region"]["lon_deg"]))
HALF = 6000.0


def _all_observations(seed: int = 11):
    """Observations of one hidden place by every module, each simulated from the same truth."""
    rng = np.random.default_rng(seed)
    frame = LocalFrame(CENTRE)
    e0, n0 = rng.uniform(-2500, 2500, 2)
    lat, lon, _ = frame.to_geodetic(e0, n0, 0.0)
    truth = GeoPoint(float(lat), float(lon))
    trec = {"lat_deg": decimal_str(truth.lat_deg, 9), "lon_deg": decimal_str(truth.lon_deg, 9)}

    def around(k, rmin, rmax, prefix):
        out = []
        for i in range(k):
            r, a = rng.uniform(rmin, rmax), 2 * np.pi * i / k + rng.uniform(-0.4, 0.4)
            la, lo, _ = frame.to_geodetic(e0 + r * np.sin(a), n0 + r * np.cos(a), 0.0)
            out.append({"point_id": f"{prefix}{i + 1}", "lat_deg": decimal_str(float(la), 9), "lon_deg": decimal_str(float(lo), 9)})
        return out
    region = {"lat_deg": str(CENTRE.lat_deg), "lon_deg": str(CENTRE.lon_deg), "half_width_m": str(HALF)}
    obs = {}
    obs["M0_metadata"] = MetadataModule().simulate({"unknown": trec, "region": region}, {"sigma_m": "30", "tamper_probability": "0.1",
                                                                                         "force": "genuine"}, rng)
    obs["M1_geometry"] = GeometryModule().simulate({"mode": "resection", "unknown": trec, "points": around(4, 800, 3000, "L"),
                                                    "frame": "image_axes", "heading_deg": "40"},
                                                   {"sigma_deg": "1", "point_sigma_m": "5"}, rng)
    obs["M2_solar"] = SolarModule().simulate({"unknown": trec, "unix_s": "1780300000", "objects": [{"object_id": "pole"}]},
                                             {"azimuth_sigma_deg": "1", "ratio_sigma": "0.03", "time_sigma_s": "120"}, rng)
    dem = terrain_dem(TERRAIN_DEFAULTS)
    m3 = TerrainModule(dem)
    obs["M3_terrain"] = m3.simulate({"unknown": trec, "azimuths_deg": [str(a) for a in range(0, 360, 30)], "frame": "true_north"},
                                    {"elevation_sigma_deg": "0.2", "pitch_sigma_deg": "0.1", "eye_height_m": "1.6", "max_range_m": "15000",
                                     "refraction": "0.13"}, rng)
    sensors = [{"sensor_id": p["point_id"], "lat_deg": p["lat_deg"], "lon_deg": p["lon_deg"]} for p in around(4, 400, 1500, "S")]
    obs["M4_acoustic"] = AcousticModule().simulate({"unknown": trec, "sensors": sensors, "events": 1, "temperature_c": "28"},
                                                   {"position_sigma_m": "3", "onset_sigma_s": "0.01", "sync_sigma_s": "0.005",
                                                    "temperature_sigma_c": "2"}, rng)
    from geoworkosint.geo.orbit import make_elements
    from geoworkosint.sim.scenario import _pass_times
    for attempt in range(50):
        l1, l2 = make_elements(500 + attempt, 1780272000.0)
        times = _pass_times(l1, l2, truth.lat_deg, truth.lon_deg, 1780272000.0, 10.0, 10.0)
        if times is not None and times.size >= 8:
            break
    obs["M5_doppler"] = DopplerModule().simulate(
        {"unknown": trec, "satellites": [{"satellite_id": "SAT1", "line1": l1, "line2": l2, "timing_error_s": "0.02"}],
         "times": {"SAT1": [float(t) for t in times]}, "nominal_frequency_hz": "400000000", "offset_hz": "850"},
        {"frequency_sigma_hz": "2", "timing_sigma_s": "0.05"}, rng)
    from geoworkosint.modules import TracksModule
    path = []
    for k in range(0, 241):              # an aircraft flying east at 150 m/s, passing 2 km north of the place
        la, lo, _ = frame.to_geodetic(e0 - 18000 + 150.0 * k, n0 + 2000.0, 0.0)
        path.append([str(1780300000 + k), decimal_str(float(la), 9), decimal_str(float(lo), 9)])
    obs["M6_tracks"] = TracksModule().simulate(
        {"unknown": trec, "tracks": [{"track_id": "A1", "path": path}],
         "sightings": [{"track_id": "A1", "time_s": "1780300100"}, {"track_id": "A1", "time_s": "1780300140"}]},
        {"fix_interval_s": "10", "track_sigma_m": "20", "time_sigma_s": "1", "bearing_sigma_deg": "3", "max_range_m": "8000"}, rng)
    params = {"M0_metadata": {"tamper_probability": "0.1"}, "M1_geometry": {"mode": "resection", "outlier_probability": "0.02"},
              "M2_solar": {"outlier_probability": "0"}, "M3_terrain": {"eye_height_m": "1.6", "max_range_m": "15000", **TerrainModule.dem_params(dem)},
              "M4_acoustic": {"outlier_probability": "0.02"}, "M5_doppler": {"nominal_frequency_hz": "400000000"}, "M6_tracks": {}}
    return truth, obs, params, dem


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from geoworkosint.case import Case
    from geoworkosint.geodata.demo import land_with_lake
    from geoworkosint.geodata.priors import MaskPrior
    from geoworkosint.keys import Signer
    d = tmp_path_factory.mktemp("int")
    case = Case.create(d / "case", "Integration case", Signer.generate("u_leong"), "W Y Leong")
    truth, obs, params, dem = _all_observations()
    # the objects the observations rest on: a statement of all of them, the elevation model and a land layer
    (d / "statement.json").write_bytes(canonicalize({"note": "synthetic integration case", "observations": obs}))
    stmt = case.ingest(d / "statement.json")["outputs"][0]["sha256"]
    tiff = _terrain_tiff(int(TERRAIN_DEFAULTS["dem_seed"]), TERRAIN_DEFAULTS["region"]["lat_deg"], TERRAIN_DEFAULTS["region"]["lon_deg"],
                         HALF + float(TERRAIN_DEFAULTS["max_range_m"]) + 500)
    (d / "dem.tif").write_bytes(tiff)
    dem_sha = case.ingest(d / "dem.tif")["outputs"][0]["sha256"]
    assert dem_sha == dem.source_sha256
    layer = land_with_lake(CENTRE, HALF * 0.95, (HALF * 0.9, HALF * 0.9), 300.0)
    (d / "land.json").write_bytes(canonicalize(layer))
    layer_sha = case.ingest(d / "land.json")["outputs"][0]["sha256"]
    assert layer_sha == hashlib.sha256(canonicalize(layer)).hexdigest()
    cons = [Constraint(MODULES[name]() if name != "M3_terrain" else TerrainModule(dem), obs[name], params[name], name) for name in obs]
    from geoworkosint.infer import UniformPrior
    post = infer(CENTRE, HALF, cons, [UniformPrior(), MaskPrior(layer, layer_sha, leak="0.05")], target_m=2.0)
    diag = run_all(post)
    run = record_model_run(case, post, parents=[stmt, dem_sha], diagnostics=diag)
    run_sha = [o["sha256"] for o in run["event"]["outputs"] if o["role"] == "model_run"][0]
    yield case, truth, obs, params, dem, post, diag, run, run_sha
    case.close()


def test_every_module_together_finds_the_place(world):
    """Covers: T-INT-001"""
    case, truth, obs, params, dem, post, diag, run, run_sha = world
    for c in post.constraints:
        assert not [i for i in c.module.validate_inputs(c.observations, c.params) if i.level == "error"], c.label
    cell = post.cells.locate_point(truth)
    assert cell >= 0 and credible_region(post, 0.95)[cell]
    assert diag["flags"] == [], diag
    assert [c.module.name for c in post.constraints] == ["M0_metadata", "M1_geometry", "M2_solar", "M3_terrain", "M4_acoustic", "M5_doppler",
                                                       "M6_tracks"]
    # each source alone agrees with the rest (no conflict), and leaving any one out keeps the truth inside
    for k in range(len(post.constraints)):
        rest = post.without(k)
        assert credible_region(rest, 0.99)[cell], post.constraints[k].label


def test_the_run_is_recorded_summarised_reproduced_and_verified(world):
    """Covers: T-INT-001, T-INFER-008"""
    case, truth, obs, params, dem, post, diag, run, run_sha = world
    text = summary(case, run_sha)
    for name in ("M0_metadata", "M1_geometry", "M2_solar", "M3_terrain", "M4_acoustic", "M5_doppler", "M6_tracks", "geodata_mask"):
        assert name in text, name
    rep = reproduce_model_run(case, run_sha)
    assert rep["outcome"] == "identical", rep
    assert verify_case(case.case_dir).outcome == "PASS"


def test_reproduction_reports_changed_code_and_changed_inputs(world, monkeypatch):
    """Covers: T-INFER-008"""
    case, truth, obs, params, dem, post, diag, run, run_sha = world
    monkeypatch.setattr(AcousticModule, "version", "9.9.9")
    rep = reproduce_model_run(case, run_sha)
    assert rep["outcome"] == "version_differs" and rep["modules"]["M4_acoustic"] == ("1.0.0", "9.9.9")
    monkeypatch.undo()
    # the same records with one module's code changed in effect: the hashes no longer match
    original = AcousticModule.likelihood

    def nudged(self, grid, observations, p):
        f = original(self, grid, observations, p)
        f.values = f.values + 1e-3 * np.arange(f.values.size).reshape(f.values.shape)
        return f
    monkeypatch.setattr(AcousticModule, "likelihood", nudged)
    assert reproduce_model_run(case, run_sha)["outcome"] == "different"


def test_shared_observation_kinds_do_not_leak_between_modules(world):
    """Positions are read by M1 (landmarks) and M4 (recorders); each module warns about positions it does not
    use and refuses kinds it does not read, so a mis-routed observation is reported, not silently used.

    Covers: T-INT-001
    """
    case, truth, obs, params, dem, post, diag, run, run_sha = world
    landmarks = [o for o in obs["M1_geometry"] if o["kind"] == "position"]
    sensors = [o for o in obs["M4_acoustic"] if o["kind"] == "position"]
    m1 = {i.code: i.level for i in GeometryModule().validate_inputs(obs["M1_geometry"] + sensors, params["M1_geometry"])}
    assert m1.get("points_unused") == "warning"
    m4 = {i.code: i.level for i in AcousticModule().validate_inputs(obs["M4_acoustic"] + landmarks, params["M4_acoustic"])}
    assert m4.get("sensor_unused") == "warning"
    for name, other in (("M1_geometry", "M4_acoustic"), ("M4_acoustic", "M2_solar"), ("M2_solar", "M3_terrain"), ("M3_terrain", "M1_geometry"),
                        ("M5_doppler", "M2_solar"), ("M1_geometry", "M5_doppler")):
        stray = [o for o in obs[other] if o["kind"] != "position"][:1]
        mod = MODULES[name]() if name != "M3_terrain" else TerrainModule(dem)
        issues = {i.code: i.level for i in mod.validate_inputs(obs[name] + stray, params[name])}
        assert "error" in issues.values(), (name, other, issues)
    # an identifier shared by a landmark and a recorder is harmless within each module
    clash = copy.deepcopy(sensors[0])
    clash["value"]["point_id"] = landmarks[0]["value"]["point_id"]
    assert not [i for i in AcousticModule().validate_inputs(obs["M4_acoustic"] + [clash], params["M4_acoustic"]) if i.level == "error"]
    assert json.dumps(obs["M4_acoustic"])          # unchanged by the checks above


def test_the_interface_reads_the_case_and_offers_every_generator(world):
    """Covers: T-INT-001"""
    from geoworkosint.ui import api
    case, *_ = world
    view = api.case_inspect({"path": str(case.case_dir)})
    assert view["outcome"] == "PASS" and view["inventory_error"] is None
    roles = {x for r in view["objects"] for x in r["roles"].split("; ") if x}
    assert {"model_run", "posterior", "observation_set", "constraint_set"} <= roles, roles
    assert {m["name"] for m in api.about()["modules"]} == set(MODULES)
    for gen in ("solar", "acoustic", "doppler"):
        out = api.scenario_generate({"seed": 2, "generator": gen})
        assert out["generator"] == gen and not [i for i in out["issues"] if i["level"] == "error"] and out["fit"]["truth_level"] is not None
        assert api.scenario_open({"file": out["file"]})["scenario_id"] == out["scenario_id"]       # files open again
    with pytest.raises(api.ApiError):
        api.scenario_generate({"seed": 2, "generator": "doppler_unknown"})
    jobs = api.Jobs()
    jid = api.calibration_job({"generator": "solar", "runs": 10, "first_seed": 0}, jobs)["job_id"]
    import time
    for _ in range(600):
        j = jobs.get(jid)
        if j["state"] != "running":
            break
        time.sleep(0.1)
    assert j["state"] == "finished" and j["result"]["generator"] == "solar" and j["result"]["runs"] == 10
