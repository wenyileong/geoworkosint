"""M6 Transport tracks: where a camera could have been, given that it saw a vehicle, vessel or aircraft whose
track is known (an ADS-B, AIS or GPS track export), at a known time.

Observations (record parts; numbers are decimal strings):

* ``track_point``: one fix of a track: ``value`` = {``track_id``, ``time_s`` (Unix seconds, UTC),
  ``lat_deg``, ``lon_deg``}; normal uncertainty in metres (the fix's position error);
  ``reference_frame`` = {``datum``: ``WGS84``, ``time``: ``utc``};
* ``platform_sighting``: the camera saw the platform of a track: ``value`` = {``track_id``, ``time_s``, and at
  least one of ``bearing_deg`` (true azimuth from the camera to the platform) with ``bearing_sigma_deg``,
  ``range_m`` (horizontal distance) with ``range_sigma_m``, or ``max_range_m`` (it was within this distance:
  a visibility limit)}; normal uncertainty in seconds on the time (the camera's clock and the moment read
  from the picture).

Model. The platform's position at the sighting time is interpolated linearly between the two fixes either
side (in a local tangent plane centred on the track), with variance ``(1-w) s_a^2 + w s_b^2`` from the fixes
plus an allowance ``(c w (1-w) L)^2`` for the path not being straight between them (``L`` the distance
between the fixes, ``c`` = ``curve_allowance``, default 0.5); the time is integrated out by 7-point
Gauss-Hermite quadrature. From each candidate cell, the geodesic distance ``d`` and azimuth to the
platform are computed on the ellipsoid (PROJ). With ``s`` the platform's position error combined with the
cell's own extent (side / sqrt(12)):

* a bearing contributes a normal density on the wrapped difference of azimuths, with standard deviation
  ``sqrt(sigma_b^2 + (s / max(d, s))^2)`` radians;
* a range contributes a normal density on ``d`` with variance ``sigma_r^2 + s^2``;
* a visibility limit contributes ``Phi((R - d) / sqrt(s^2 + (0.05 R)^2))``: probably within ``R``, with a
  soft edge.

Gross errors. With ``outlier_probability`` e > 0 each sighting is genuine with probability 1 - e, or else
says nothing about the place (bearing uniform over the circle, range uniform over ``outlier_range_m``,
visibility certain); sightings are taken as independent.

Heights are not modelled: distances are horizontal, so an aircraft's altitude must be allowed for in the
stated range or visibility limit (see the method card). A sighting time outside the track is an error; a
gap between fixes longer than ``max_gap_s`` (default 300 s) around a sighting is a warning.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str, inverse_many
from .base import InputError, Issue, LogLikelihoodField

GH_NODES, GH_WEIGHTS = np.polynomial.hermite_e.hermegauss(7)
GH_LOGW = np.log(GH_WEIGHTS / GH_WEIGHTS.sum())
LOG_2PI = math.log(2 * math.pi)
FRAME = {"angle": "true_north", "time": "utc", "datum": "WGS84"}


def _dec(v):
    try:
        d = Decimal(str(v))
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _sigma(ob) -> float | None:
    unc = ob.get("uncertainty") or {}
    s = _dec(unc.get("sigma")) if unc.get("type") == "normal" else None
    return s if s is not None and s > 0 else None


def _log_ndtr(z: np.ndarray) -> np.ndarray:
    """log of the standard normal distribution function, accurate in the lower tail."""
    from math import erfc
    z = np.asarray(z, dtype=float)
    out = np.empty_like(z)
    lo = z < -5.0
    if (~lo).any():
        out[~lo] = np.log(0.5 * np.vectorize(erfc, otypes=[float])(-z[~lo] / math.sqrt(2.0)))
    zl = z[lo]   # asymptotic series for the far lower tail
    out[lo] = -0.5 * zl ** 2 - np.log(-zl) - 0.5 * LOG_2PI + np.log1p(-1.0 / zl ** 2 + 3.0 / zl ** 4)
    return out


class TracksModule:
    name = "M6_tracks"
    version = "1.0.0"
    method_card = "compliance/method_cards/m6-tracks.md"

    # ------------------------------------------------------------------ inputs
    def parse(self, observations: list[dict], params: dict):
        issues: list[Issue] = []

        def num(key, default, lo, hi):
            if key not in params:
                return default
            v = _dec(params[key])
            if v is None or not lo <= v <= hi:
                issues.append(Issue("error", "param_range", f"{key} must be between {lo} and {hi}"))
                return default
            return v
        eps = num("outlier_probability", 0.0, 0.0, 0.5)
        out_range = num("outlier_range_m", 50000.0, 1.0, 1e7)
        curve = num("curve_allowance", 0.5, 0.0, 2.0)
        max_gap = num("max_gap_s", 300.0, 1.0, 86400.0)
        tracks: dict[str, list] = {}
        sightings = []
        for i, ob in enumerate(observations):
            kind, v = ob.get("kind"), ob.get("value") or {}
            frame = ob.get("reference_frame") or {}
            s = _sigma(ob)
            if kind not in ("track_point", "platform_sighting"):
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M6 does not read {kind!r}", i))
                continue
            if s is None:
                issues.append(Issue("error", "uncertainty_not_numeric", f"observation {i}: a positive normal uncertainty is needed", i))
                continue
            tid, t = v.get("track_id"), _dec(v.get("time_s"))
            if not tid or t is None:
                issues.append(Issue("error", "value_invalid", f"observation {i}: a track id and a time are needed", i))
                continue
            if frame.get("time") != "utc":
                issues.append(Issue("error", "frame_unsupported", f"observation {i}: times must be UTC", i))
                continue
            if kind == "track_point":
                lat, lon = _dec(v.get("lat_deg")), _dec(v.get("lon_deg"))
                if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 360 or frame.get("datum") != "WGS84":
                    issues.append(Issue("error", "position_invalid", f"observation {i}: a WGS84 position is needed", i))
                    continue
                tracks.setdefault(str(tid), []).append((t, lat, lon, s, i))
            else:
                b, bs = _dec(v.get("bearing_deg")), _dec(v.get("bearing_sigma_deg"))
                r, rs = _dec(v.get("range_m")), _dec(v.get("range_sigma_m"))
                mx = _dec(v.get("max_range_m"))
                if b is not None and (bs is None or bs <= 0 or frame.get("angle") != "true_north"):
                    issues.append(Issue("error", "bearing_invalid", f"observation {i}: a true-north bearing needs a positive bearing_sigma_deg", i))
                    continue
                if r is not None and (rs is None or rs <= 0 or r < 0):
                    issues.append(Issue("error", "range_invalid", f"observation {i}: a range needs a positive range_sigma_m", i))
                    continue
                if mx is not None and mx <= 0:
                    issues.append(Issue("error", "range_invalid", f"observation {i}: max_range_m must be positive", i))
                    continue
                if b is None and r is None and mx is None:
                    issues.append(Issue("error", "sighting_empty", f"observation {i}: a bearing, a range or a visibility limit is needed", i))
                    continue
                sightings.append({"i": i, "track": str(tid), "t": t, "t_sd": s, "bearing": b, "bearing_sd": bs, "range": r,
                                  "range_sd": rs, "max_range": mx})
        for tid, pts in tracks.items():
            pts.sort()
            if len(pts) < 2:
                issues.append(Issue("error", "track_short", f"track {tid} needs at least two fixes"))
            if len({p[0] for p in pts}) != len(pts):
                issues.append(Issue("error", "track_duplicate_time", f"track {tid} has two fixes at the same time"))
        used = set()
        for s in sightings:
            pts = tracks.get(s["track"])
            if not pts:
                issues.append(Issue("error", "track_unknown", f"observation {s['i']}: no fixes for track {s['track']}", s["i"]))
                continue
            used.add(s["track"])
            t0, t1 = pts[0][0], pts[-1][0]
            if not t0 <= s["t"] <= t1:
                issues.append(Issue("error", "sighting_outside_track", f"observation {s['i']}: the sighting is outside the track's times", s["i"]))
                continue
            k = int(np.searchsorted([p[0] for p in pts], s["t"]))
            gap = pts[min(k, len(pts) - 1)][0] - pts[max(k - 1, 0)][0]
            if gap > max_gap:
                issues.append(Issue("warning", "track_gap", f"observation {s['i']}: the fixes either side are {gap:.0f} s apart", s["i"]))
            if s["t_sd"] > (t1 - t0) / 4:
                issues.append(Issue("warning", "time_uncertain", f"observation {s['i']}: the time uncertainty is large against the track", s["i"]))
        unused = sorted(set(tracks) - used)
        if unused:
            issues.append(Issue("warning", "track_unused", f"tracks not used by any sighting: {', '.join(unused)}"))
        if not sightings:
            issues.append(Issue("error", "too_few", "at least one sighting is needed"))
        return {"tracks": tracks, "sightings": sightings, "eps": eps, "out_range": out_range, "curve": curve,
                "max_gap": max_gap}, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    # ------------------------------------------------------------------ the platform's position
    @staticmethod
    def platform_at(pts, t: np.ndarray, curve: float):
        """Latitude, longitude and position standard deviation (m) of the platform at times ``t``."""
        times = np.array([p[0] for p in pts])
        lat0, lon0 = float(np.mean([p[1] for p in pts])), float(np.mean([p[2] for p in pts]))
        frame = LocalFrame(GeoPoint(lat0, lon0))
        e, n, _ = frame.to_enu(np.array([p[1] for p in pts]), np.array([p[2] for p in pts]), 0.0)
        sd = np.array([p[3] for p in pts])
        t = np.clip(np.asarray(t, dtype=float), times[0], times[-1])
        k = np.clip(np.searchsorted(times, t, side="right"), 1, len(times) - 1)
        a, b = k - 1, k
        w = (t - times[a]) / (times[b] - times[a])
        pe, pn = (1 - w) * e[a] + w * e[b], (1 - w) * n[a] + w * n[b]
        seg = np.hypot(e[b] - e[a], n[b] - n[a])
        var = (1 - w) * sd[a] ** 2 + w * sd[b] ** 2 + (curve * w * (1 - w) * seg) ** 2
        lat, lon, _ = frame.to_geodetic(pe, pn, 0.0)
        return np.asarray(lat, dtype=float), np.asarray(lon, dtype=float), np.sqrt(var)

    # ------------------------------------------------------------------ likelihood
    def _sighting_loglik(self, P, s, lat, lon, cell_sd):
        pts = P["tracks"][s["track"]]
        acc = np.full(lat.size, -np.inf)
        ts = s["t"] + s["t_sd"] * GH_NODES
        plat, plon, psd = self.platform_at(pts, ts, P["curve"])
        for k, lw in enumerate(GH_LOGW):
            az, d = inverse_many(lat, lon, plat[k], plon[k])
            sd = np.sqrt(psd[k] ** 2 + cell_sd ** 2)
            ll = np.zeros(lat.size)
            if s["bearing"] is not None:
                diff = np.radians((az - s["bearing"] + 180.0) % 360.0 - 180.0)
                sig = np.sqrt(math.radians(s["bearing_sd"]) ** 2 + (sd / np.maximum(d, sd)) ** 2)
                ll += -0.5 * (diff / sig) ** 2 - np.log(sig) - 0.5 * LOG_2PI
            if s["range"] is not None:
                var = s["range_sd"] ** 2 + sd ** 2
                ll += -0.5 * (d - s["range"]) ** 2 / var - 0.5 * np.log(var) - 0.5 * LOG_2PI
            if s["max_range"] is not None:
                R = s["max_range"]
                ll += _log_ndtr((R - d) / np.sqrt(sd ** 2 + (0.05 * R) ** 2))
            acc = np.logaddexp(acc, lw + ll)
        if P["eps"] > 0:
            gross = 0.0
            if s["bearing"] is not None:
                gross += -math.log(2 * math.pi)
            if s["range"] is not None:
                gross += -math.log(P["out_range"])
            acc = np.logaddexp(math.log1p(-P["eps"]) + acc, math.log(P["eps"]) + gross)
        return acc

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        P, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        flat_lat, flat_lon = np.ravel(lat).astype(float), np.ravel(lon).astype(float)
        side = np.ravel(np.broadcast_to(grid.size_m if hasattr(grid, "size_m") else grid.step_m, np.shape(lat))).astype(float)
        cell_sd = side / np.sqrt(12.0)
        total = np.zeros(flat_lat.size)
        for s in P["sightings"]:
            for lo in range(0, flat_lat.size, 8192):                   # bounded memory
                sl = slice(lo, lo + 8192)
                total[sl] += self._sighting_loglik(P, s, flat_lat[sl], flat_lon[sl], cell_sd[sl])
        params_out = {"outlier_probability": decimal_str(P["eps"], 9), "outlier_range_m": decimal_str(P["out_range"], 3),
                      "curve_allowance": decimal_str(P["curve"], 6), "max_gap_s": decimal_str(P["max_gap"], 3),
                      "sightings": len(P["sightings"]), "tracks": len(P["tracks"]), "time_nodes": len(GH_NODES),
                      "distance": "geodesic (PROJ), horizontal", "cell_average": "linearised"}
        return LogLikelihoodField(grid, total.reshape(np.shape(lat)), self.name, self.version, params_out)

    # ------------------------------------------------------------------ simulation
    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Reported fixes of each track and the camera's sightings, from a known camera position.

        ``truth``: ``unknown`` ({lat_deg, lon_deg}, the camera), ``tracks`` ([{track_id, path: [[time_s,
        lat_deg, lon_deg], ...]}], each platform's true path, densely sampled), ``sightings`` ([{track_id,
        time_s}], the true moments seen). ``noise``: ``fix_interval_s`` (fixes reported this often, from
        the start of each path), ``track_sigma_m``, ``time_sigma_s``, ``bearing_sigma_deg`` (empty: no
        bearings), ``range_sigma_m`` (empty: no ranges), ``max_range_m`` (empty: no visibility limit), and
        ``outlier_probability`` (each sighting's bearing and range replaced by uniform values).
        """
        f = lambda k: _dec(noise.get(k)) if noise.get(k) not in (None, "") else None     # noqa: E731
        cam = GeoPoint.from_record(truth["unknown"])
        out = []
        paths = {}
        for tr in truth["tracks"]:
            path = np.array([[float(Decimal(str(x))) for x in row] for row in tr["path"]])
            paths[tr["track_id"]] = path
            every = f("fix_interval_s") or 10.0
            fix_t = np.arange(path[0, 0], path[-1, 0] + 1e-9, every)
            lat = np.interp(fix_t, path[:, 0], path[:, 1])
            lon = np.interp(fix_t, path[:, 0], path[:, 2])
            sd = f("track_sigma_m") or 10.0
            frame = LocalFrame(GeoPoint(float(lat.mean()), float(lon.mean())))
            e, n, _ = frame.to_enu(lat, lon, 0.0)
            e, n = e + rng.normal(0, sd, e.size), n + rng.normal(0, sd, n.size)
            la, lo, _ = frame.to_geodetic(e, n, 0.0)
            for t, a, b in zip(fix_t, np.atleast_1d(la), np.atleast_1d(lo)):
                out.append({"kind": "track_point", "value": {"track_id": tr["track_id"], "time_s": decimal_str(float(t), 3),
                                                             "lat_deg": decimal_str(float(a), 9), "lon_deg": decimal_str(float(b), 9)},
                            "units": "metre", "uncertainty": {"type": "normal", "sigma": decimal_str(sd, 6)},
                            "reference_frame": dict(FRAME)})
        eps = f("outlier_probability") or 0.0
        for s in truth["sightings"]:
            path = paths[s["track_id"]]
            t = float(Decimal(str(s["time_s"])))
            plat, plon = float(np.interp(t, path[:, 0], path[:, 1])), float(np.interp(t, path[:, 0], path[:, 2]))
            az, d = inverse_many(cam.lat_deg, cam.lon_deg, plat, plon)
            az, d = float(az), float(d)
            gross = eps > 0 and rng.uniform() < eps
            tsd = f("time_sigma_s") or 1.0
            v = {"track_id": s["track_id"], "time_s": decimal_str(t + float(rng.normal(0, tsd)), 3)}
            if f("bearing_sigma_deg"):
                bs = f("bearing_sigma_deg")
                b = rng.uniform(0, 360) if gross else (az + rng.normal(0, bs)) % 360.0
                v.update({"bearing_deg": decimal_str(float(b), 6), "bearing_sigma_deg": decimal_str(bs, 6)})
            if f("range_sigma_m"):
                rs = f("range_sigma_m")
                r = rng.uniform(0, 50000) if gross else max(0.0, d + rng.normal(0, rs))
                v.update({"range_m": decimal_str(float(r), 3), "range_sigma_m": decimal_str(rs, 6)})
            if f("max_range_m"):
                v["max_range_m"] = decimal_str(f("max_range_m"), 3)
            out.append({"kind": "platform_sighting", "value": v, "units": "second",
                        "uncertainty": {"type": "normal", "sigma": decimal_str(tsd, 6)}, "reference_frame": dict(FRAME)})
        return out


