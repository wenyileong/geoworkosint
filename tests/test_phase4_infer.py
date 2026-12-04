"""Phase 4: adaptive grid, fusion, credible regions, diagnostics, M0 and combined calibration.

Covers: T-INFER-001, T-INFER-002, T-INFER-003, T-INFER-004, T-INFER-005, T-MOD-005, T-CAL-001
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from geoworkosint.geo import GeoPoint, LocalGrid, direct, inverse
from geoworkosint.infer import CellSet, Constraint, UniformPrior, fuse, infer, refine, summarise
from geoworkosint.infer.diagnostics import run_all
from geoworkosint.infer.regions import credible_region, map_point, truth_level
from geoworkosint.modules import GeometryModule, InputError, MetadataModule
from geoworkosint.schemas import errors
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_scenario, run_combined_calibration

C = GeoPoint(3.139, 101.6869)
M0 = MetadataModule()


def _meta(lat, lon, sigma="30", tau="0.1"):
    return {"kind": "promoted_metadata", "value": {"lat_deg": str(lat), "lon_deg": str(lon)}, "units": "metre",
            "uncertainty": {"type": "normal", "sigma": sigma},
            "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"},
            "tamper_probability": tau}


# --------------------------------------------------------------------------- T-INFER-001: the adaptive grid
def test_regular_cells_tile_the_region():
    """Covers: T-INFER-001"""
    cs = CellSet.regular(C, 1000.0, 8)
    assert cs.shape == (64,) and cs.area_m2.sum() == pytest.approx(cs.total_area_m2)
    e, n = cs.enu()
    assert e.min() == pytest.approx(-875) and n.max() == pytest.approx(875)
    assert cs.locate_point(C) >= 0 and cs.locate([5000.0], [0.0])[0] == -1
    for bad in ((0, 8), (200_001, 8), (1000, 2)):
        with pytest.raises(ValueError):
            CellSet.regular(C, *bad)


def test_split_keeps_area_and_locates_children():
    """Covers: T-INFER-001"""
    cs = CellSet.regular(C, 1000.0, 8)
    k = cs.locate([10.0], [10.0])[0]
    fine = cs.split(np.array([k])).split(np.array([0]))
    assert fine.shape == (64 - 1 + 4 - 1 + 4,)
    assert fine.area_m2.sum() == pytest.approx(cs.total_area_m2)
    j = fine.locate([10.0], [10.0])[0]
    assert fine.level[j] == 1 and fine.size_m[j] == pytest.approx(125.0)
    e, n = fine.enu()
    assert abs(e[j] - 10) <= 62.5 and abs(n[j] - 10) <= 62.5
    assert set(fine.neighbours(np.array([j]))) and j not in set(fine.neighbours(np.array([j])))


def test_refinement_concentrates_cells_where_the_probability_is():
    """Covers: T-INFER-001"""
    target, _ = direct(C, 60.0, 3000.0)

    def logd(cells):
        lat, lon = cells.latlon()
        from geoworkosint.geo import inverse_many
        _, d = inverse_many(target.lat_deg, target.lon_deg, lat, lon)
        return -0.5 * (d / 40.0) ** 2

    cells, _ = refine(CellSet.regular(C, 10_000.0, 32), logd, levels=8, min_cells=300)
    k = cells.locate_point(target)
    assert cells.size_m[k] <= 40.0          # fine where the mass is
    assert cells.size_m.max() == pytest.approx(625.0)   # coarse elsewhere
    assert cells.shape[0] < 20_000


# --------------------------------------------------------------------------- T-INFER-002: fusion and priors
def test_fusion_is_the_sum_of_logs_with_a_named_prior():
    """Covers: T-INFER-002"""
    sc = generate("combined", 2)
    post = infer_scenario(sc)
    assert post.prior_record() == {"name": "uniform_region", "params": {}}
    total = post.log_prior + post.log_likelihoods[0] + post.log_likelihoods[1]
    assert np.allclose(post.log_density, total)
    assert post.probabilities.sum() == pytest.approx(1.0)
    d = post.describe()
    assert [c["module"] for c in d["constraints"]] == ["M1_geometry", "M0_metadata"] and d["grid"]["kind"] == "adaptive_local_enu"


def test_a_prior_changes_the_posterior_and_is_recorded():
    """Covers: T-INFER-002"""
    class HalfPlane:
        name = "test_half_plane"

        def describe(self):
            return {"name": self.name, "params": {"leak": "0.01"}}

        def log_density(self, cells):
            e, _ = cells.enu()
            return np.where(e > 0, 0.0, np.log(0.01))

    sc = generate("combined", 3)
    base = infer_scenario(sc)
    tilted = fuse(base.cells, base.constraints, [UniformPrior(), HalfPlane()])
    assert tilted.prior_record()["name"] == "product"
    assert [p["name"] for p in tilted.prior_record()["params"]["components"]] == ["uniform_region", "test_half_plane"]
    assert tilted.digest() != base.digest()


# --------------------------------------------------------------------------- T-INFER-003: regions
def test_regions_rank_by_density_on_unequal_cells():
    """Covers: T-INFER-003"""
    sc = generate("combined", 5)
    post = infer_scenario(sc)
    m50, m95 = credible_region(post, 0.5), credible_region(post, 0.95)
    assert m50.sum() <= m95.sum() and not (m50 & ~m95).any()
    assert post.probabilities[m95].sum() >= 0.95
    dens = post.probabilities / post.cells.area_m2
    assert dens[m95].min() >= dens[~m95].max()
    s = summarise(post)
    assert int(s["regions"][0]["area_m2"]) < int(s["regions"][1]["area_m2"]) and len(s["posterior_sha256"]) == 64


def test_regions_choose_dense_small_cells_before_larger_probable_ones():
    """Covers: T-INFER-003"""
    from geoworkosint.infer.fusion import Posterior
    cs = CellSet.regular(C, 1000.0, 4).split(np.array([0]))        # 15 cells of side 500 m and 4 of 250 m
    small = cs.level == 1
    logd = np.where(small, np.log(3.0), 0.0)                        # small cells: 3 times the density
    post = Posterior(cs, np.zeros(cs.shape), [logd], [], [UniformPrior()])
    p = post.probabilities
    assert p[small].max() < p[~small].max()                         # yet each holds less probability
    m = credible_region(post, p[small].sum() * 0.99)
    assert m[small].all() and not m[~small].any()


# --------------------------------------------------------------------------- T-INFER-004: diagnostics
@pytest.mark.parametrize("tau", ["0.05", "0.3"])
def test_forged_metadata_is_flagged_and_genuine_is_not(tau):
    """The exit gate: a deliberate forgery is flagged by the diagnostics.

    Covers: T-INFER-004
    """
    for seed in range(5):
        forged = run_all(infer_scenario(generate("combined", seed, {"force_tamper": "tampered", "tamper_probability": tau})))
        genuine = run_all(infer_scenario(generate("combined", seed, {"force_tamper": "genuine", "tamper_probability": tau})))
        assert "suspected_forgery" in forged["flags"]
        assert "suspected_forgery" not in genuine["flags"] and "conflict" not in genuine["flags"]


def test_a_deliberate_gross_bearing_is_flagged():
    """Covers: T-INFER-004"""
    sc = generate("combined", 6, {"points": 6, "sigma_deg": "0.5", "outlier_probability": "0.05", "force_tamper": "genuine"})
    obs = copy.deepcopy(sc.observations)
    bad = [o for o in obs if o["kind"] == "bearing"][2]
    bad["value"]["azimuth_deg"] = f"{(float(bad['value']['azimuth_deg']) + 25) % 360:.6f}"
    from geoworkosint.sim.scenario import Scenario
    report = run_all(infer_scenario(Scenario(**{**sc.__dict__, "observations": obs})))
    flagged = [g for g in report["gross_bearings"] if g["suspected_gross_error"]]
    assert [g["point_id"] for g in flagged] == [bad["value"]["point_id"]]
    clean = run_all(infer_scenario(sc))
    assert not [g for g in clean["gross_bearings"] if g["suspected_gross_error"]]


def test_leave_one_out_and_sensitivity_are_reported():
    """Covers: T-INFER-004"""
    report = run_all(infer_scenario(generate("combined", 7, {"force_tamper": "genuine"})))
    assert {r["constraint"] for r in report["leave_one_out"]} == {"M1_geometry", "M0_metadata"}
    halved, doubled = report["sensitivity"]
    assert float(halved["area95_ratio"]) < 1 < float(doubled["area95_ratio"])
    assert [r["tamper_probability"] for r in report["tamper_robustness"]] == ["0.01", "0.1", "0.5"]


# --------------------------------------------------------------------------- T-INFER-005: determinism
def test_runs_are_deterministic_and_digests_sensitive():
    """Covers: T-INFER-005"""
    sc = generate("combined", 8)
    a, b = infer_scenario(sc), infer_scenario(sc)
    assert a.digest() == b.digest() and a.cells.layout_digest() == b.cells.layout_digest()
    c = infer_scenario(sc, min_cells=200)
    assert c.digest() != a.digest()
    assert summarise(a)["regions"][1]["region_sha256"] == summarise(b)["regions"][1]["region_sha256"]


def test_numpy_scalars_do_not_break_local_frames():
    """A regression: numpy 2 prints float64 as 'np.float64(..)', which broke the PROJ pipeline string."""
    p = GeoPoint(np.float64(3.1), np.float64(101.2))
    assert type(p.lat_deg) is float
    cs = CellSet.regular(p, 1000.0, 8)
    lat, _ = cs.latlon()
    assert abs(float(lat.mean()) - 3.1) < 1e-3


# --------------------------------------------------------------------------- T-MOD-005: M0
def test_m0_checks_inputs():
    """Covers: T-MOD-005"""
    good = _meta(3.14, 101.69)
    assert not [i for i in M0.validate_inputs([good], {}) if i.level == "error"]
    cases = [(dict(good, tamper_probability=None), "tamper_missing"), (dict(good, tamper_probability="0"), "tamper_range"),
             (dict(good, tamper_probability="1"), "tamper_range"), (dict(good, units="degree"), "units_unexpected"),
             (dict(good, uncertainty={"type": "uniform", "half_width": "5"}), "sigma_range_m"),
             (dict(good, kind="bearing"), "kind_unsupported"), (dict(good, value={"lat_deg": "95", "lon_deg": "0"}), "position_invalid")]
    for ob, code in cases:
        assert code in {i.code for i in M0.validate_inputs([ob], {})}, code
    assert "tamper_low" in {i.code for i in M0.validate_inputs([dict(good, tamper_probability="0.001")], {})}
    with pytest.raises(InputError):
        M0.likelihood(LocalGrid(C, 1000, 100), [dict(good, tamper_probability=None)], {})


def test_m0_likelihood_is_a_bounded_mixture():
    """Covers: T-MOD-005"""
    grid = LocalGrid(C, 2000.0, 20.0)
    f = M0.likelihood(grid, [_meta(C.lat_deg, C.lon_deg, sigma="50", tau="0.2")], {})
    v = f.values
    assert grid.nearest_cell(C) == np.unravel_index(int(np.argmax(v)), v.shape)
    far = v.min()
    assert far == pytest.approx(np.log(0.2 / grid_area(grid)), rel=1e-6)   # the forgery floor
    assert f.params["tamper_region_area_m2"] == str(int(grid_area(grid)))


def grid_area(grid):
    return grid.shape[0] * grid.shape[1] * grid.cell_area_m2


def test_m0_simulation_forges_at_the_stated_rate():
    """Covers: T-MOD-005"""
    sc = generate("combined", 1)
    rng = np.random.default_rng(3)
    truth = GeoPoint.from_record(sc.truth["unknown"])
    far = 0
    for _ in range(400):
        ob = M0.simulate(sc.truth, {"sigma_m": "20", "tamper_probability": "0.25"}, rng)[0]
        if inverse(GeoPoint.from_record(ob["value"]), truth).distance_m > 200:
            far += 1
    assert 70 <= far <= 130
    full = {"id": "obs_" + "a" * 32, "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
            **ob, "derived_from": ["8" * 64], "operator": "u_test"}
    assert errors("observation", full) == []


# --------------------------------------------------------------------------- T-CAL-001: the exit gate
@pytest.mark.parametrize("params,seeds", [
    ({}, 120),
    ({"tamper_probability": "0.5"}, 80),
    ({"outlier_probability": "0.1", "tamper_probability": "0.1"}, 80),
    ({"points": 2, "tamper_probability": "0.3"}, 80),
    ({"frame": "image_axes", "sigma_deg": "2", "points": 4}, 30),
])
def test_combined_regions_contain_the_truth_at_their_nominal_rate(params, seeds):
    """Calibration of M0 and M1 together on the adaptive grid.

    Covers: T-CAL-001
    """
    res = run_combined_calibration(params, range(seeds))
    assert res.outside_grid == 0
    assert res.calibrated(z=3.0), res.summary()
    lv = np.sort(np.asarray(res.truth_levels))
    n = len(lv)
    d = max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n))
    assert d <= 1.63 / np.sqrt(n), (d, res.summary())
