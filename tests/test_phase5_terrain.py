"""Phase 5: elevation grids, horizon profiles and the M3 terrain module.

Covers: T-TERRAIN-001, T-TERRAIN-002, T-MOD-007, T-CAL-003
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalFrame, LocalGrid, inverse
from geoworkosint.geodata.layers import LayerError
from geoworkosint.geodata.terrain import EARTH_RADIUS_M, DemGrid, horizon, prepare_dem, ray_distances
from geoworkosint.modules import InputError, TerrainModule
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import run_generic_calibration, scenario_constraints
from geoworkosint.sim.scenario import terrain_dem

C = GeoPoint(3.139, 101.6869)


def _flat(height=0.0, half=20_000.0, step=50.0):
    n = int(2 * half / step) + 1
    return DemGrid(C, half, step, np.full((n, n), height), "0" * 64)


# --------------------------------------------------------------------------- T-TERRAIN-001: grids and horizons
def test_bilinear_heights_and_edges():
    """Covers: T-TERRAIN-001"""
    dem = _flat()
    axis = np.arange(dem.size) * dem.step_m - dem.half_width_m
    dem.heights = np.add.outer(axis * 0.01, axis * 0.02)          # z = 0.02 e + 0.01 n
    assert dem.height(1234.5, -678.9) == pytest.approx(0.02 * 1234.5 + 0.01 * -678.9)
    assert np.isnan(dem.height(25_000, 0))


def test_a_wall_at_a_known_distance_gives_the_expected_horizon():
    """Covers: T-TERRAIN-001"""
    dem = _flat()
    e = np.arange(dem.size) * dem.step_m - dem.half_width_m
    dem.heights[:, (e >= 8_000) & (e <= 9_000)] = 300.0            # a 300 m wall from 8 to 9 km east
    for k in (0.0, 0.13):
        got = horizon(dem, [0.0], [0.0], [90.0, 270.0], eye_height_m=1.6, max_range_m=15_000, refraction=k)[0]
        d = ray_distances(dem.step_m, 15_000)
        d_wall = d[(d >= 8_000) & (d <= 9_000)][0]
        expect = math.degrees(math.atan2(300.0 - 1.6 - d_wall ** 2 * (1 - k) / (2 * EARTH_RADIUS_M), d_wall))
        assert got[0] == pytest.approx(expect, abs=1e-9)
        # westwards the land is flat and curves away: the horizon is just below level
        assert -0.1 < got[1] < 0


def test_horizons_are_unknown_off_the_model():
    """Covers: T-TERRAIN-001"""
    dem = _flat(half=5_000)
    assert np.isnan(horizon(dem, [6_000.0], [0.0], [0.0])).all()
    with pytest.raises(LayerError):
        prepare_dem(b"", "x.tif", "0" * 64, C, 1000.0, 5000.0)


def test_worker_resamples_a_projected_plane_onto_the_local_grid(tmp_path):
    """Covers: T-TERRAIN-001"""
    import rasterio
    from pyproj import Transformer
    from rasterio.transform import from_origin
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32647", always_xy=True)
    cx, cy = to_utm.transform(C.lon_deg, C.lat_deg)
    n, step = 400, 30.0
    west, north = cx - n * step / 2, cy + n * step / 2
    X, Y = np.meshgrid(west + (np.arange(n) + 0.5) * step, north - (np.arange(n) + 0.5) * step)
    z = (0.05 * (X - cx) - 0.03 * (Y - cy) + 500).astype("float32")
    path = tmp_path / "plane.tif"
    with rasterio.open(path, "w", driver="GTiff", width=n, height=n, count=1, dtype="float32", crs="EPSG:32647",
                       transform=from_origin(west, north, step, step), nodata=-9999.0) as ds:
        ds.write(z, 1)
    dem = prepare_dem(path.read_bytes(), "plane.tif", "1" * 64, C, 5_000.0, 100.0)
    frame = LocalFrame(C)
    for e, nn in ((0.0, 0.0), (2_000.0, -3_000.0), (-4_500.0, 4_000.0)):
        lat, lon, _ = frame.to_geodetic(e, nn, 0.0)
        x, y = to_utm.transform(float(lon), float(lat))
        assert float(dem.height(e, nn)) == pytest.approx(0.05 * (x - cx) - 0.03 * (y - cy) + 500, abs=0.05)
    assert dem.digest() == prepare_dem(path.read_bytes(), "plane.tif", "1" * 64, C, 5_000.0, 100.0).digest()


# --------------------------------------------------------------------------- T-TERRAIN-002: synthetic landscapes
def test_synthetic_landscapes_are_reproducible():
    """Covers: T-TERRAIN-002"""
    a, b = generate("terrain", 3), generate("terrain", 3)
    assert a.to_bytes() == b.to_bytes()
    dem = terrain_dem(a.params)
    assert np.nanmax(dem.heights) - np.nanmin(dem.heights) > 200       # hills, not a plain
    assert not np.isnan(dem.heights).any()


# --------------------------------------------------------------------------- T-MOD-007: M3
def _module_and_obs(seed=2, **params):
    sc = generate("terrain", seed, params)
    con = [c for c in scenario_constraints(sc) if c.module.name == "M3_terrain"][0]
    return sc, con


def test_m3_checks_inputs():
    """Covers: T-MOD-007"""
    sc, con = _module_and_obs()
    m, obs, prm = con.module, con.observations, con.params
    assert not [i for i in m.validate_inputs(obs, prm) if i.level == "error"]
    assert "dem_mismatch" in {i.code for i in m.validate_inputs(obs, {**prm, "dem_sha256": "f" * 64})}
    assert "dem_missing" in {i.code for i in TerrainModule().validate_inputs(obs, prm)}
    assert "too_few" in {i.code for i in m.validate_inputs(obs[:2], prm)}
    mixed = copy.deepcopy(obs)
    mixed[0]["reference_frame"]["angle"] = "image_axes"
    assert "frames_mixed" in {i.code for i in m.validate_inputs(mixed, prm)}
    bad = copy.deepcopy(obs)
    bad[0]["uncertainty"]["sigma"] = "0"
    assert "sigma_range" in {i.code for i in m.validate_inputs(bad, prm)}
    assert "param_range" in {i.code for i in m.validate_inputs(obs, {**prm, "refraction": "3"})}
    narrow = copy.deepcopy(_module_and_obs(frame="image_axes", field_of_view_deg="5")[1].observations)
    assert "narrow_skyline" in {i.code for i in m.validate_inputs(narrow, prm)}
    with pytest.raises(InputError):
        m.likelihood(LocalGrid(C, 1000, 500), obs[:2], prm)


def test_noise_free_skyline_peaks_at_the_truth():
    """Covers: T-MOD-007"""
    sc, con = _module_and_obs(4, elevation_sigma_deg="0.02", pitch_sigma_deg="0")
    truth = GeoPoint.from_record(sc.truth["unknown"])
    grid = LocalGrid(truth, 600.0, 30.0)
    f = con.module.likelihood(grid, con.observations, {**con.params, "common_offset_sigma_deg": "0"})
    r, c = np.unravel_index(int(np.argmax(f.values)), f.values.shape)
    lat, lon = grid.latlon()
    assert inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m < 120
    assert f.params["dem_sha256"] == con.params["dem_sha256"]


def test_horizon_cache_does_not_change_results():
    """Covers: T-MOD-007"""
    sc, con = _module_and_obs(5)
    grid = LocalGrid(GeoPoint.from_record(sc.truth["unknown"]), 1000.0, 100.0)
    first = con.module.likelihood(grid, con.observations, con.params).values
    again = con.module.likelihood(grid, con.observations, con.params).values
    fresh = TerrainModule(con.module.dem).likelihood(grid, con.observations, con.params).values
    assert np.array_equal(first, again) and np.array_equal(first, fresh)


def test_a_shared_offset_is_absorbed_but_not_independent_noise():
    """A constant shift of every point (a pitch error) costs little; the same shift as scatter costs more.

    Covers: T-MOD-007
    """
    sc, con = _module_and_obs(6)
    truth = GeoPoint.from_record(sc.truth["unknown"])
    grid = LocalGrid(truth, 60.0, 60.0)          # one cell row around the truth
    base = con.module.likelihood(grid, con.observations, con.params).values[1, 1]
    shifted, scattered = copy.deepcopy(con.observations), copy.deepcopy(con.observations)
    for k, (a, b) in enumerate(zip(shifted, scattered)):
        a["value"]["elevation_deg"] = str(float(a["value"]["elevation_deg"]) + 0.15)
        b["value"]["elevation_deg"] = str(float(b["value"]["elevation_deg"]) + (0.15 if k % 2 else -0.15))
    s = con.module.likelihood(grid, shifted, con.params).values[1, 1]
    x = con.module.likelihood(grid, scattered, con.params).values[1, 1]
    assert base - s < base - x


def test_simulated_skylines_are_valid_records():
    """Covers: T-MOD-007"""
    from geoworkosint.schemas import errors
    sc, _ = _module_and_obs(7, frame="image_axes")
    for n, o in enumerate(sc.observations):
        rec = {"id": f"obs_{n:032x}", "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
               **o, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
        assert errors("observation", rec) == []
    assert all(o["reference_frame"]["angle"] == "image_axes" for o in sc.observations)


# --------------------------------------------------------------------------- T-CAL-003: calibration
def test_m3_regions_contain_the_truth_at_their_nominal_rate():
    """Covers: T-CAL-003"""
    res = run_generic_calibration("terrain", {}, range(40))
    assert res.outside_grid == 0 and res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())


def test_image_axes_skylines_locate_the_camera():
    """Covers: T-CAL-003"""
    from geoworkosint.infer.regions import credible_region
    from geoworkosint.sim.calibration import infer_any
    sc = generate("terrain", 1, {"frame": "image_axes"})
    post = infer_any(sc)
    cell = post.cells.locate_point(GeoPoint.from_record(sc.truth["unknown"]))
    assert cell >= 0 and credible_region(post, 0.95)[cell]
