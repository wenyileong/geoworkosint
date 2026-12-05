"""Phase 6: the M4 acoustic module (TDOA and flash-to-bang) and its calibration.

Covers: T-MOD-008, T-CAL-004
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalFrame, LocalGrid, inverse
from geoworkosint.modules import AcousticModule, InputError
from geoworkosint.modules.m4_acoustic import sound_speed
from geoworkosint.schemas import errors
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import run_generic_calibration, scenario_constraints

M = AcousticModule()


def _con(seed=1, **params):
    sc = generate("acoustic", seed, params)
    return sc, [c for c in scenario_constraints(sc) if c.module.name == "M4_acoustic"][0]


def test_speed_of_sound():
    """Covers: T-MOD-008"""
    assert float(sound_speed(0)) == pytest.approx(331.3)
    assert float(sound_speed(20)) == pytest.approx(343.2, abs=0.1)
    assert float(sound_speed(35)) - float(sound_speed(0)) == pytest.approx(20.7, abs=0.2)


def test_inputs_are_checked():
    """Covers: T-MOD-008"""
    sc, con = _con()
    obs = con.observations
    assert not [i for i in M.validate_inputs(obs, con.params) if i.level == "error"]
    codes = lambda o, p=con.params: {i.code for i in M.validate_inputs(o, p)}          # noqa: E731
    assert "temperature_assumed" in codes([o for o in obs if o["kind"] != "air_temperature"])
    assert "sensor_unknown" in codes([o for o in obs if not (o["kind"] == "position" and o["value"]["point_id"] == "S2")])
    assert "clock_unlinked" in codes([o for o in obs if o["kind"] != "clock_offset"])
    dup = copy.deepcopy(obs)
    dup.append(copy.deepcopy([o for o in obs if o["kind"] == "acoustic_onset"][0]))
    assert "onset_duplicate" in codes(dup)
    bad = copy.deepcopy(obs)
    for o in bad:
        if o["kind"] == "acoustic_onset":
            o["reference_frame"]["time"] = "utc"
            break
    assert "onset_invalid" in codes(bad)
    assert "too_few" in codes([o for o in obs if o["kind"] in ("position", "air_temperature")] +
                              [o for o in obs if o["kind"] == "acoustic_onset"][:2])
    assert "param_range" in codes(obs, {"outlier_probability": "0.9"})
    assert "clock_unknown" in codes(obs, {"reference_clock": "nope"})
    assert "kind_unsupported" in codes(obs + [{"kind": "bearing", "value": {}, "uncertainty": {"type": "normal", "sigma": "1"}}])
    with pytest.raises(InputError):
        M.likelihood(LocalGrid(GeoPoint(3.1, 101.6), 100, 10), [o for o in obs if o["kind"] == "position"], {})


def test_simulated_observations_are_valid_records():
    """Covers: T-MOD-008"""
    sc, _ = _con(2, sync_reference="yes", flash_sensors=2)
    kinds = {o["kind"] for o in sc.observations}
    assert kinds == {"position", "air_temperature", "acoustic_onset", "clock_offset", "flash_to_bang"}
    for o in sc.observations:
        rec = {"id": "obs_" + "0" * 32, "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
               **o, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
        assert errors("observation", rec) == [], o


def test_noise_free_readings_peak_at_the_source():
    """Covers: T-MOD-008"""
    for extra in ({}, {"sync_reference": "yes"}):
        sc, con = _con(3, onset_sigma_s="0.0005", sync_sigma_s="0.0005", position_sigma_m="0.01", temperature_sigma_c="0.1", **extra)
        truth = GeoPoint.from_record(sc.truth["unknown"])
        g = LocalGrid(truth, 40.0, 2.0)
        f = M.likelihood(g, con.observations, con.params)
        r, c = np.unravel_index(int(np.argmax(f.values)), f.values.shape)
        lat, lon = g.latlon()
        assert inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m < 2.5


def test_flash_to_bang_alone_gives_a_ring():
    """Covers: T-MOD-008"""
    src = GeoPoint(3.1, 101.6)
    fr = LocalFrame(src)
    lat, lon, _ = fr.to_geodetic(800.0, 0.0, 0.0)
    v = float(sound_speed(20))
    obs = [{"kind": "position", "value": {"point_id": "V1", "lat_deg": str(float(lat)), "lon_deg": str(float(lon))}, "units": "metre",
            "uncertainty": {"type": "normal", "sigma": "1"}, "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}},
           {"kind": "air_temperature", "value": {"celsius": "20"}, "units": "celsius", "uncertainty": {"type": "normal", "sigma": "0.5"},
            "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}}]
    for k in range(2):                            # two flashes seen from the same place: same range twice
        obs.append({"kind": "flash_to_bang", "value": {"event_id": f"E{k}", "sensor_id": "V1", "delay_s": str(800.0 / v)}, "units": "second",
                    "uncertainty": {"type": "normal", "sigma": "0.02"},
                    "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}})
    g = LocalGrid(src, 1600.0, 20.0)
    f = M.likelihood(g, obs, {})
    best = f.values > f.values.max() - 2
    la, lo = g.latlon()
    d = np.array([inverse(GeoPoint(float(a), float(b)), GeoPoint(float(lat), float(lon))).distance_m for a, b in zip(la[best], lo[best])])
    assert d.size > 50 and np.all(np.abs(d - 800.0) < 40)


def test_a_wrong_synchronisation_is_set_aside():
    """Covers: T-MOD-008"""
    sc, con = _con(4, sync_error_s="0.3", stated_outlier_probability="0.05")
    truth = GeoPoint.from_record(sc.truth["unknown"])
    w = M.outlier_weights(truth, con.observations, con.params)
    top = max(w[1:], key=lambda x: float(x["probability"]))
    assert con.observations[top["observation"]]["kind"] == "clock_offset" and float(top["probability"]) > 0.99
    # without the gross-error component the wrong reading drags the result away
    g = LocalGrid(truth, 60.0, 3.0)
    robust = M.likelihood(g, con.observations, con.params).values
    naive = M.likelihood(g, con.observations, {**con.params, "outlier_probability": "0"}).values
    centre = (robust.shape[0] // 2, robust.shape[1] // 2)
    assert robust.max() - robust[centre] < 6 < naive.max() - naive[centre]


def test_leaving_one_reading_out_matches_direct_computation():
    """The rank-one updates for 'reading i is the gross one' against removing the reading outright.

    Covers: T-MOD-008
    """
    sc, con = _con(5, sync_reference="yes", flash_sensors=1)
    P, _ = M.parse(con.observations, {"outlier_probability": "0.05"})
    P["design"] = M._design(P, LocalFrame(GeoPoint.from_record(sc.truth["unknown"])))
    ex, ny, v = np.array([5.0, -300.0, 900.0]), np.array([0.0, 250.0, -40.0]), 345.0
    mix = M._loglik(P, ex, ny, v)
    P0 = {**P, "eps": 0.0}
    sid, six, xy, y, var, A, terms = P["design"]
    n = len(y)
    comps = [n * np.log1p(-0.05) + M._loglik(P0, ex, ny, v)]
    for i in range(n):
        keep = [j for j in range(n) if j != i]
        Q = {**P0, "design": (sid, six, xy, y[keep], var[keep], A[keep], [terms[j] for j in keep])}
        comps.append(np.log(0.05) + (n - 1) * np.log1p(-0.05) + M._loglik(Q, ex, ny, v) - np.log(P["range_s"]))
    assert np.max(np.abs(mix - np.logaddexp.reduce(np.array(comps), axis=0))) < 1e-6


# --------------------------------------------------------------------------- T-CAL-004
@pytest.mark.parametrize("params", [{}, {"sync_error_s": "0.2", "stated_outlier_probability": "0.05"},
                                    {"sensors": 3, "sync_reference": "yes", "flash_sensors": 2}])
def test_m4_regions_contain_the_truth_at_their_nominal_rate(params):
    """Covers: T-CAL-004"""
    res = run_generic_calibration("acoustic", params, range(100, 130))
    assert res.outside_grid == 0 and res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())
