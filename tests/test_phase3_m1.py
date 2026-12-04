"""Phase 3: scenario generator and the M1 geometry module (resection and intersection).

Covers: T-SIM-001, T-SIM-002, T-MOD-001, T-MOD-002, T-MOD-003, T-MOD-004
"""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalGrid, angle_difference, inverse, inverse_many
from geoworkosint.modules import MODULES, ConstraintModule, GeometryModule, InputError, LogLikelihoodField
from geoworkosint.schemas import errors
from geoworkosint.sim import credible_mask, fit_scenario, generate, load_scenario, run_calibration, save_scenario
from geoworkosint.sim.calibration import field_summary

M1 = GeometryModule()


def _full_record(draft: dict, n: int) -> dict:
    return {"id": f"obs_{n:032x}", "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "6" * 32,
            "supersedes": None, **draft, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}


def _peak(field: LogLikelihoodField) -> GeoPoint:
    lat, lon = field.grid.latlon()
    r, c = np.unravel_index(int(np.argmax(field.values)), field.values.shape)
    return GeoPoint(float(lat[r, c]), float(lon[r, c]))


# --------------------------------------------------------------------------- T-SIM-001: scenarios
def test_scenarios_are_reproducible_byte_for_byte():
    """Covers: T-SIM-001"""
    a, b = generate("geometry", 7), generate("geometry", 7)
    assert a.to_bytes() == b.to_bytes() and a.scenario_id == b.scenario_id
    assert generate("geometry", 8).scenario_id != a.scenario_id
    assert generate("geometry", 7, {"sigma_deg": "2"}).scenario_id != a.scenario_id
    assert b"." in a.to_bytes() and b"e+" not in a.to_bytes()


def test_scenario_files_round_trip_and_refuse_edits(tmp_path):
    """Covers: T-SIM-001"""
    sc = generate("geometry", 3, {"points": 4})
    path = save_scenario(sc, tmp_path)
    assert path.name == sc.scenario_id + ".json"
    assert save_scenario(sc, tmp_path) == path            # same content: no error, no rewrite
    back = load_scenario(path)
    assert back == sc
    doc = json.loads(path.read_bytes())
    doc["truth"]["unknown"]["lat_deg"] = "3.2"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        load_scenario(path)
    with pytest.raises(FileExistsError):
        save_scenario(sc, tmp_path)


def test_public_view_hides_the_truth():
    """Covers: T-SIM-001"""
    sc = generate("geometry", 1)
    pub = json.dumps(sc.public())
    assert "truth" not in pub and sc.truth["unknown"]["lat_deg"] not in pub
    assert "heading" not in pub


def test_simulated_observations_are_valid_records():
    """Covers: T-SIM-001"""
    for params in ({}, {"frame": "image_axes"}, {"mode": "intersection", "point_sigma_m": "20"}):
        sc = generate("geometry", 11, params)
        for n, draft in enumerate(sc.observations):
            assert errors("observation", _full_record(draft, n)) == []
            assert all(isinstance(v, str) for v in draft["value"].values())


def test_generator_refuses_bad_parameters():
    """Covers: T-SIM-001"""
    for bad in ({"mode": "x"}, {"frame": "image_axes", "mode": "intersection"}, {"points": 1},
                {"min_distance_m": "10", "max_distance_m": "5"}):
        with pytest.raises(ValueError):
            generate("geometry", 1, bad)
    for seed in (-1, 2 ** 53, True, 1.5):
        with pytest.raises(ValueError):
            generate("geometry", seed)
    with pytest.raises(KeyError):
        generate("nonsense", 1)


# --------------------------------------------------------------------------- T-SIM-002: simulate()
def test_noise_free_simulation_reproduces_geodesic_azimuths():
    """Covers: T-SIM-002"""
    sc = generate("geometry", 5, {"sigma_deg": "0.000001"})
    hidden = GeoPoint.from_record(sc.truth["unknown"])
    pts = {p["point_id"]: GeoPoint.from_record(p) for p in sc.truth["points"]}
    for ob in sc.observations:
        if ob["kind"] == "bearing":
            expected = inverse(hidden, pts[ob["value"]["point_id"]]).azimuth1_deg
            assert abs(angle_difference(float(ob["value"]["azimuth_deg"]), expected)) < 1e-4


