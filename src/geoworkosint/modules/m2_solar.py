"""M2 Solar: where (and when) the Sun casts the shadows measured in an image.

Frames: positions WGS84 degrees; time UTC (Unix seconds as decimal strings); azimuths degrees clockwise from
true north; the Sun's position from Skyfield (``geo.sun``), with standard refraction.

Observations (record parts):

* ``event_time``: ``value`` = {``unix_s``} (and optionally ``label``, an ISO text for people); frame time
  ``utc`` or ``local_known_offset`` with ``offset_minutes`` (local = UTC + offset); ``units`` ``second``;
  uncertainty normal (``sigma``) or uniform (``half_width``). Exactly one is needed. An unknown offset is
  refused: the time zone must be settled first.
* ``shadow_azimuth``: {``object_id``, ``azimuth_deg``}, true north, from the object's base to the tip of
  its shadow; the Sun is in the opposite direction.
* ``shadow_length``: {``object_id``, ``ratio``}: shadow length over object height on level ground; the
  Sun's elevation e then satisfies ratio = 1 / tan(e).

The capture time is integrated out over its uncertainty on a grid (by default a step short enough that the
Sun moves well under the measurement uncertainty between steps, at most 4001 steps), so the likelihood is over location; ``time_profile`` gives the distribution over time at a chosen
location (chronolocation). Parameter ``outlier_probability`` mixes each shadow measurement with a uniform
density, as M1 does for bearings. A shadow cannot exist with the Sun below the horizon.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, decimal_str, normalise_azimuth
from ..geo.sun import sun_altaz
from .base import InputError, Issue, LogLikelihoodField

LOG_2PI = float(np.log(2 * np.pi))
RATIO_RANGE = 50.0          # the uniform outlier density for ratios spreads over [0, 50]
MIN_ELEVATION_DEG = 0.5     # below this a measured shadow ratio is meaningless
MAX_TIMES = 4001
DEFAULT_STEP_S = 120.0


def _dec(v):
    try:
        d = Decimal(str(v))
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


class SolarModule:
    name = "M2_solar"
    version = "1.0.0"
    method_card = "compliance/method_cards/m2-solar.md"

    # ------------------------------------------------------------------ inputs
    def parse(self, observations: list[dict], params: dict):
        issues: list[Issue] = []
        time = None
        az, ratio = [], []
        eps = 0.0
        if "outlier_probability" in params:
            e = _dec(params["outlier_probability"])
            if e is None or not 0 <= e < 1:
                issues.append(Issue("error", "outlier_probability_range", "outlier_probability must be in [0, 1)"))
            else:
                eps = e
        for i, ob in enumerate(observations):
            kind, v, unc = ob.get("kind"), ob.get("value") or {}, ob.get("uncertainty") or {}
            frame = ob.get("reference_frame") or {}
            if kind == "event_time":
                if time is not None:
                    issues.append(Issue("error", "time_duplicate", f"observation {i}: only one capture time can be used", i))
                    continue
                if frame.get("time") not in ("utc", "local_known_offset"):
                    issues.append(Issue("error", "time_offset_unknown", f"observation {i}: the time zone must be known", i))
                    continue
                t = _dec(v.get("unix_s"))
                off = _dec(v.get("offset_minutes", "0")) if frame.get("time") == "local_known_offset" else 0.0
                if t is None or off is None or abs(off) > 18 * 60:
                    issues.append(Issue("error", "not_a_number", f"observation {i}: the time or its offset is not valid", i))
                    continue
                if unc.get("type") == "normal" and (_dec(unc.get("sigma")) or 0) > 0:
                    spread = ("normal", _dec(unc["sigma"]))
                elif unc.get("type") == "uniform" and (_dec(unc.get("half_width")) or 0) > 0:
                    spread = ("uniform", _dec(unc["half_width"]))
                else:
                    issues.append(Issue("error", "uncertainty_not_numeric", f"observation {i}: a numerical time uncertainty is needed", i))
                    continue
                if spread[1] > 7 * 86400:
                    issues.append(Issue("error", "time_window_long", f"observation {i}: time windows over a week are not supported", i))
                    continue
                time = (i, t - off * 60.0, spread)
            elif kind in ("shadow_azimuth", "shadow_length"):
                if unc.get("type") != "normal" or not (_dec(unc.get("sigma")) or 0) > 0:
                    issues.append(Issue("error", "uncertainty_not_numeric", f"observation {i}: a normal uncertainty is needed", i))
                    continue
                s = _dec(unc["sigma"])
                if kind == "shadow_azimuth":
                    if frame.get("angle") != "true_north":
                        issues.append(Issue("error", "frame_unsupported", f"observation {i}: shadow azimuths must be from true north", i))
                        continue
                    a = _dec(v.get("azimuth_deg"))
                    if a is None or s > 30:
                        issues.append(Issue("error", "sigma_range", f"observation {i}: azimuth or its uncertainty invalid", i))
                        continue
                    az.append((i, float(normalise_azimuth(a)), s))
                else:
                    r = _dec(v.get("ratio"))
                    if r is None or r <= 0 or ob.get("units") != "ratio":
                        issues.append(Issue("error", "not_a_number", f"observation {i}: the ratio must be a positive number in units 'ratio'", i))
                        continue
                    ratio.append((i, r, s))
            else:
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M2 does not read {kind!r}", i))
        if time is None:
            issues.append(Issue("error", "time_missing", "a capture time (event_time) is needed"))
        if not az and not ratio:
            issues.append(Issue("error", "too_few", "at least one shadow measurement is needed"))
        if az and not ratio:
            issues.append(Issue("warning", "azimuth_only", "without a shadow length the Sun's elevation is free: the result is a broad band"))
        if ratio and not az:
            issues.append(Issue("warning", "ratio_only", "without a shadow direction every place at the right solar elevation fits: the result is a ring"))
        return {"time": time, "az": az, "ratio": ratio, "eps": eps}, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    # ------------------------------------------------------------------ time grid
    @staticmethod
    def default_step(parsed) -> float:
        """A time step fine enough that the Sun moves well under the measurement uncertainty between steps:
        the Sun's azimuth can change by up to about 1 degree a minute near the zenith, its elevation by 0.25."""
        _, _, (kind, spread) = parsed["time"]
        step = DEFAULT_STEP_S
        if kind == "normal":
            step = min(step, spread / 4)
        for _, _, s in parsed["az"]:
            step = min(step, 60.0 * s / 3.0)
        for _, q, s in parsed["ratio"]:
            # elevation uncertainty implied by the ratio's: de = s * sin(e)^2, with e from the measured ratio
            e = np.arctan(1.0 / q)
            step = min(step, 60.0 * np.degrees(s * np.sin(e) ** 2) / 0.25 / 3.0)
        return float(max(step, 1.0))

    def time_grid(self, time, params, parsed=None) -> tuple[np.ndarray, np.ndarray]:
        _, t0, (kind, spread) = time
        step = _dec(params["time_step_s"]) if "time_step_s" in params else self.default_step(parsed)
        if not step or step <= 0:
            raise InputError([Issue("error", "time_step_invalid", "time_step_s must be positive")])
        half = spread if kind == "uniform" else 4 * spread
        k = int(np.ceil(2 * half / step) + 1)
        if k > MAX_TIMES:
            raise InputError([Issue("error", "time_window_long", f"the time window needs {k} steps; at most {MAX_TIMES} are allowed")])
        if k == 1:
            return np.array([t0]), np.array([0.0])
        times = t0 + np.linspace(-half, half, k)
        if kind == "uniform":
            logw = np.full(k, -np.log(k))
        else:
            logw = -0.5 * ((times - t0) / spread) ** 2
            logw -= np.log(np.exp(logw - logw.max()).sum()) + logw.max()
        return times, logw

    # ------------------------------------------------------------------ likelihood
    def _log_at(self, parsed, alt, az) -> np.ndarray:
        eps = parsed["eps"]
        total = np.zeros_like(alt)
        up = alt > 0.0
        for _, a, s in parsed["az"]:
            r = ((a - (az + 180.0)) + 180.0) % 360.0 - 180.0
            logf = np.where(up, -0.5 * (r / s) ** 2 - np.log(s) - 0.5 * LOG_2PI, -np.inf)
            total = total + (np.logaddexp(np.log1p(-eps) + logf, np.log(eps / 360.0)) if eps > 0 else logf)
        for _, q, s in parsed["ratio"]:
            ok = alt > MIN_ELEVATION_DEG
            pred = np.where(ok, 1.0 / np.tan(np.radians(np.maximum(alt, MIN_ELEVATION_DEG))), np.inf)
            logf = np.where(ok, -0.5 * ((q - pred) / s) ** 2 - np.log(s) - 0.5 * LOG_2PI, -np.inf)
            total = total + (np.logaddexp(np.log1p(-eps) + logf, np.log(eps / RATIO_RANGE)) if eps > 0 else logf)
        return total

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        parsed, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        flat_lat, flat_lon = np.ravel(lat), np.ravel(lon)
        times, logw = self.time_grid(parsed["time"], params, parsed)
        acc = np.full(flat_lat.shape, -np.inf)
        for t, w in zip(times, logw):
            alt, az = sun_altaz(flat_lat, flat_lon, float(t))
            with np.errstate(invalid="ignore"):
                acc = np.logaddexp(acc, w + self._log_at(parsed, alt, az))
        from ..geo.sun import versions
        return LogLikelihoodField(grid, acc.reshape(np.shape(lat)), self.name, self.version,
                                  {"times": len(times), "time_step_s": decimal_str(float(times[1] - times[0]) if len(times) > 1 else 0.0, 3),
                                   "outlier_probability": decimal_str(parsed["eps"], 9), "ephemeris": versions()["ephemeris"]})

    def time_profile(self, point: GeoPoint, observations: list[dict], params: dict) -> dict:
        """Probability of each time on the grid at one location: chronolocation given a place."""
        parsed, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        times, logw = self.time_grid(parsed["time"], params, parsed)
        logs = np.array([w + float(self._log_at(parsed, *sun_altaz(point.lat_deg, point.lon_deg, float(t)))[0])
                         for t, w in zip(times, logw)])
        if not np.isfinite(logs).any():
            return {"times": [decimal_str(float(t), 0) for t in times], "probability": ["0"] * len(times), "compatible": False}
        p = np.exp(logs - logs.max())
        p /= p.sum()
        return {"times": [decimal_str(float(t), 0) for t in times], "probability": [decimal_str(float(x), 9) for x in p],
                "compatible": True}

    # ------------------------------------------------------------------ simulation
    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Shadow measurements and a capture time from a known place and instant.

        ``truth``: ``unknown`` ({lat_deg, lon_deg}), ``unix_s``, ``objects`` ([{object_id}]). ``noise``:
        ``azimuth_sigma_deg``, ``ratio_sigma``, and ``time_sigma_s`` (normal) or ``time_half_width_s``
        (uniform window that contains the true time); ``outlier_probability`` optional.
        """
        p = GeoPoint.from_record(truth["unknown"])
        t = float(Decimal(truth["unix_s"]))
        alt, az = sun_altaz(p.lat_deg, p.lon_deg, t)
        alt, az = float(alt[0]), float(az[0])
        if alt <= MIN_ELEVATION_DEG + 1:
            raise ValueError("the Sun is too low at the true time to cast a measurable shadow")
        sa, sr = float(Decimal(noise["azimuth_sigma_deg"])), float(Decimal(noise["ratio_sigma"]))
        eps = float(Decimal(noise.get("outlier_probability", "0")))
        if "time_half_width_s" in noise:
            hw = float(Decimal(noise["time_half_width_s"]))
            reported, unc = t + rng.uniform(-hw, hw), {"type": "uniform", "half_width": decimal_str(hw, 3)}
        else:
            ts = float(Decimal(noise["time_sigma_s"]))
            reported, unc = t + rng.normal(0, ts), {"type": "normal", "sigma": decimal_str(ts, 3)}
        out = [{"kind": "event_time", "value": {"unix_s": decimal_str(reported, 3)}, "units": "second", "uncertainty": unc,
                "reference_frame": {"angle": "not_applicable", "time": "utc", "datum": "not_applicable"}}]
        for obj in truth["objects"]:
            a = az + 180.0 + rng.normal(0, sa)
            if eps > 0 and rng.random() < eps:
                a = rng.uniform(0, 360)
            q = 1.0 / np.tan(np.radians(alt)) + rng.normal(0, sr)
            out.append({"kind": "shadow_azimuth", "value": {"object_id": obj["object_id"], "azimuth_deg": decimal_str(float(normalise_azimuth(a)), 6)},
                        "units": "degree", "uncertainty": {"type": "normal", "sigma": decimal_str(sa, 6)},
                        "reference_frame": {"angle": "true_north", "time": "not_applicable", "datum": "WGS84"}})
            out.append({"kind": "shadow_length", "value": {"object_id": obj["object_id"], "ratio": decimal_str(max(q, 1e-6), 6)},
                        "units": "ratio", "uncertainty": {"type": "normal", "sigma": decimal_str(sr, 6)},
                        "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}})
        return out

