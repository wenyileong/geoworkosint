"""Phase 7: the M5 Doppler module (received frequencies and frequency differences) and its calibration.

Covers: T-MOD-009, T-CAL-005
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalFrame, LocalGrid, inverse
from geoworkosint.modules import DopplerModule, InputError
from geoworkosint.schemas import errors
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import run_generic_calibration, scenario_constraints

M = DopplerModule()


def _con(seed=1, **params):
    sc = generate("doppler", seed, params)
    return sc, scenario_constraints(sc)[0]


def test_inputs_are_checked():
    """Covers: T-MOD-009"""
    sc, con = _con()
    obs, prm = con.observations, con.params
    codes = lambda o, p=prm: {i.code for i in M.validate_inputs(o, p)}          # noqa: E731
    assert not [i for i in M.validate_inputs(obs, prm) if i.level == "error"]
    assert "param_missing" in codes(obs, {})
    assert "elements_missing" in codes([o for o in obs if o["kind"] != "orbital_elements"])
    two = obs + [copy.deepcopy(obs[0])]
    assert "elements_duplicate" in codes(two)
    other = copy.deepcopy(obs[0])
    other["value"]["satellite_id"] = "SPARE"
    assert "satellite_unused" in codes(obs + [other])
    bad = copy.deepcopy(obs)
    bad[0]["value"]["line1"] = bad[0]["value"]["line1"][:68] + "0" if bad[0]["value"]["line1"][68] != "0" else bad[0]["value"]["line1"][:68] + "1"
    assert "elements_checksum" in codes(bad)
    local = copy.deepcopy(obs)
    local[1]["reference_frame"]["time"] = "local_known_offset"
    assert "time_frame" in codes(local)
    assert "too_few" in codes(obs[:3])
    assert "short_series" in codes(obs[:5])
    assert "kind_unsupported" in codes(obs + [{"kind": "bearing", "value": {}, "uncertainty": {"type": "normal", "sigma": "1"},
                                               "reference_frame": {"time": "utc"}}])
    with pytest.raises(InputError):
        M.likelihood(LocalGrid(GeoPoint(3.1, 101.6), 1000, 500), obs, {})


def test_simulated_observations_are_valid_records():
    """Covers: T-MOD-009"""
    sc, _ = _con(2, fdoa="yes")
    assert sc.to_bytes()                       # scenarios are canonical (no floating-point numbers)
    assert {o["kind"] for o in sc.observations} == {"orbital_elements", "frequency", "frequency_difference"}
    for o in sc.observations:
        rec = {"id": "obs_" + "0" * 32, "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
               **o, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
        assert errors("observation", rec) == [], o


def test_noise_free_readings_peak_at_the_transmitter():
    """Covers: T-MOD-009"""
    for extra in ({}, {"fdoa": "yes"}):
        sc, con = _con(3, frequency_sigma_hz="0.01", fdoa_sigma_hz="0.01", timing_sigma_s="0.001", **extra)
        truth = GeoPoint.from_record(sc.truth["unknown"])
        g = LocalGrid(truth, 400.0, 20.0)
        f = M.likelihood(g, con.observations, con.params).values
        r, c = np.unravel_index(int(np.argmax(f)), f.shape)
        lat, lon = g.latlon()
        assert inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m < 30, extra


def test_the_oscillator_offset_is_integrated_out():
    """A constant added to every received frequency moves nothing: it is the transmitter's offset.

    Covers: T-MOD-009
    """
    sc, con = _con(4)
    g = LocalGrid(GeoPoint.from_record(sc.truth["unknown"]), 20000.0, 2000.0)
    base = M.likelihood(g, con.observations, con.params).values
    shifted = copy.deepcopy(con.observations)
    for o in shifted:
        if o["kind"] == "frequency":
            o["value"]["frequency_hz"] = str(float(o["value"]["frequency_hz"]) + 1500.0)
    moved = M.likelihood(g, shifted, con.params).values
    d = (moved - base) - (moved - base).mean()
    assert np.max(np.abs(d)) < 1e-3 and np.argmax(base) == np.argmax(moved)


def test_earth_rotation_breaks_the_mirror_ambiguity():
    """For a single pass the place mirrored across the ground track fits far worse, because the Earth turns
    beneath the satellite during the pass.

    Covers: T-MOD-009
    """
    from skyfield.api import wgs84
    from geoworkosint.geo.orbit import ecef, itrs_states, range_rate, satellite
    from geoworkosint.geo.sun import _sky, _utc
    sc, con = _con(3, frequency_sigma_hz="0.5", timing_sigma_s="0.01")
    tr = GeoPoint.from_record(sc.truth["unknown"])
    s = sc.truth["satellites"][0]
    sat = satellite(s["line1"], s["line2"])
    ts = np.array([float(t) for t in sc.truth["times"]["SAT1"]])
    _, rr = range_rate(*itrs_states(sat, ts), ecef(np.array([tr.lat_deg]), np.array([tr.lon_deg])))
    tca = ts[np.argmin(np.abs(rr[0]))]
    sp = wgs84.subpoint_of(sat.at(_utc(_sky()[0], np.array([tca - 5, tca, tca + 5]))))
    fr = LocalFrame(GeoPoint(float(sp.latitude.degrees[1]), float(sp.longitude.degrees[1])))
    e, n, _ = fr.to_enu(sp.latitude.degrees, sp.longitude.degrees)
    d = np.array([e[2] - e[0], n[2] - n[0]]) / np.hypot(e[2] - e[0], n[2] - n[0])
    te, tn, _ = fr.to_enu(tr.lat_deg, tr.lon_deg)
    v = np.array([float(te), float(tn)])
    m = 2 * (v @ d) * d - v
    la, lo, _ = fr.to_geodetic(m[0], m[1], 0.0)
    near_truth = M.likelihood(LocalGrid(tr, 20000, 500), con.observations, con.params).values.max()
    near_mirror = M.likelihood(LocalGrid(GeoPoint(float(la), float(lo)), 20000, 500), con.observations, con.params).values.max()
    assert near_mirror < near_truth - 50


def test_a_gross_reading_is_set_aside():
    """Covers: T-MOD-009"""
    sc, con = _con(5)
    obs = copy.deepcopy(con.observations)
    f = [o for o in obs if o["kind"] == "frequency"]
    f[len(f) // 2]["value"]["frequency_hz"] = str(float(f[len(f) // 2]["value"]["frequency_hz"]) + 3000)
    truth = GeoPoint.from_record(sc.truth["unknown"])
    g = LocalGrid(truth, 30000.0, 1000.0)
    lat, lon = g.latlon()

    def err(p):
        v = M.likelihood(g, obs, p).values
        r, c = np.unravel_index(int(np.argmax(v)), v.shape)
        return inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m
    assert err({**con.params, "outlier_probability": "0.02"}) < 2000 < err(con.params)


# --------------------------------------------------------------------------- T-CAL-005
@pytest.mark.parametrize("params", [{}, {"fdoa": "yes"}, {"drift": "yes", "timing_sigma_s": "0.3"}, {"outlier_probability": "0.03"}])
def test_m5_regions_contain_the_truth_at_their_nominal_rate(params):
    """Covers: T-CAL-005"""
    res = run_generic_calibration("doppler", params, range(300, 340))
    assert res.outside_grid == 0 and res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())
