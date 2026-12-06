"""Calibration: do a module's credible regions contain the hidden truth as often as they claim?

For each scenario the module's likelihood is evaluated with a uniform prior on a coarse grid around the
known points, then on a fine grid around the coarse posterior; the highest-posterior-density region at
each level is the smallest set of cells holding that much probability. The truth's cell is inside or not.
Over many seeds, a calibrated module contains the truth in about the nominal share of scenarios; the
test accepts the share if it lies within a binomial interval around the nominal level.

This is validation tooling for Phase 3, not the inference engine (Phase 4).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..geo import GeoPoint, LocalGrid
from ..modules.base import LogLikelihoodField
from ..modules.m1_geometry import GeometryModule
from .scenario import Scenario, generate

LEVELS = (0.5, 0.95)


def credible_mask(posterior: np.ndarray, level: float) -> np.ndarray:
    """Cells of the smallest set holding at least ``level`` of the probability (ties broken by order)."""
    flat = posterior.ravel()
    order = np.argsort(flat, kind="stable")[::-1]
    cum = np.cumsum(flat[order])
    k = int(np.searchsorted(cum, level, side="left")) + 1
    mask = np.zeros(flat.size, dtype=bool)
    mask[order[:min(k, flat.size)]] = True
    return mask.reshape(posterior.shape)


def _span(points: list[GeoPoint], centre: GeoPoint) -> float:
    from ..geo import inverse
    return max(inverse(centre, p).distance_m for p in points)


def fit_scenario(scenario: Scenario, *, coarse_cells: int = 81, fine_cells: int = 121) -> dict:
    """Coarse-then-fine evaluation of M1 on one scenario. Returns the fine field and its posterior."""
    module = GeometryModule()
    obs = scenario.observations
    pts = [GeoPoint.from_record(o["value"]) for o in obs if o["kind"] == "position"]
    centre = GeoPoint(float(np.mean([p.lat_deg for p in pts])), float(np.mean([p.lon_deg for p in pts])))
    half = 1.5 * _span(pts, centre)
    step = 2 * half / (coarse_cells - 1)
    coarse = LocalGrid(centre, half, step)
    post = module.likelihood(coarse, obs, scenario.module_params).posterior()
    lat, lon = coarse.latlon()
    e, n = coarse.enu()
    me, mn = float((post * e).sum()), float((post * n).sum())
    sd = math.sqrt(float((post * ((e - me) ** 2 + (n - mn) ** 2)).sum()) / 2)
    fine_half = max(6 * sd, 3 * step)
    mlat, mlon, _ = coarse.frame.to_geodetic(me, mn, 0.0)
    fine = LocalGrid(GeoPoint(float(mlat), float(mlon)), fine_half, 2 * fine_half / (fine_cells - 1))
    field_ = module.likelihood(fine, obs, scenario.module_params)
    return {"coarse": coarse, "fine": fine, "field": field_, "posterior": field_.posterior()}


@dataclass
class CalibrationResult:
    runs: int
    contained: dict[float, int] = field(default_factory=dict)
    outside_grid: int = 0
    digests: list[str] = field(default_factory=list)
    #: per run, the smallest credible level whose region contains the truth (1.0 if outside the grid);
    #: for a calibrated module these are spread evenly between 0 and 1
    truth_levels: list[float] = field(default_factory=list)
    #: per run, the distance in metres from the maximum-likelihood cell to the truth
    errors_m: list[float] = field(default_factory=list)

    def share(self, level: float) -> float:
        return self.contained[level] / self.runs

    def interval(self, level: float, z: float = 3.0) -> tuple[float, float]:
        """Acceptance band: the nominal level plus or minus ``z`` binomial standard errors."""
        se = math.sqrt(level * (1 - level) / self.runs)
        return max(0.0, level - z * se), min(1.0, level + z * se)

    def calibrated(self, z: float = 3.0) -> bool:
        return all(self.interval(lv, z)[0] <= self.share(lv) <= self.interval(lv, z)[1] for lv in self.contained)

    def summary(self) -> dict:
        return {"runs": self.runs, "outside_grid": self.outside_grid,
                "levels": {f"{lv:g}": {"contained": self.contained[lv], "share": round(self.share(lv), 4),
                                        "band": [round(x, 4) for x in self.interval(lv)]} for lv in self.contained}}


def truth_level(posterior: np.ndarray, cell: tuple[int, int]) -> float:
    """Probability held by the cells at least as dense as the truth's cell: the smallest credible level
    whose highest-density region contains the truth."""
    return float(min(1.0, posterior[posterior >= posterior[cell]].sum()))


def run_calibration(params: dict, seeds, levels=LEVELS, progress=None, cancelled=None, **fit_kw) -> CalibrationResult:
    """Fit ``seeds`` scenarios. ``progress(done, total)`` is called after each; ``cancelled()`` stops early."""
    from ..geo import inverse
    seeds = list(seeds)
    res = CalibrationResult(len(seeds), {lv: 0 for lv in levels})
    for k, seed in enumerate(seeds):
        if cancelled is not None and cancelled():
            raise InterruptedError("calibration cancelled")
        sc = generate("geometry", seed, params)
        fit = fit_scenario(sc, **fit_kw)
        truth = GeoPoint.from_record(sc.truth["unknown"])
        cell = fit["fine"].nearest_cell(truth)
        res.digests.append(fit["field"].digest())
        post = fit["posterior"]
        lat, lon = fit["fine"].latlon()
        r, c = np.unravel_index(int(np.argmax(post)), post.shape)
        res.errors_m.append(inverse(GeoPoint(float(lat[r, c]), float(lon[r, c])), truth).distance_m)
        if cell is None:
            res.outside_grid += 1
            res.truth_levels.append(1.0)
        else:
            res.truth_levels.append(truth_level(post, cell))
            for lv in levels:
                if credible_mask(post, lv)[cell]:
                    res.contained[lv] += 1
        if progress is not None:
            progress(k + 1, len(seeds))
    return res


def field_summary(field_: LogLikelihoodField) -> dict:
    """The maximum-likelihood cell (a summary only) and the areas of the credible regions."""
    post = field_.posterior()
    row, col = np.unravel_index(int(np.argmax(post)), post.shape)
    lat, lon = field_.grid.latlon()
    from ..geo import decimal_str
    return {"map_cell": {"lat_deg": decimal_str(float(lat[row, col]), 7), "lon_deg": decimal_str(float(lon[row, col]), 7)},
            "region_area_m2": {f"{lv:g}": decimal_str(float(credible_mask(post, lv).sum()) * field_.grid.cell_area_m2, 0)
                               for lv in LEVELS}}


# --------------------------------------------------------------------------- combined (Phase 4)
def combined_constraints(sc: Scenario):
    """The constraints of a combined scenario: M1 on the bearings and positions, M0 on the metadata."""
    from ..infer import Constraint
    from ..modules import MetadataModule
    geo_obs = [o for o in sc.observations if o["kind"] in ("position", "bearing")]
    meta_obs = [o for o in sc.observations if o["kind"] == "promoted_metadata"]
    out = [Constraint(GeometryModule(), geo_obs, sc.module_params["M1_geometry"], "M1_geometry")]
    if meta_obs:
        out.append(Constraint(MetadataModule(), meta_obs, sc.module_params["M0_metadata"], "M0_metadata"))
    return out


def infer_scenario(sc: Scenario, priors=None, **kw):
    from ..infer import infer
    reg = sc.truth["region"]
    centre = GeoPoint(float(reg["lat_deg"]), float(reg["lon_deg"]))
    return infer(centre, float(reg["half_width_m"]), combined_constraints(sc), priors, **kw)


def run_combined_calibration(params: dict, seeds, levels=LEVELS, progress=None, cancelled=None) -> CalibrationResult:
    """Calibration of M0 and M1 together on the adaptive grid (the Phase 4 exit gate)."""
    from ..geo import inverse
    from ..infer.regions import credible_region, map_point, truth_level as tl
    seeds = list(seeds)
    res = CalibrationResult(len(seeds), {lv: 0 for lv in levels})
    for k, seed in enumerate(seeds):
        if cancelled is not None and cancelled():
            raise InterruptedError("calibration cancelled")
        sc = generate("combined", seed, params)
        post = infer_scenario(sc)
        truth = GeoPoint.from_record(sc.truth["unknown"])
        cell = post.cells.locate_point(truth)
        res.digests.append(post.digest())
        res.errors_m.append(inverse(map_point(post), truth).distance_m)
        if cell < 0:
            res.outside_grid += 1
            res.truth_levels.append(1.0)
        else:
            res.truth_levels.append(tl(post, cell))
            for lv in levels:
                if credible_region(post, lv)[cell]:
                    res.contained[lv] += 1
        if progress is not None:
            progress(k + 1, len(seeds))
    return res


# --------------------------------------------------------------------------- any generator (Phase 5)
def scenario_constraints(sc: Scenario):
    """Constraints for any generated scenario, by observation kind."""
    from ..infer import Constraint
    from ..modules import SolarModule
    if sc.generator in ("combined", "geometry") and "M1_geometry" in sc.module_params:
        out = combined_constraints(sc)
    else:
        out = []
    solar_obs = [o for o in sc.observations if o["kind"] in ("event_time", "shadow_azimuth", "shadow_length")]
    if solar_obs:
        out.append(Constraint(SolarModule(), solar_obs, sc.module_params.get("M2_solar", {}), "M2_solar"))
    acoustic_kinds = ("acoustic_onset", "clock_offset", "air_temperature", "flash_to_bang")
    if any(o["kind"] in acoustic_kinds for o in sc.observations):
        from ..modules.m4_acoustic import AcousticModule
        out.append(Constraint(AcousticModule(), [o for o in sc.observations if o["kind"] in acoustic_kinds + ("position",)],
                              sc.module_params.get("M4_acoustic", {}), "M4_acoustic"))
    doppler_kinds = ("orbital_elements", "frequency", "frequency_difference")
    if any(o["kind"] in doppler_kinds for o in sc.observations):
        from ..modules.m5_doppler import DopplerModule
        out.append(Constraint(DopplerModule(), [o for o in sc.observations if o["kind"] in doppler_kinds],
                              sc.module_params.get("M5_doppler", {}), "M5_doppler"))
    track_kinds = ("track_point", "platform_sighting")
    if any(o["kind"] in track_kinds for o in sc.observations):
        from ..modules.m6_tracks import TracksModule
        out.append(Constraint(TracksModule(), [o for o in sc.observations if o["kind"] in track_kinds],
                              sc.module_params.get("M6_tracks", {}), "M6_tracks"))
    terrain_obs = [o for o in sc.observations if o["kind"] == "elevation_angle"]
    if terrain_obs:
        from ..modules.m3_terrain import TerrainModule
        from .scenario import terrain_dem
        dem = terrain_dem(sc.params)
        out.append(Constraint(TerrainModule(dem), terrain_obs, {**sc.module_params["M3_terrain"], **TerrainModule.dem_params(dem)}, "M3_terrain"))
    return out


def infer_any(sc: Scenario, priors=None, **kw):
    from ..infer import infer
    if "region" not in sc.truth:
        raise ValueError(f"'{sc.generator}' scenarios predate the inference engine and are fitted with fit_scenario; "
                         "use the 'combined' generator for geometry with the engine")
    reg = sc.truth["region"]
    centre = GeoPoint(float(reg["lat_deg"]), float(reg["lon_deg"]))
    return infer(centre, float(reg["half_width_m"]), scenario_constraints(sc), priors, **kw)


def run_generic_calibration(generator: str, params: dict, seeds, levels=LEVELS, progress=None, cancelled=None, **kw) -> CalibrationResult:
    from ..geo import inverse
    from ..infer.regions import credible_region, map_point, truth_level as tl
    seeds = list(seeds)
    res = CalibrationResult(len(seeds), {lv: 0 for lv in levels})
    for k, seed in enumerate(seeds):
        if cancelled is not None and cancelled():
            raise InterruptedError("calibration cancelled")
        sc = generate(generator, seed, params)
        post = infer_any(sc, **kw)
        truth = GeoPoint.from_record(sc.truth["unknown"])
        cell = post.cells.locate_point(truth)
        res.digests.append(post.digest())
        res.errors_m.append(inverse(map_point(post), truth).distance_m)
        if cell < 0:
            res.outside_grid += 1
            res.truth_levels.append(1.0)
        else:
            res.truth_levels.append(tl(post, cell))
            for lv in levels:
                if credible_region(post, lv)[cell]:
                    res.contained[lv] += 1
        if progress is not None:
            progress(k + 1, len(seeds))
    return res