def test_image_axes_bearings_are_offset_by_the_hidden_heading():
    """Covers: T-SIM-002"""
    sc = generate("geometry", 5, {"sigma_deg": "0.000001", "frame": "image_axes"})
    hidden = GeoPoint.from_record(sc.truth["unknown"])
    heading = float(sc.truth["heading_deg"])
    for ob in sc.observations:
        if ob["kind"] == "bearing":
            p = GeoPoint.from_record(next(q for q in sc.truth["points"] if q["point_id"] == ob["value"]["point_id"]))
            true_az = inverse(hidden, p).azimuth1_deg
            assert abs(angle_difference(float(ob["value"]["azimuth_deg"]) + heading, true_az)) < 1e-4


def test_simulated_gross_errors_occur_at_the_stated_rate():
    """Covers: T-SIM-002"""
    rng = np.random.default_rng(0)
    sc = generate("geometry", 2, {"points": 10})
    big = 0
    for _ in range(100):
        obs = M1.simulate(sc.truth, {"sigma_deg": "0.5", "outlier_probability": "0.2"}, rng)
        hidden = GeoPoint.from_record(sc.truth["unknown"])
        for ob in obs:
            if ob["kind"] == "bearing":
                p = GeoPoint.from_record(next(q for q in sc.truth["points"] if q["point_id"] == ob["value"]["point_id"]))
                if abs(angle_difference(float(ob["value"]["azimuth_deg"]), inverse(hidden, p).azimuth1_deg)) > 5:
                    big += 1
    assert 150 <= big <= 250   # 1,000 bearings, 20 per cent gross errors, a few of which land within 5 degrees


# --------------------------------------------------------------------------- T-MOD-001: input checks
def _codes(obs, params):
    return {i.code for i in M1.validate_inputs(obs, params)}


def test_module_implements_the_contract():
    """Covers: T-MOD-001"""
    assert isinstance(M1, ConstraintModule) and MODULES["M1_geometry"] is GeometryModule
    assert M1.method_card.endswith("m1-geometry.md")


def test_input_errors_are_reported_with_codes():
    """Covers: T-MOD-001"""
    sc = generate("geometry", 4, {"points": 4})
    obs, params = sc.observations, sc.module_params
    assert not [i for i in M1.validate_inputs(obs, params) if i.level == "error"]
    assert "mode_unknown" in _codes(obs, {"mode": "triangulate"})
    assert "outlier_probability_range" in _codes(obs, {**params, "outlier_probability": "1"})
    mag = copy.deepcopy(obs)
    mag[-1]["reference_frame"]["angle"] = "magnetic_north"
    assert "frame_unsupported" in _codes(mag, params)
    mixed = copy.deepcopy(obs)
    mixed[-1]["reference_frame"]["angle"] = "image_axes"
    assert "frames_mixed" in _codes(mixed, params)
    orphan = copy.deepcopy(obs)
    orphan[-1]["value"]["point_id"] = "nowhere"
    assert "point_unknown" in _codes(orphan, params)
    dup = copy.deepcopy(obs) + [copy.deepcopy(obs[0])]
    assert "point_duplicate" in _codes(dup, params)
    wide = copy.deepcopy(obs)
    wide[-1]["uncertainty"] = {"type": "normal", "sigma": "45"}
    assert "sigma_range" in _codes(wide, params)
    qual = copy.deepcopy(obs)
    qual[-1]["uncertainty"] = {"type": "qualitative", "description": "about right"}
    assert "uncertainty_not_numeric" in _codes(qual, params)
    nan = copy.deepcopy(obs)
    nan[-1]["value"]["azimuth_deg"] = "NaN"
    assert "not_a_number" in _codes(nan, params)
    few = [o for o in obs if o["kind"] == "position"] + [o for o in obs if o["kind"] == "bearing"][:1]
    assert "too_few" in _codes(few, params)
    other = copy.deepcopy(obs) + [{"kind": "shadow_length", "value": {"x": "1"}, "units": "metre",
                                   "uncertainty": {"type": "normal", "sigma": "1"},
                                   "reference_frame": {"angle": "not_applicable", "time": "utc", "datum": "WGS84"}}]
    assert "kind_unsupported" in _codes(other, params)
    with pytest.raises(InputError) as exc:
        M1.likelihood(LocalGrid(GeoPoint(3.1, 101.6), 1000, 100), orphan, params)
    assert any(i.code == "point_unknown" for i in exc.value.issues)