# ---------------------------------------------------------------------- track files
def _unix(text: str) -> float:
    s = text.strip()
    try:
        return float(Decimal(s))
    except InvalidOperation:
        pass
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"time {s!r} has no time zone; give UTC (Z) or an offset")
    return dt.astimezone(timezone.utc).timestamp()


def _track_point(track_id: str, t: float, lat, lon, sigma) -> dict:
    """One ``track_point`` observation, refusing coordinates, times or uncertainties a track file cannot mean."""
    try:
        lat, lon, sd = Decimal(str(lat).strip()), Decimal(str(lon).strip()), Decimal(str(sigma).strip())
    except InvalidOperation:
        raise ValueError("latitude, longitude and uncertainty must be numbers") from None
    if not (lat.is_finite() and lon.is_finite() and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"position {lat}, {lon} is not a WGS84 latitude and longitude")
    if not (sd.is_finite() and sd > 0):
        raise ValueError(f"uncertainty {sd} must be a positive number of metres")
    if not math.isfinite(t) or abs(t) > 1e11:
        raise ValueError(f"time {t} is out of range")
    return {"kind": "track_point", "value": {"track_id": track_id, "time_s": decimal_str(t, 3), "lat_deg": str(lat), "lon_deg": str(lon)},
            "units": "metre", "uncertainty": {"type": "normal", "sigma": str(sd)}, "reference_frame": dict(FRAME)}


