"""M1 Geometry: bearings to or from known points (resection and intersection).

Frames (method card ``compliance/method_cards/m1-geometry.md``):

* positions are WGS84 geodetic degrees; heights are not used (the geometry is on the ellipsoid surface);
* an absolute bearing is degrees clockwise from **true north** at the observer, in [0, 360);
* a relative bearing (``image_axes``) is degrees clockwise from the camera's optical axis, whose own
  true-north heading is unknown and is integrated out;
* magnetic and grid north are refused: converting them needs a declination or convergence model, which
  this module does not have.

Observations are record parts (see ``modules.base``):

* ``position`` of a known point: ``value`` = {``point_id``, ``lat_deg``, ``lon_deg``}; ``units`` = ``metre``,
  the unit of its horizontal ``uncertainty`` (the components carry their own units in their names);
* ``bearing``: ``value`` = {``point_id``, ``azimuth_deg``}; ``units`` = ``degree``. In ``resection`` it is
  the direction from the unknown observer to the known point; in ``intersection`` it is the direction from
  the known observer to the unknown target.

Parameters: ``mode`` (``resection`` or ``intersection``), ``outlier_probability`` (decimal string, default
"0": the chance that a bearing is a gross error, modelled as uniform over the circle) and, for relative
bearings, ``heading_step_deg`` (default: the smaller of 1 and half the smallest bearing sigma; the trapezoidal sum of a smooth periodic integrand is accurate far beyond that step).

Relative bearings and the unknown heading (1.1.0). When every relative bearing has a normal uncertainty of
at most 20 degrees and there are at most 12 of them, the heading is integrated out exactly: the product of
the mixtures (1 - eps) N(h; a_i - t_i, s_i) + eps / 360 is expanded over the subsets of bearings treated as
genuine, and each product of normal densities in h has a closed-form integral (the wrapping of the circle is
neglected, which is exact to far below rounding at these widths). Otherwise, or when ``heading_step_deg`` is
given, the sum over a heading grid of 1.0.0 is used. The recorded parameters say which (``heading_integration``).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, LocalFrame, LocalGrid, angle_difference, decimal_str, inverse_many, normalise_azimuth
from ..geo.frames import FrameError
from .base import InputError, Issue, LogLikelihoodField

MODES = ("resection", "intersection")
ANGLE_FRAMES = ("true_north", "image_axes")
MAX_SIGMA_DEG = 30.0
#: Cap on the effective bearing sigma near a known point, where the point's own position error makes the
#: direction to it meaningless (the likelihood there is close to flat).
CAP_SIGMA_DEG = 90.0
LOG_2PI = float(np.log(2 * np.pi))


@dataclass(frozen=True)
class _Point:
    point_id: str
    lat: float
    lon: float
    sigma_m: float


@dataclass(frozen=True)
class _Bearing:
    index: int
    point_id: str
    azimuth: float
    kind: str        # "normal" or "uniform"
    spread: float    # sigma or half-width, degrees
    frame: str


def _dec(value, name: str, index: int, issues: list[Issue]) -> float | None:
    try:
        d = Decimal(value)
        if not d.is_finite():
            raise InvalidOperation
        return float(d)
    except (InvalidOperation, TypeError, ValueError):
        issues.append(Issue("error", "not_a_number", f"observation {index}: {name} is not a decimal number", index))
        return None


def _spread(unc: dict | None, index: int, issues: list[Issue]) -> tuple[str, float] | None:
    if not isinstance(unc, dict):
        issues.append(Issue("error", "uncertainty_missing", f"observation {index} states no uncertainty", index))
        return None
    if unc.get("type") == "normal":
        v = _dec(unc.get("sigma"), "sigma", index, issues)
        return None if v is None else ("normal", v)
    if unc.get("type") == "uniform":
        v = _dec(unc.get("half_width"), "half_width", index, issues)
        return None if v is None else ("uniform", v)
    issues.append(Issue("error", "uncertainty_not_numeric",
                        f"observation {index}: a qualitative uncertainty cannot enter a likelihood", index))
    return None


class GeometryModule:
    name = "M1_geometry"
    version = "1.1.0"
    method_card = "compliance/method_cards/m1-geometry.md"

    # ------------------------------------------------------------------ inputs
    def parse(self, observations: list[dict], params: dict) -> tuple[dict, list[Issue]]:
        issues: list[Issue] = []
        mode = params.get("mode")
        if mode not in MODES:
            issues.append(Issue("error", "mode_unknown", f"mode must be one of {', '.join(MODES)}"))
        eps = 0.0
        if "outlier_probability" in params:
            e = _dec(params["outlier_probability"], "outlier_probability", -1, issues)
            if e is not None and not 0.0 <= e < 1.0:
                issues.append(Issue("error", "outlier_probability_range", "outlier_probability must be in [0, 1)"))
            elif e is not None:
                eps = e
        points: dict[str, _Point] = {}
        bearings: list[_Bearing] = []
        for i, ob in enumerate(observations):
            kind = ob.get("kind")
            value = ob.get("value") or {}
            frame = (ob.get("reference_frame") or {})
            if kind == "position":
                if frame.get("datum") != "WGS84":
                    issues.append(Issue("error", "datum_unsupported", f"observation {i}: position is not on WGS84", i))
                    continue
                if ob.get("units") != "metre":
                    issues.append(Issue("error", "units_unexpected",
                                        f"observation {i}: a position's units (of its uncertainty) must be metre", i))
                    continue
                pid = value.get("point_id")
                lat, lon = _dec(value.get("lat_deg"), "lat_deg", i, issues), _dec(value.get("lon_deg"), "lon_deg", i, issues)
                sp = _spread(ob.get("uncertainty"), i, issues)
                if not isinstance(pid, str) or not pid:
                    issues.append(Issue("error", "point_id_missing", f"observation {i}: position has no point_id", i))
                    continue
                if pid in points:
                    issues.append(Issue("error", "point_duplicate", f"observation {i}: point {pid} given twice", i))
                    continue
                if lat is None or lon is None or sp is None:
                    continue
                try:
                    GeoPoint(lat, lon)
                except FrameError as exc:
                    issues.append(Issue("error", "position_invalid", f"observation {i}: {exc}", i))
                    continue
                sigma_m = sp[1] if sp[0] == "normal" else sp[1] / float(np.sqrt(3.0))
                points[pid] = _Point(pid, lat, lon, sigma_m)
            elif kind == "bearing":
                angle = frame.get("angle")
                if angle not in ANGLE_FRAMES:
                    issues.append(Issue("error", "frame_unsupported",
                                        f"observation {i}: bearings from {angle} are not supported; convert to true north", i))
                    continue
                if ob.get("units") != "degree":
                    issues.append(Issue("error", "units_unexpected", f"observation {i}: a bearing must be in degrees", i))
                    continue
                az = _dec(value.get("azimuth_deg"), "azimuth_deg", i, issues)
                sp = _spread(ob.get("uncertainty"), i, issues)
                pid = value.get("point_id")
                if not isinstance(pid, str) or not pid:
                    issues.append(Issue("error", "point_id_missing", f"observation {i}: bearing has no point_id", i))
                    continue
                if az is None or sp is None:
                    continue
                if not 0.0 < sp[1] <= MAX_SIGMA_DEG:
                    issues.append(Issue("error", "sigma_range",
                                        f"observation {i}: bearing uncertainty must be above 0 and at most {MAX_SIGMA_DEG} degrees", i))
                    continue
                bearings.append(_Bearing(i, pid, float(normalise_azimuth(az)), sp[0], sp[1], angle))
            else:
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M1 does not read {kind!r} observations", i))
        for b in bearings:
            if b.point_id not in points:
                issues.append(Issue("error", "point_unknown", f"observation {b.index}: no position given for {b.point_id}", b.index))
        frames = {b.frame for b in bearings}
        if len(frames) > 1:
            issues.append(Issue("error", "frames_mixed", "bearings mix true-north and image-axes frames"))
        relative = frames == {"image_axes"}
        if relative and mode == "intersection":
            issues.append(Issue("error", "relative_needs_resection",
                                "relative (image-axes) bearings can only be used for resection"))
        need = 3 if relative else 2
        used = {b.point_id for b in bearings}
        if len(bearings) < need or len(used) < need:
            issues.append(Issue("error", "too_few", f"at least {need} bearings to different points are needed"))
        if eps > 0 and len(bearings) < need + 1:
            issues.append(Issue("warning", "outliers_unidentifiable",
                                "with this few bearings a gross error cannot be told apart from a different location"))
        if eps == 0 and len(bearings) >= need + 1:
            issues.append(Issue("warning", "no_outlier_model",
                                "outlier_probability is 0: a single gross error can move the result far from the truth"))
        if mode == "resection" and relative and len(bearings) == 3:
            issues.append(Issue("warning", "danger_circle",
                                "three relative bearings fix a point only away from the circle through the three points"))
        unused = sorted(set(points) - used)
        if unused:
            issues.append(Issue("warning", "points_unused", f"positions with no bearing: {', '.join(unused)}"))
        return {"mode": mode, "eps": eps, "points": points, "bearings": bearings, "relative": relative}, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    # ------------------------------------------------------------------ likelihood
    @staticmethod
    def _log_density(r: np.ndarray, kind: str, spread, eps: float) -> np.ndarray:
        """log of (1 - eps) f(r) + eps / 360 for residuals ``r`` in degrees (density per degree)."""
        if kind == "normal":
            s = np.asarray(spread, dtype=float)
            logf = -0.5 * (r / s) ** 2 - np.log(s) - 0.5 * LOG_2PI
        else:
            hw = np.asarray(spread, dtype=float)
            with np.errstate(divide="ignore"):
                logf = np.where(np.abs(r) <= hw, -np.log(2 * hw), -np.inf)
        if eps <= 0:
            return logf
        return np.logaddexp(np.log1p(-eps) + logf, np.log(eps / 360.0))

    def likelihood(self, grid: LocalGrid, observations: list[dict], params: dict) -> LogLikelihoodField:
        parsed, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        mode, eps, points = parsed["mode"], parsed["eps"], parsed["points"]
        terms = []
        for b in parsed["bearings"]:
            p = points[b.point_id]
            if mode == "resection":   # from each cell (the observer) towards the known point
                az, d = inverse_many(lat, lon, p.lat, p.lon)
            else:                     # from the known observer towards each cell (the target)
                az, d = inverse_many(p.lat, p.lon, lat, lon)
            spread = b.spread
            if p.sigma_m > 0:
                with np.errstate(divide="ignore"):
                    extra = np.degrees(np.arctan2(p.sigma_m, d))
                if b.kind == "normal":
                    spread = np.minimum(np.sqrt(b.spread ** 2 + extra ** 2), CAP_SIGMA_DEG)
                else:
                    spread = np.minimum(b.spread + extra * np.sqrt(3.0), CAP_SIGMA_DEG)
            terms.append((b, az, spread))
        exact = None
        if parsed["relative"]:
            exact = None if "heading_step_deg" in params else self._marginal_exact(terms, eps, grid.shape)
            values = exact if exact is not None else self._marginal_over_heading(terms, eps, params)
        else:
            values = np.zeros(grid.shape)
            for b, az, spread in terms:
                values = values + self._log_density(angle_difference(b.azimuth, az), b.kind, spread, eps)
        record_params = {"mode": mode, "outlier_probability": decimal_str(eps, 12)}
        if parsed["relative"]:
            record_params["heading_integration"] = "exact" if exact is not None else "grid"
            if exact is None:
                record_params["heading_step_deg"] = decimal_str(self._heading_step(terms, params), 6)
        return LogLikelihoodField(grid, values, self.name, self.version, record_params)

    @staticmethod
    def _heading_step(terms, params) -> float:
        if "heading_step_deg" in params:
            step = float(Decimal(params["heading_step_deg"]))
        else:
            smallest = min(b.spread for b, _, _ in terms)
            step = min(1.0, smallest / 2.0)
        if not 0.01 <= step <= 5.0:
            raise InputError([Issue("error", "heading_step_range", "heading_step_deg must be between 0.01 and 5")])
        return step

    EXACT_MAX_BEARINGS = 12
    EXACT_MAX_SIGMA_DEG = 20.0

    def _marginal_exact(self, terms, eps: float, shape) -> np.ndarray | None:
        """log of (1/360) times the integral over the heading of the product of bearing densities, in closed
        form for normal uncertainties (see the module notes); None when the conditions do not hold."""
        n = len(terms)
        if n > self.EXACT_MAX_BEARINGS or any(b.kind != "normal" for b, _, _ in terms):
            return None
        sig = [np.broadcast_to(np.asarray(sp, dtype=float), shape) for _, _, sp in terms]
        if max(float(np.max(s)) for s in sig) > self.EXACT_MAX_SIGMA_DEG:
            return None
        mu = [angle_difference(az, b.azimuth) for b, az, _ in terms]        # the heading each bearing implies
        w = [1.0 / s ** 2 for s in sig]
        log_g, log_u = (np.log1p(-eps), np.log(eps / 360.0)) if eps > 0 else (0.0, -np.inf)
        total = np.full(shape, -np.inf)
        masks = range(1 << n) if eps > 0 else [(1 << n) - 1]
        for mask in masks:
            S = [i for i in range(n) if mask >> i & 1]
            k = len(S)
            val = k * log_g + ((n - k) * log_u if k < n else 0.0)
            if k == 0:
                term = np.full(shape, val + np.log(360.0))
            elif k == 1:
                term = np.full(shape, val)
            else:
                ref = mu[S[0]]
                d = [np.zeros(shape)] + [angle_difference(mu[j], ref) for j in S[1:]]
                ws = [w[j] for j in S]
                W = sum(ws)
                m = sum(wj * dj for wj, dj in zip(ws, d)) / W
                Q = sum(wj * (dj - m) ** 2 for wj, dj in zip(ws, d))
                term = val - 0.5 * Q - 0.5 * (k - 1) * LOG_2PI - sum(np.log(sig[j]) for j in S) - 0.5 * np.log(W)
            total = np.logaddexp(total, term)
        return total - np.log(360.0)

    def _marginal_over_heading(self, terms, eps: float, params: dict) -> np.ndarray:
        """log of the mean over a uniform heading grid of the product of bearing densities.

        A relative bearing t says the point lies at true azimuth t + h, where h is the camera's unknown
        heading. The heading is integrated out under a uniform prior by a sum over ``heading_step_deg``
        steps, in chunks of cells to bound memory.
        """
        step = self._heading_step(terms, params)
        headings = np.arange(0.0, 360.0, step)
        shape = terms[0][1].shape
        flat = [(b, az.ravel(), np.broadcast_to(np.asarray(sp, dtype=float), shape).ravel()) for b, az, sp in terms]
        n = flat[0][1].size
        out = np.empty(n)
        chunk = max(1, 4_000_000 // (len(headings) * max(1, len(flat))))
        for start in range(0, n, chunk):
            sl = slice(start, min(n, start + chunk))
            acc = np.zeros((sl.stop - sl.start, len(headings)))
            for b, az, sp in flat:
                r = angle_difference((b.azimuth + headings)[None, :], az[sl, None])
                acc += self._log_density(r, b.kind, sp[sl, None], eps)
            m = acc.max(axis=1, keepdims=True)
            with np.errstate(invalid="ignore"):
                lse = (m + np.log(np.exp(acc - m).sum(axis=1, keepdims=True)))[:, 0]
            lse = np.where(np.isneginf(m[:, 0]), -np.inf, lse)
            out[sl] = lse - np.log(len(headings))
        return out.reshape(shape)

    # ------------------------------------------------------------------ simulation
    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Synthetic observations from a known truth.

        ``truth``: ``mode``; ``unknown`` ({lat_deg, lon_deg} as decimal strings); ``points`` (list of
        {point_id, lat_deg, lon_deg}); ``frame`` (``true_north`` or ``image_axes``); ``heading_deg`` for
        image axes. ``noise``: ``sigma_deg`` (bearing noise), ``outlier_probability`` and ``point_sigma_m``
        (error in the reported positions of the known points). All values are decimal strings.

        Returns observation drafts (the record parts a module reads), positions first, then bearings in
        the order of ``points``. Bearings that are gross errors are drawn uniformly over the circle.
        """
        mode = truth["mode"]
        if mode not in MODES:
            raise ValueError("unknown mode")
        unknown = GeoPoint.from_record(truth["unknown"])
        frame = truth.get("frame", "true_north")
        sigma = float(Decimal(noise["sigma_deg"]))
        eps = float(Decimal(noise.get("outlier_probability", "0")))
        psig = float(Decimal(noise.get("point_sigma_m", "0")))
        heading = float(Decimal(truth.get("heading_deg", "0")))
        local = LocalFrame(GeoPoint(unknown.lat_deg, unknown.lon_deg))
        positions, bearings = [], []
        for pt in truth["points"]:
            tp = GeoPoint.from_record(pt)
            if psig > 0:
                e, n, _ = local.to_enu(tp.lat_deg, tp.lon_deg)
                de, dn = rng.normal(0.0, psig, 2)
                la, lo, _ = local.to_geodetic(float(e) + de, float(n) + dn, 0.0)
                reported = GeoPoint(float(la), float(lo))
            else:
                reported = tp
            positions.append({
                "kind": "position",
                "value": {"point_id": pt["point_id"], **{k: v for k, v in reported.to_record().items() if k != "h_m"}},
                "units": "metre",
                "uncertainty": {"type": "normal", "sigma": decimal_str(max(psig, 0.001), 3)},
                "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"},
            })
            if mode == "resection":
                az, _ = inverse_many(unknown.lat_deg, unknown.lon_deg, tp.lat_deg, tp.lon_deg)
            else:
                az, _ = inverse_many(tp.lat_deg, tp.lon_deg, unknown.lat_deg, unknown.lon_deg)
            observed = float(az) + rng.normal(0.0, sigma)
            if eps > 0 and rng.random() < eps:
                observed = rng.uniform(0.0, 360.0)
            if frame == "image_axes":
                observed -= heading
            bearings.append({
                "kind": "bearing",
                "value": {"point_id": pt["point_id"], "azimuth_deg": decimal_str(float(normalise_azimuth(observed)), 6)},
                "units": "degree",
                "uncertainty": {"type": "normal", "sigma": decimal_str(sigma, 6)},
                "reference_frame": {"angle": frame, "time": "not_applicable", "datum": "WGS84"},
            })
        return positions + bearings
