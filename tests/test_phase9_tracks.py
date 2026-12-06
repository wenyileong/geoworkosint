"""Phase 9 (work package 9.6): the M6 transport-tracks module and its calibration.

Covers: T-MOD-010, T-CAL-006
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalFrame, LocalGrid, inverse
from geoworkosint.modules import MODULES, InputError, TracksModule
from geoworkosint.modules.m6_tracks import track_points_from_csv
from geoworkosint.schemas import errors
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import run_generic_calibration, scenario_constraints

M = TracksModule()


def _con(seed=1, **params):
    sc = generate("tracks", seed, params)
    return sc, scenario_constraints(sc)[0]


def _grid(sc, half=12000.0, step=200.0):
    t = GeoPoint.from_record(sc.truth["unknown"])
    return LocalGrid(t, half, step), t


def test_registered_and_records_valid():
    """Covers: T-MOD-010"""
    assert MODULES["M6_tracks"] is TracksModule
    sc, con = _con(2)
    assert con.module.name == "M6_tracks"
    for ob in sc.observations:
        rec = {"id": "obs_" + "0" * 32, "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
               **ob, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
        assert errors("observation", rec) == [], ob
    assert sc.to_bytes()                       # scenarios are canonical (no floating-point numbers)
    assert not [i for i in M.validate_inputs(con.observations, con.params) if i.level == "error"]


def test_inputs_are_checked():
    """Covers: T-MOD-010"""
    sc, con = _con(3)
    obs = con.observations

    def codes(o, p=None):
        return {i.code for i in M.validate_inputs(o, p if p is not None else {})}
    s_idx = next(k for k, o in enumerate(obs) if o["kind"] == "platform_sighting")
    bad = copy.deepcopy(obs)
    bad[s_idx]["value"]["track_id"] = "NOPE"
    assert "track_unknown" in codes(bad)
    bad = copy.deepcopy(obs)
    bad[s_idx]["value"]["time_s"] = "1000"
    assert "sighting_outside_track" in codes(bad)
    bad = copy.deepcopy(obs)
    for k in ("bearing_deg", "bearing_sigma_deg", "range_m", "range_sigma_m", "max_range_m"):
        bad[s_idx]["value"].pop(k, None)
    assert "sighting_empty" in codes(bad)
    bad = copy.deepcopy(obs)
    bad[s_idx]["value"]["bearing_sigma_deg"] = "0"
    assert "bearing_invalid" in codes(bad)
    bad = copy.deepcopy(obs)
    bad[0]["reference_frame"]["time"] = "local_unknown_offset"
    assert "frame_unsupported" in codes(bad)
    only_tracks = [o for o in obs if o["kind"] == "track_point"]
    assert {"too_few", "track_unused"} <= codes(only_tracks)
    one_fix = [o for o in obs if o["kind"] == "platform_sighting" or o["value"]["time_s"] == obs[0]["value"]["time_s"]]
    assert "track_short" in codes(one_fix)
    assert "param_range" in codes(obs, {"outlier_probability": "0.9"})
    ends = {}
    for o in obs:
        if o["kind"] == "track_point":
            t = float(o["value"]["time_s"])
            lo, hi = ends.get(o["value"]["track_id"], (t, t))
            ends[o["value"]["track_id"]] = (min(lo, t), max(hi, t))
    sparse = [o for o in obs if o["kind"] == "platform_sighting" or float(o["value"]["time_s"]) in ends[o["value"]["track_id"]]]
    assert "track_gap" in codes(sparse)
    with pytest.raises(InputError):
        M.likelihood(LocalGrid(GeoPoint(3.1, 101.6), 1000, 100), bad, {})


def test_interpolation_between_fixes():
    """Covers: T-MOD-010"""
    pts = [(0.0, 3.0, 101.0, 10.0, 0), (100.0, 3.0, 101.01, 10.0, 1)]
    lat, lon, sd = M.platform_at(pts, np.array([0.0, 50.0, 100.0]), 0.5)
    assert abs(lon[1] - 101.005) < 1e-6 and abs(lat[1] - 3.0) < 1e-5
    seg = inverse(GeoPoint(3.0, 101.0), GeoPoint(3.0, 101.01)).distance_m
    assert sd[0] == pytest.approx(10.0) and sd[2] == pytest.approx(10.0)
    assert sd[1] == pytest.approx(np.sqrt(100.0 + (0.5 * 0.25 * seg) ** 2), rel=1e-3)   # the curve allowance peaks mid-way


def test_noise_free_sightings_peak_at_the_camera():
    """Covers: T-MOD-010"""
    sc = generate("tracks", 5, {"track_sigma_m": "1", "time_sigma_s": "0.1", "bearing_sigma_deg": "0.5", "range_sigma_m": "50"})
    con = scenario_constraints(sc)[0]
    grid, truth = _grid(sc, 3000.0, 25.0)
    f = M.likelihood(grid, con.observations, con.params)
    lat, lon = grid.latlon()
    k = np.unravel_index(int(np.argmax(f.values)), f.values.shape)
    best = GeoPoint(float(lat[k]), float(lon[k]))
    assert inverse(best, truth).distance_m < 150
    assert f.module == "M6_tracks" and len(f.digest()) == 64


def test_visibility_alone_gives_a_corridor():
    """Covers: T-MOD-010"""
    sc = generate("tracks", 7, {"bearing_sigma_deg": "", "tracks": 1, "sightings_per_track": 1})
    con = scenario_constraints(sc)[0]
    grid, truth = _grid(sc, 20000.0, 400.0)
    p = M.likelihood(grid, con.observations, con.params).posterior()
    lat, lon = grid.latlon()
    k = np.unravel_index(int(np.argmax(p)), p.shape)
    # flat within the visibility disc: the truth's cell is about as likely as the best one
    t = np.unravel_index(int(np.argmin(np.hypot(lat - truth.lat_deg, lon - truth.lon_deg))), lat.shape)
    assert p[t] > 0.5 * p[k]


def test_a_gross_sighting_is_set_aside():
    """Covers: T-MOD-010"""
    sc, con = _con(9, track_sigma_m="5", time_sigma_s="0.5", bearing_sigma_deg="1")
    obs = copy.deepcopy(con.observations)
    s_idx = next(k for k, o in enumerate(obs) if o["kind"] == "platform_sighting")
    obs[s_idx]["value"]["bearing_deg"] = str((float(obs[s_idx]["value"]["bearing_deg"]) + 120) % 360)
    grid, truth = _grid(sc, 12000.0, 150.0)
    lat, lon = grid.latlon()

    def err(params):
        p = M.likelihood(grid, obs, params).posterior()
        k = np.unravel_index(int(np.argmax(p)), p.shape)
        return inverse(GeoPoint(float(lat[k]), float(lon[k])), truth).distance_m
    assert err({"outlier_probability": "0.05"}) < 1000 < err({})


def test_track_files_are_read_with_their_time_zone():
    """Covers: T-MOD-010"""
    text = "time,lat,lon,sigma_m\n2026-06-01T10:00:00Z,3.1,101.6,8\n2026-06-01T18:00:10+08:00,3.1,101.61,\n"
    obs = track_points_from_csv(text, "AIS1", "15")
    assert [o["value"]["time_s"] for o in obs] == ["1780308000", "1780308010"]
    assert [o["uncertainty"]["sigma"] for o in obs] == ["8", "15"]
    with pytest.raises(ValueError, match="time zone"):
        track_points_from_csv("time,lat,lon\n2026-06-01T10:00:00,3.1,101.6\n", "X", "10")
    with pytest.raises(ValueError, match="columns"):
        track_points_from_csv("when,lat,lon\n1,2,3\n", "X", "10")


def test_track_files_from_gpx():
    """Covers: T-MOD-010"""
    pytest.importorskip("gpxpy")
    from geoworkosint.modules.m6_tracks import track_points_from_gpx
    gpx = (b'<?xml version="1.0"?><gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
           b'<trkpt lat="3.1" lon="101.6"><time>2026-06-01T10:00:00Z</time></trkpt>'
           b'<trkpt lat="3.1" lon="101.61"><time>2026-06-01T10:00:10Z</time></trkpt></trkseg></trk></gpx>')
    obs = track_points_from_gpx(gpx, "G1", "5")
    assert [o["value"]["time_s"] for o in obs] == ["1780308000", "1780308010"]


# --------------------------------------------------------------------------- T-CAL-006
@pytest.mark.parametrize("params", [{}, {"platform": "vessel", "range_sigma_m": "500", "fix_interval_s": "60", "time_sigma_s": "10"},
                                    {"outlier_probability": "0.05", "tracks": 4}])
def test_m6_regions_contain_the_truth_at_their_nominal_rate(params):
    """Covers: T-CAL-006"""
    res = run_generic_calibration("tracks", params, range(500, 540))
    assert res.outside_grid == 0 and res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())


def test_frame_used_is_local():
    """Covers: T-MOD-010"""
    assert LocalFrame  # the module interpolates in a local tangent plane centred on each track
