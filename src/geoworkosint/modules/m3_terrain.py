"""M3 Terrain: where the skyline in an image matches the skyline of an elevation model.

Frames: positions WGS84 degrees; the elevation model is resampled onto a local grid (``geodata.terrain``);
azimuths are degrees clockwise from true north, or from the camera's optical axis (``image_axes``, heading
integrated out under a uniform prior, as in M1); elevation angles are degrees above the horizontal.

Observations (record parts): ``elevation_angle`` with ``value`` {``profile_id``, ``azimuth_deg``,
``elevation_deg``} (optionally ``azimuth_sigma_deg``, recorded but not modelled: skyline points should be
picked where the skyline is not steep), ``units`` ``degree`` and a normal uncertainty on the elevation.

The module is constructed with the prepared elevation grid; its parameters, which go into records, name the
grid by digest: ``dem_sha256`` (``DemGrid.digest()``), ``eye_height_m`` (default 1.6), ``max_range_m``
(default 15000), ``refraction`` (default 0.13), ``outlier_probability`` (default 0; each point is mixed with
a uniform density over -10 to 60 degrees), ``common_offset_sigma_deg`` (default 0.1), and for image-axes
points ``heading_step_deg`` (default 1) and ``ring_step_deg`` (the azimuth spacing at which horizons are
computed before interpolation, default 2).

Errors shared by every point of a skyline (the camera's pitch, the observer's eye height, the model's
height at the observer) shift all elevations together. They are modelled as one common offset with
standard deviation the larger of ``common_offset_sigma_deg`` and any ``pitch_sigma_deg`` the measurements
record, integrated out exactly for a normal offset by 9-point Gauss-Hermite quadrature. Treating such an
error as independent between points would make the result falsely confident.

Horizons are cached per cell position, so refinement computes them only for new cells.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import decimal_str, normalise_azimuth
from ..geodata.terrain import DemGrid, horizon
from .base import InputError, Issue, LogLikelihoodField

LOG_2PI = float(np.log(2 * np.pi))
UNIFORM_SPAN_DEG = 70.0


def _dec(v):
    try:
        d = Decimal(str(v))
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


class TerrainModule:
    name = "M3_terrain"
    version = "1.0.0"
    method_card = "compliance/method_cards/m3-terrain.md"

    def __init__(self, dem: DemGrid | None = None):
        self.dem = dem

    def settings(self, params: dict, issues: list[Issue]) -> dict:
        out = {}
        for key, default, lo, hi in (("eye_height_m", 1.6, 0, 500), ("max_range_m", 15000.0, 500, 100000),
                                     ("refraction", 0.13, -1, 1), ("outlier_probability", 0.0, 0, 0.999),
                                     ("heading_step_deg", 1.0, 0.05, 10), ("ring_step_deg", 2.0, 0.1, 10),
                                     ("common_offset_sigma_deg", 0.1, 0, 5)):
            v = _dec(params.get(key, default))
            if v is None or not lo <= v <= hi:
                issues.append(Issue("error", "param_range", f"{key} must be between {lo} and {hi}"))
                v = default
            out[key] = v
        return out

    @staticmethod
    def dem_params(dem) -> dict:
        """Parameters naming an elevation grid fully: its digest, the object it was resampled from and the
        grid itself. With these in a constraint, a model run can be reproduced from the case alone."""
        d = dem.describe()
        return {"dem_sha256": dem.digest(), "dem_source_sha256": d["source_sha256"], "dem_centre_lat_deg": d["centre"]["lat_deg"],
                "dem_centre_lon_deg": d["centre"]["lon_deg"], "dem_half_width_m": d["half_width_m"], "dem_step_m": d["step_m"]}

    @classmethod
    def from_case(cls, case, params: dict) -> "TerrainModule":
        """Rebuild the module for a recorded constraint: resample the named source object of ``case`` again."""
        from ..geo import GeoPoint
        from ..geodata.terrain import prepare_dem
        need = ("dem_source_sha256", "dem_centre_lat_deg", "dem_centre_lon_deg", "dem_half_width_m", "dem_step_m")
        if any(k not in params for k in need):
            raise InputError([Issue("error", "dem_missing", "the constraint does not name its elevation model's source and grid")])
        src = params["dem_source_sha256"]
        dem = prepare_dem(case.read_for_analysis(src, "reproducing a model run"), "dem.tif", src,
                          GeoPoint(float(params["dem_centre_lat_deg"]), float(params["dem_centre_lon_deg"])),
                          float(params["dem_half_width_m"]), float(params["dem_step_m"]))
        if dem.digest() != params.get("dem_sha256"):
            raise InputError([Issue("error", "dem_mismatch", "the elevation model resampled again differs from the one recorded")])
        return cls(dem)

    def parse(self, observations: list[dict], params: dict):
        issues: list[Issue] = []
        if self.dem is None:
            issues.append(Issue("error", "dem_missing", "M3 needs an elevation model"))
        elif params.get("dem_sha256") != self.dem.digest():
            issues.append(Issue("error", "dem_mismatch", "dem_sha256 does not name the elevation model given to the module"))
        elif "dem_source_sha256" in params and any(str(params.get(k)) != str(v) for k, v in self.dem_params(self.dem).items()):
            issues.append(Issue("error", "dem_mismatch", "the elevation model's source or grid differs from the parameters"))
        settings = self.settings(params, issues)
        pts, frames = [], set()
        for i, ob in enumerate(observations):
            v, unc, frame = ob.get("value") or {}, ob.get("uncertainty") or {}, (ob.get("reference_frame") or {}).get("angle")
            if ob.get("kind") != "elevation_angle":
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M3 reads elevation angles only", i))
                continue
            if frame not in ("true_north", "image_axes"):
                issues.append(Issue("error", "frame_unsupported", f"observation {i}: azimuths must be from true north or the camera axis", i))
                continue
            a, e, s = _dec(v.get("azimuth_deg")), _dec(v.get("elevation_deg")), _dec(unc.get("sigma")) if unc.get("type") == "normal" else None
            if a is None or e is None or not -10 <= e <= 60:
                issues.append(Issue("error", "not_a_number", f"observation {i}: azimuth or elevation invalid", i))
                continue
            if s is None or not 0 < s <= 10:
                issues.append(Issue("error", "sigma_range", f"observation {i}: elevation uncertainty must be above 0 and at most 10 degrees", i))
                continue
            frames.add(frame)
            ps = _dec(v.get("pitch_sigma_deg", "0")) or 0.0
            settings["common_offset_sigma_deg"] = max(settings["common_offset_sigma_deg"], ps)
            pts.append((i, float(normalise_azimuth(a)), e, s))
        if len(frames) > 1:
            issues.append(Issue("error", "frames_mixed", "skyline points mix true north and the camera axis"))
        if len(pts) < 3:
            issues.append(Issue("error", "too_few", "at least three skyline points are needed"))
        elif frames == {"image_axes"}:
            span = np.ptp([p[1] if p[1] <= 180 else p[1] - 360 for p in pts])
            if span < 10:
                issues.append(Issue("warning", "narrow_skyline", "the skyline points span under 10 degrees: many places will fit"))
        return {"points": pts, "relative": frames == {"image_axes"}, **settings}, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    def _logpdf(self, r, s, eps):
        logf = -0.5 * (r / s) ** 2 - np.log(s) - 0.5 * LOG_2PI
        logf = np.where(np.isnan(r), -np.inf, logf)
        return np.logaddexp(np.log1p(-eps) + logf, np.log(eps / UNIFORM_SPAN_DEG)) if eps > 0 else logf

    def _horizons(self, e, n, az, kw) -> np.ndarray:
        """Horizons for cells at (e, n), reusing those already computed for the same cells and settings."""
        key = (tuple(np.round(az, 6)), tuple(sorted(kw.items())))
        cache = self.__dict__.setdefault("_cache", {}).setdefault(key, {})
        keys = list(zip(np.round(e, 3).tolist(), np.round(n, 3).tolist()))
        missing = [i for i, k in enumerate(keys) if k not in cache]
        if missing:
            idx = np.array(missing)
            rows = horizon(self.dem, e[idx], n[idx], az, **kw)
            for i, row in zip(missing, rows):
                cache[keys[i]] = row
        return np.array([cache[k] for k in keys]).reshape(e.size, len(az))

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        parsed, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        e, n, _ = self.dem_frame().to_enu(np.ravel(lat), np.ravel(lon))
        e, n = np.asarray(e, dtype=float), np.asarray(n, dtype=float)
        pts, eps = parsed["points"], parsed["outlier_probability"]
        kw = {"eye_height_m": parsed["eye_height_m"], "max_range_m": parsed["max_range_m"], "refraction": parsed["refraction"]}
        nodes, weights = np.polynomial.hermite.hermgauss(9)
        offsets = np.sqrt(2.0) * parsed["common_offset_sigma_deg"] * nodes
        logw = np.log(weights / np.sqrt(np.pi))
        if parsed["common_offset_sigma_deg"] == 0:
            offsets, logw = np.array([0.0]), np.array([0.0])
        if not parsed["relative"]:
            hz = self._horizons(e, n, np.array([p[1] for p in pts]), kw)
            tot = np.zeros((offsets.size, e.size))
            for k, (_, _, el, s) in enumerate(pts):
                tot += self._logpdf(el - offsets[:, None] - hz[None, :, k], s, eps)
            tot += logw[:, None]
            m = tot.max(axis=0)
            with np.errstate(invalid="ignore"):
                total = np.where(np.isneginf(m), -np.inf, m + np.log(np.exp(tot - m).sum(axis=0)))
        else:
            ring_step = parsed["ring_step_deg"]
            ring_az = np.arange(0.0, 360.0, ring_step)
            ring = self._horizons(e, n, ring_az, kw)                     # (N, R)
            ring = np.concatenate([ring, ring[:, :1]], axis=1)            # wrap for interpolation
            headings = np.arange(0.0, 360.0, parsed["heading_step_deg"])
            acc = np.full(e.size, -np.inf)
            for h in headings:
                preds = []
                for _, rel, el, s in pts:
                    j = ((rel + h) % 360.0) / ring_step
                    j0 = int(np.floor(j))
                    f = j - j0
                    preds.append((el, s, ring[:, j0] * (1 - f) + ring[:, j0 + 1] * f))
                tot = np.zeros((offsets.size, e.size))
                for el, s, pred in preds:
                    tot += self._logpdf(el - offsets[:, None] - pred[None, :], s, eps)
                tot += logw[:, None]
                m = tot.max(axis=0)
                with np.errstate(invalid="ignore"):
                    lse = np.where(np.isneginf(m), -np.inf, m + np.log(np.exp(tot - m).sum(axis=0)))
                acc = np.logaddexp(acc, lse)
            total = acc - np.log(len(headings))
        rec = {"dem_sha256": params["dem_sha256"], "eye_height_m": decimal_str(parsed["eye_height_m"], 3),
               "max_range_m": decimal_str(parsed["max_range_m"], 1), "refraction": decimal_str(parsed["refraction"], 4),
               "outlier_probability": decimal_str(eps, 9), "common_offset_sigma_deg": decimal_str(parsed["common_offset_sigma_deg"], 4)}
        if parsed["relative"]:
            rec.update({"heading_step_deg": decimal_str(parsed["heading_step_deg"], 4), "ring_step_deg": decimal_str(parsed["ring_step_deg"], 4)})
        return LogLikelihoodField(grid, total.reshape(np.shape(lat)), self.name, self.version, rec)

    def dem_frame(self):
        if "frame" not in self.__dict__:
            from ..geo import LocalFrame
            self.__dict__["frame"] = LocalFrame(self.dem.centre)
        return self.__dict__["frame"]

    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Skyline points seen from a known place.

        ``truth``: ``unknown`` (the observer), ``azimuths_deg`` (true azimuths of the points, decimal strings),
        ``frame`` (``true_north`` or ``image_axes``) and ``heading_deg`` for image axes. ``noise``:
        ``elevation_sigma_deg``, ``pitch_sigma_deg`` (an error shared by all points), ``eye_height_m``,
        ``max_range_m``, ``refraction`` and optional ``outlier_probability``. The true skyline comes from this module's elevation grid.
        """
        from ..geo import GeoPoint
        p = GeoPoint.from_record(truth["unknown"])
        e, n, _ = self.dem_frame().to_enu(p.lat_deg, p.lon_deg)
        az = np.array([float(Decimal(a)) for a in truth["azimuths_deg"]])
        hz = horizon(self.dem, np.array([float(e)]), np.array([float(n)]), az,
                     eye_height_m=float(Decimal(noise.get("eye_height_m", "1.6"))),
                     max_range_m=float(Decimal(noise.get("max_range_m", "15000"))),
                     refraction=float(Decimal(noise.get("refraction", "0.13"))))[0]
        if np.isnan(hz).any():
            raise ValueError("the observer is outside the elevation model")
        sigma = float(Decimal(noise["elevation_sigma_deg"]))
        eps = float(Decimal(noise.get("outlier_probability", "0")))
        pitch_sigma = float(Decimal(noise.get("pitch_sigma_deg", "0")))
        pitch = rng.normal(0, pitch_sigma) if pitch_sigma > 0 else 0.0
        frame = truth.get("frame", "true_north")
        heading = float(Decimal(truth.get("heading_deg", "0")))
        out = []
        for k, (a, h) in enumerate(zip(az, hz)):
            el = h + pitch + rng.normal(0, sigma)
            if eps > 0 and rng.random() < eps:
                el = rng.uniform(-10, 60)
            shown = a - heading if frame == "image_axes" else a
            out.append({"kind": "elevation_angle",
                        "value": {"profile_id": "skyline", "azimuth_deg": decimal_str(float(normalise_azimuth(shown)), 6),
                                  "elevation_deg": decimal_str(float(el), 6), "pitch_sigma_deg": decimal_str(pitch_sigma, 6)},
                        "units": "degree", "uncertainty": {"type": "normal", "sigma": decimal_str(sigma, 6)},
                        "reference_frame": {"angle": frame, "time": "not_applicable", "datum": "WGS84"}})
        return out