def track_points_from_csv(text: str, track_id: str, sigma_m: str) -> list[dict]:
    """``track_point`` observations from a CSV export with columns ``time`` (ISO 8601 with a zone, or Unix
    seconds), ``lat`` and ``lon`` (WGS84 degrees), and optionally ``sigma_m`` per fix. Read with the standard
    library's CSV reader; the file itself is evidence and is recorded in the case before this is used."""
    try:
        return _track_points_from_csv(text, track_id, sigma_m)
    except csv.Error as exc:                       # malformed CSV (stray quotes, NUL bytes, line breaks in fields)
        raise ValueError(f"not a readable CSV file: {exc}") from None


def _track_points_from_csv(text: str, track_id: str, sigma_m: str) -> list[dict]:
    rows = csv.DictReader(io.StringIO(text))
    names = {(n or "").strip().lower(): n for n in rows.fieldnames or []}
    need = [k for k in ("time", "lat", "lon") if k not in names]
    if need:
        raise ValueError(f"the track file needs columns time, lat and lon (missing: {', '.join(need)})")
    out = []
    for k, row in enumerate(rows, start=2):
        try:
            sd = (row.get(names.get("sigma_m", ""), "") or "").strip() or sigma_m
            out.append(_track_point(track_id, _unix(row[names["time"]]), row[names["lat"]], row[names["lon"]], sd))
        except (ValueError, InvalidOperation, AttributeError, OverflowError) as exc:
            raise ValueError(f"line {k}: {exc}") from None
    return out


def track_points_from_gpx(data: bytes, track_id: str, sigma_m: str) -> list[dict]:
    """``track_point`` observations from a GPX file, read with ``gpxpy`` (optional extra ``tracks``)."""
    import gpxpy
    import gpxpy.gpx
    try:
        gpx = gpxpy.parse(data.decode("utf-8"))
    except (gpxpy.gpx.GPXException, ValueError) as exc:     # malformed XML, or not UTF-8
        raise ValueError(f"not a readable GPX file: {exc}") from None
    out = []
    for trk in gpx.tracks:
        for seg in trk.segments:
            for p in seg.points:
                if p.time is None:
                    raise ValueError("a GPX point has no time")
                t = p.time if p.time.tzinfo else p.time.replace(tzinfo=timezone.utc)
                out.append(_track_point(track_id, t.timestamp(), decimal_str(p.latitude, 9), decimal_str(p.longitude, 9), sigma_m))
    return out