def test_warnings_explain_weak_designs():
    """Covers: T-MOD-001"""
    rel = generate("geometry", 4, {"points": 3, "frame": "image_axes"})
    assert "danger_circle" in _codes(rel.observations, rel.module_params)
    assert "relative_needs_resection" in _codes(rel.observations, {"mode": "intersection"})
    sc = generate("geometry", 4, {"points": 5})
    assert "no_outlier_model" in _codes(sc.observations, sc.module_params)
    two = generate("geometry", 4, {"points": 2})
    assert "outliers_unidentifiable" in _codes(two.observations, {"mode": "resection", "outlier_probability": "0.1"})


# --------------------------------------------------------------------------- T-MOD-002: the likelihood
@pytest.mark.parametrize("params", [{}, {"mode": "intersection"}, {"frame": "image_axes"}])
def test_noise_free_likelihood_peaks_at_the_truth(params):
    """Covers: T-MOD-002"""
    sc = generate("geometry", 21, {**params, "sigma_deg": "0.05"})
    hidden = GeoPoint.from_record(sc.truth["unknown"])
    grid = LocalGrid(hidden, 300.0, 5.0)
    f = M1.likelihood(grid, sc.observations, sc.module_params)
    assert inverse(_peak(f), hidden).distance_m <= 10.0


def test_relative_bearings_do_not_depend_on_the_heading():
    """Rotating every image-axes bearing by the same angle changes only the unknown heading."""
    sc = generate("geometry", 9, {"frame": "image_axes", "sigma_deg": "1"})
    rotated = copy.deepcopy(sc.observations)
    for ob in rotated:
        if ob["kind"] == "bearing":
            ob["value"]["azimuth_deg"] = f"{(float(ob['value']['azimuth_deg']) + 123.5) % 360:.6f}"
    grid = LocalGrid(GeoPoint.from_record(sc.truth["unknown"]), 1000.0, 50.0)
    a = M1.likelihood(grid, sc.observations, sc.module_params).values
    b = M1.likelihood(grid, rotated, sc.module_params).values
    assert np.allclose(a, b, atol=1e-6)


def test_outlier_model_resists_a_gross_error():
    """Covers: T-MOD-002"""
    sc = generate("geometry", 31, {"points": 6, "sigma_deg": "0.5"})
    hidden = GeoPoint.from_record(sc.truth["unknown"])
    bad = copy.deepcopy(sc.observations)
    b = next(o for o in bad if o["kind"] == "bearing")
    b["value"]["azimuth_deg"] = f"{(float(b['value']['azimuth_deg']) + 40) % 360:.6f}"
    grid = LocalGrid(hidden, 3000.0, 20.0)
    robust = M1.likelihood(grid, bad, {"mode": "resection", "outlier_probability": "0.05"})
    naive = M1.likelihood(grid, bad, {"mode": "resection", "outlier_probability": "0"})
    assert inverse(_peak(robust), hidden).distance_m < 60
    assert inverse(_peak(naive), hidden).distance_m > inverse(_peak(robust), hidden).distance_m


def test_uncertain_point_positions_widen_the_region():
    """Covers: T-MOD-002"""
    sc = generate("geometry", 12, {"sigma_deg": "0.5"})
    grid = LocalGrid(GeoPoint.from_record(sc.truth["unknown"]), 600.0, 10.0)
    exact = M1.likelihood(grid, sc.observations, sc.module_params)
    loose = copy.deepcopy(sc.observations)
    for ob in loose:
        if ob["kind"] == "position":
            ob["uncertainty"] = {"type": "normal", "sigma": "100"}
    wide = M1.likelihood(grid, loose, sc.module_params)
    area = lambda f: credible_mask(f.posterior(), 0.95).sum()
    assert area(wide) > 1.5 * area(exact)


