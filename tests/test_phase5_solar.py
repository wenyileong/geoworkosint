"""Phase 5: the Sun's position (Skyfield wrapper) and the M2 solar module.

Covers: T-SUN-001, T-MOD-006, T-CAL-002
"""

from __future__ import annotations

import calendar
import copy
import warnings

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalGrid
from geoworkosint.geo.sun import sun_altaz
from geoworkosint.modules import InputError, SolarModule
from geoworkosint.schemas import errors
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import run_generic_calibration

M2 = SolarModule()
KL = GeoPoint(3.139, 101.6869)


def _t(*ymdhms):
    return calendar.timegm(ymdhms)


# --------------------------------------------------------------------------- T-SUN-001: the wrapper
def test_wrapper_matches_skyfield_topocentric_computation():
    """Rotating the geocentric direction leaves out only parallax (under 9 arcseconds).

    Covers: T-SUN-001
    """
    from skyfield.api import wgs84
    from geoworkosint.geo.sun import _sky, _utc
    ts, earth, sun = _sky()
    for lat, lon, when in ((3.139, 101.6869, _t(2026, 6, 1, 4, 0, 0)), (51.5, -0.12, _t(2026, 12, 21, 12, 0, 0)),
                           (-33.9, 151.2, _t(2026, 3, 20, 2, 30, 0))):
        t = _utc(ts, np.array([float(when)]))[0]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            alt, az, _ = (earth + wgs84.latlon(lat, lon)).at(t).observe(sun).apparent().altaz(temperature_C=10.0, pressure_mbar=1010.0)
        a, z = sun_altaz(lat, lon, when)
        assert float(a[0]) == pytest.approx(alt.degrees, abs=0.005)
        assert float(z[0]) == pytest.approx(az.degrees, abs=0.005)


def test_known_solar_geometry():
    """Covers: T-SUN-001"""
    # At the June solstice the noon Sun at the Tropic of Cancer is close to the zenith.
    a, _ = sun_altaz(23.44, 0.0, _t(2026, 6, 21, 12, 0, 0))
    assert float(a[0]) > 89.0
    # At the equinox the Sun rises close to due east and sets close to due west.
    _, z = sun_altaz(0.0, 0.0, _t(2026, 3, 20, 6, 5, 0))
    assert abs(float(z[0]) - 90) < 2
    # Shapes: many places at once.
    a, z = sun_altaz(np.zeros((2, 3)), np.zeros((2, 3)), _t(2026, 3, 20, 12, 0, 0))
    assert a.shape == z.shape == (2, 3)
    with pytest.raises(ValueError):
        sun_altaz(0.0, 0.0, _t(2060, 1, 1, 0, 0, 0))


# --------------------------------------------------------------------------- T-MOD-006: M2
def test_m2_checks_inputs():
    """Covers: T-MOD-006"""
    sc = generate("solar", 2)
    obs = sc.observations
    assert not [i for i in M2.validate_inputs(obs, {}) if i.level == "error"]
    no_time = [o for o in obs if o["kind"] != "event_time"]
    assert "time_missing" in {i.code for i in M2.validate_inputs(no_time, {})}
    unknown = copy.deepcopy(obs)
    unknown[0]["reference_frame"]["time"] = "local_unknown_offset"
    assert "time_offset_unknown" in {i.code for i in M2.validate_inputs(unknown, {})}
    mag = copy.deepcopy(obs)
    mag[1]["reference_frame"]["angle"] = "magnetic_north"
    assert "frame_unsupported" in {i.code for i in M2.validate_inputs(mag, {})}
    only_az = [o for o in obs if o["kind"] != "shadow_length"]
    assert "azimuth_only" in {i.code for i in M2.validate_inputs(only_az, {})}
    week = copy.deepcopy(obs)
    week[0]["uncertainty"] = {"type": "uniform", "half_width": "700000"}
    assert "time_window_long" in {i.code for i in M2.validate_inputs(week, {})}
    with pytest.raises(InputError):
        M2.likelihood(LocalGrid(KL, 1000, 500), no_time, {})


def test_local_time_with_a_known_offset_equals_utc():
    """Covers: T-MOD-006"""
    sc = generate("solar", 3)
    grid = LocalGrid(GeoPoint.from_record(sc.truth["region"]), 50_000.0, 5_000.0)
    utc = M2.likelihood(grid, sc.observations, {}).values
    local = copy.deepcopy(sc.observations)
    local[0]["reference_frame"]["time"] = "local_known_offset"
    local[0]["value"] = {"unix_s": str(float(local[0]["value"]["unix_s"]) + 8 * 3600), "offset_minutes": "480"}
    assert np.allclose(M2.likelihood(grid, local, {}).values, utc)


def test_noise_free_shadows_peak_at_the_truth_and_time_is_recovered():
    """Covers: T-MOD-006"""
    sc = generate("solar", 4, {"azimuth_sigma_deg": "0.005", "ratio_sigma": "0.0001", "time_sigma_s": "0.5"})
    truth = GeoPoint.from_record(sc.truth["unknown"])
    grid = LocalGrid(truth, 20_000.0, 1_000.0)
    v = M2.likelihood(grid, sc.observations, {}).values
    r, c = np.unravel_index(int(np.argmax(v)), v.shape)
    lat, lon = grid.latlon()
    from geoworkosint.geo import inverse
    assert inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m < 1_500
    # chronolocation: at the true place, with a two-hour window, the time is pinned down
    window = copy.deepcopy(sc.observations)
    window[0]["uncertainty"] = {"type": "uniform", "half_width": "3600"}
    prof = M2.time_profile(truth, window, {"time_step_s": "30"})
    best = float(prof["times"][int(np.argmax([float(p) for p in prof["probability"]]))])
    assert prof["compatible"] and abs(best - float(sc.truth["unix_s"])) <= 90


def test_shadows_are_impossible_at_night():
    """Covers: T-MOD-006"""
    sc = generate("solar", 5)
    night = copy.deepcopy(sc.observations)
    night[0]["value"]["unix_s"] = str(float(night[0]["value"]["unix_s"]) + 12 * 3600)
    prof = M2.time_profile(GeoPoint.from_record(sc.truth["unknown"]), night, {})
    assert not prof["compatible"]
    robust = M2.time_profile(GeoPoint.from_record(sc.truth["unknown"]), night, {"outlier_probability": "0.05"})
    assert robust["compatible"]


def test_simulated_observations_are_valid_records():
    """Covers: T-MOD-006"""
    sc = generate("solar", 6, {"objects": 2, "time_half_width_s": "900"})
    assert [o["kind"] for o in sc.observations] == ["event_time", "shadow_azimuth", "shadow_length", "shadow_azimuth", "shadow_length"]
    for n, o in enumerate(sc.observations):
        rec = {"id": f"obs_{n:032x}", "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
               **o, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
        assert errors("observation", rec) == [], o
    assert generate("solar", 6, {"objects": 2}).to_bytes() == generate("solar", 6, {"objects": 2}).to_bytes()


# --------------------------------------------------------------------------- T-CAL-002: calibration
@pytest.mark.parametrize("params,seeds", [({}, 80), ({"time_half_width_s": "1800", "objects": 2}, 40),
                                          ({"outlier_probability": "0.1"}, 40)])
def test_m2_regions_contain_the_truth_at_their_nominal_rate(params, seeds):
    """Covers: T-CAL-002"""
    res = run_generic_calibration("solar", params, range(seeds))
    assert res.outside_grid == 0 and res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())