def test_uniform_bearing_uncertainty_is_supported():
    """Covers: T-MOD-002"""
    sc = generate("geometry", 13, {"sigma_deg": "0.2"})
    obs = copy.deepcopy(sc.observations)
    for ob in obs:
        if ob["kind"] == "bearing":
            ob["uncertainty"] = {"type": "uniform", "half_width": "1"}
    hidden = GeoPoint.from_record(sc.truth["unknown"])
    f = M1.likelihood(LocalGrid(hidden, 500.0, 10.0), obs, {"mode": "resection", "outlier_probability": "0.01"})
    assert np.isfinite(f.values).any() and inverse(_peak(f), hidden).distance_m < 150


# --------------------------------------------------------------------------- T-MOD-003: calibration (exit gate)
@pytest.mark.parametrize("params,seeds", [
    ({}, 150),
    ({"mode": "intersection"}, 100),
    ({"outlier_probability": "0.1"}, 100),
    ({"point_sigma_m": "50"}, 100),
    ({"frame": "image_axes", "sigma_deg": "2"}, 40),
])
def test_credible_regions_contain_the_truth_at_their_nominal_rate(params, seeds):
    """The exit gate of Phase 3: M1 recovers synthetic truth within its stated uncertainty.

    Covers: T-MOD-003
    """
    res = run_calibration(params, range(seeds))
    assert res.outside_grid == 0
    assert res.calibrated(z=3.0), res.summary()
    # The credible level at which the truth enters the region should be spread evenly over (0, 1):
    # Kolmogorov-Smirnov distance to the uniform distribution, against its 1 per cent critical value.
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())


def test_credible_mask_picks_the_smallest_region():
    """Covers: T-MOD-003"""
    post = np.array([[0.1, 0.4], [0.3, 0.2]])
    assert credible_mask(post, 0.5).tolist() == [[False, True], [True, False]]
    assert credible_mask(post, 0.4).sum() == 1
    assert credible_mask(post, 1.0).all()


# --------------------------------------------------------------------------- T-MOD-004: reproducibility
def test_likelihood_digest_is_deterministic_and_sensitive():
    """Covers: T-MOD-004"""
    sc = generate("geometry", 17)
    grid = LocalGrid(GeoPoint.from_record(sc.truth["unknown"]), 1000.0, 50.0)
    a = M1.likelihood(grid, sc.observations, sc.module_params)
    b = M1.likelihood(grid, sc.observations, sc.module_params)
    assert a.digest() == b.digest()
    c = M1.likelihood(grid, sc.observations, {**sc.module_params, "outlier_probability": "0.01"})
    assert c.digest() != a.digest()
    d = M1.likelihood(LocalGrid(grid.centre, 1000.0, 40.0), sc.observations, sc.module_params)
    assert d.digest() != a.digest()
    assert a.params == {"mode": "resection", "outlier_probability": "0"}


def test_fields_refuse_invalid_values():
    """Covers: T-MOD-004"""
    grid = LocalGrid(GeoPoint(0, 0), 100.0, 50.0)
    with pytest.raises(ValueError):
        LogLikelihoodField(grid, np.full(grid.shape, np.nan), "m", "1")
    with pytest.raises(ValueError):
        LogLikelihoodField(grid, np.zeros((2, 2)), "m", "1")
    with pytest.raises(ValueError):
        LogLikelihoodField(grid, np.full(grid.shape, -np.inf), "m", "1").posterior()


def test_fit_summary_uses_decimal_strings():
    """Covers: T-MOD-004"""
    fit = fit_scenario(generate("geometry", 19))
    s = field_summary(fit["field"])
    assert all(isinstance(v, str) for v in s["map_cell"].values())
    assert int(s["region_area_m2"]["0.5"]) < int(s["region_area_m2"]["0.95"])
    az, _ = inverse_many(0, 0, 0, 1)
    assert float(az) == pytest.approx(90.0)
