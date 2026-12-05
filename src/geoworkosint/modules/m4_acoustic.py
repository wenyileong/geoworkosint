"""M4 Acoustic: locating a sound source from its arrival times at several recorders (TDOA), and ranging
from the delay between a flash and its bang.

Observations (record parts; numbers are decimal strings):

* ``position`` of a recorder: ``value`` = {``point_id`` (the sensor id), ``lat_deg``, ``lon_deg``}, normal
  uncertainty in metres (the recorder's own position error, which is integrated out);
* ``acoustic_onset``: ``value`` = {``event_id``, ``sensor_id``, ``clock_id``, ``time_s``}, the time at which
  the sound of an event reaches a recorder, read on that recorder's own clock (``reference_frame.time`` =
  ``media_clock``); normal uncertainty in seconds. ``clock_id`` defaults to the sensor id; recorders sharing
  a clock (channels of one file) share an id;
* ``clock_offset``: ``value`` = {``clock_a``, ``clock_b``, ``offset_s``} where ``offset_s`` is clock b's
  reading minus clock a's reading at the same instant, from synchronisation (``media.sync``); normal
  uncertainty. When the common sound used for synchronisation came from a known place, ``sensor_a``,
  ``sensor_b``, ``ref_lat_deg`` and ``ref_lon_deg`` are given and the offset includes its travel-time
  difference, which the model accounts for;
* ``air_temperature``: ``value`` = {``celsius``}, normal uncertainty (at most one; without it 15 +/- 10 C
  is assumed, with a warning);
* ``flash_to_bang``: ``value`` = {``event_id``, ``sensor_id``, ``delay_s``}, the delay at one recorder
  between seeing the event and hearing it; normal uncertainty. Light's travel time is neglected.

Emission times and clock offsets get a broad normal prior centred on their least-squares values from the
readings alone (ignoring distances), which keeps the arithmetic well conditioned; with the default width
of 1000 s its effect on comparisons between places is far below rounding.

Model. The speed of sound in dry still air is ``v = 331.3 sqrt(1 + T / 273.15)`` m/s; the temperature is
integrated out by 7-point Gauss-Hermite quadrature. Distances are horizontal, in a local tangent plane
(the source and the recorders are taken to be at the same height). Each onset is
``t0_event + d(x, sensor) / v - o_clock`` where ``t0`` is the unknown emission time and ``o`` the unknown
offset of the clock from the reference clock (the first in sorted order, or ``reference_clock``); each
synchronisation reading is ``o_a - o_b`` (plus the travel-time difference from a known reference point);
each flash-to-bang delay is ``d / v``. Emission times and clock offsets have a broad normal prior
(``nuisance_sigma_s``, default 1000 s), the recorders' position errors their stated normal prior; the
model is then linear Gaussian in them and they are integrated out exactly at every cell.

Gross errors. With ``outlier_probability`` e > 0, each timing reading (onset, synchronisation or delay) is
genuine with probability 1 - e or uniform over ``outlier_range_s`` (default 60 s), and *at most one* reading
is taken to be wrong: the likelihood is the mixture over "none wrong" and "reading i wrong" for every i,
computed by rank-one updates. Two or more gross errors are outside the model (and its calibration).

Cells, not points. Arrival-time differences pin a source down to metres, far finer than the coarse cells
the engine starts from, so a value at a cell's centre can miss a narrow peak inside it (and the engine then
never refines there). The source's place within a cell is therefore treated as one more nuisance, uniform
over the cell and approximated as normal with standard deviation side / sqrt(12) on each axis, entering
each reading through its distance derivative: the likelihood is (to first order) the cell's average, not
its centre value. On the small cells where the result is decided the effect vanishes.

Wind, humidity, temperature gradients, echoes and the source's height are not modelled; their effect must
be covered by the stated uncertainties (see the method card).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str
from .base import InputError, Issue, LogLikelihoodField

LOG_2PI = float(np.log(2 * np.pi))
GH_NODES, GH_WEIGHTS = np.polynomial.hermite_e.hermegauss(7)
GH_LOGW = np.log(GH_WEIGHTS / GH_WEIGHTS.sum())
DEFAULT_TEMPERATURE = (15.0, 10.0)


def sound_speed(celsius) -> np.ndarray:
    """Speed of sound in dry still air (m/s) at ``celsius``."""
    return 331.3 * np.sqrt(1.0 + np.asarray(celsius, dtype=float) / 273.15)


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


class AcousticModule:
    name = "M4_acoustic"
    version = "1.0.0"
    method_card = "compliance/method_cards/m4-acoustic.md"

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
        rng_s = num("outlier_range_s", 60.0, 0.01, 86400.0)
        nuis = num("nuisance_sigma_s", 1000.0, 1.0, 1e6)
        sensors, onsets, syncs, flashes, temps = {}, [], [], [], []
        for i, ob in enumerate(observations):
            kind, v = ob.get("kind"), ob.get("value") or {}
            frame = ob.get("reference_frame") or {}
            s = _sigma(ob)
            if kind not in ("position", "acoustic_onset", "clock_offset", "air_temperature", "flash_to_bang"):
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M4 does not read {kind!r}", i))
                continue
            if s is None:
                issues.append(Issue("error", "uncertainty_not_numeric", f"observation {i}: a positive normal uncertainty is needed", i))
                continue
            if kind == "position":
                lat, lon, pid = _dec(v.get("lat_deg")), _dec(v.get("lon_deg")), v.get("point_id")
                if lat is None or lon is None or not -90 <= lat <= 90 or not pid or frame.get("datum") != "WGS84":
                    issues.append(Issue("error", "position_invalid", f"observation {i}: a WGS84 position with a point_id is needed", i))
                    continue
                if pid in sensors:
                    issues.append(Issue("error", "sensor_duplicate", f"observation {i}: {pid} has two positions", i))
                    continue
                sensors[pid] = (i, lat, lon, s)
            elif kind == "acoustic_onset":
                t = _dec(v.get("time_s"))
                if t is None or not v.get("event_id") or not v.get("sensor_id") or frame.get("time") != "media_clock":
                    issues.append(Issue("error", "onset_invalid", f"observation {i}: an onset needs event_id, sensor_id and time_s on a media clock", i))
                    continue
                if s > 10:
                    issues.append(Issue("error", "sigma_range", f"observation {i}: timing uncertainty over 10 s", i))
                    continue
                onsets.append((i, str(v["event_id"]), str(v["sensor_id"]), str(v.get("clock_id") or v["sensor_id"]), t, s))
            elif kind == "clock_offset":
                off = _dec(v.get("offset_s"))
                if off is None or not v.get("clock_a") or not v.get("clock_b") or v.get("clock_a") == v.get("clock_b"):
                    issues.append(Issue("error", "offset_invalid", f"observation {i}: an offset needs two different clocks and offset_s", i))
                    continue
                ref = None
                if v.get("ref_lat_deg") is not None:
                    rlat, rlon = _dec(v.get("ref_lat_deg")), _dec(v.get("ref_lon_deg"))
                    if rlat is None or rlon is None or not v.get("sensor_a") or not v.get("sensor_b"):
                        issues.append(Issue("error", "offset_invalid", f"observation {i}: a reference point needs ref_lat_deg, ref_lon_deg, sensor_a and sensor_b", i))
                        continue
                    ref = (rlat, rlon, str(v["sensor_a"]), str(v["sensor_b"]))
                syncs.append((i, str(v["clock_a"]), str(v["clock_b"]), off, s, ref))
            elif kind == "air_temperature":
                c = _dec(v.get("celsius"))
                if c is None or not -60 <= c <= 60 or s > 30:
                    issues.append(Issue("error", "temperature_invalid", f"observation {i}: temperature must be -60 to 60 C", i))
                    continue
                temps.append((i, c, s))
            else:
                d = _dec(v.get("delay_s"))
                if d is None or d <= 0 or not v.get("sensor_id"):
                    issues.append(Issue("error", "flash_invalid", f"observation {i}: a positive delay_s and a sensor_id are needed", i))
                    continue
                flashes.append((i, str(v.get("event_id") or ""), str(v["sensor_id"]), d, s))
        if len(temps) > 1:
            issues.append(Issue("error", "temperature_duplicate", "only one air temperature can be used"))
        if not temps:
            issues.append(Issue("warning", "temperature_assumed", "no air temperature: 15 +/- 10 C is assumed"))
        temp = (temps[0][1], temps[0][2]) if temps else DEFAULT_TEMPERATURE
        for (i, _, sid, _, _, _) in onsets:
            if sid not in sensors:
                issues.append(Issue("error", "sensor_unknown", f"observation {i}: no position for sensor {sid}", i))
        for (i, _, sid, _, _) in flashes:
            if sid not in sensors:
                issues.append(Issue("error", "sensor_unknown", f"observation {i}: no position for sensor {sid}", i))
        for (i, _, _, _, _, ref) in syncs:
            if ref and (ref[2] not in sensors or ref[3] not in sensors):
                issues.append(Issue("error", "sensor_unknown", f"observation {i}: the synchronisation names a sensor without a position", i))
        seen = set()
        for (i, e, sid, _, _, _) in onsets:
            if (e, sid) in seen:
                issues.append(Issue("error", "onset_duplicate", f"observation {i}: two onsets of event {e} at {sid}", i))
            seen.add((e, sid))
        clocks = sorted({o[3] for o in onsets} | {c for s_ in syncs for c in (s_[1], s_[2])})
        ref_clock = str(params.get("reference_clock", clocks[0] if clocks else ""))
        if clocks and ref_clock not in clocks:
            issues.append(Issue("error", "clock_unknown", f"reference_clock {ref_clock} is not used by any observation"))
        # information: each event needs onsets at three sensors (two time differences) or ranges
        heard = {}
        for (_, e, sid, _, _, _) in onsets:
            heard.setdefault(e, set()).add(sid)
        info = sum(max(0, len(v_) - 1) for v_ in heard.values()) + len(flashes)
        if info < 2:
            issues.append(Issue("error", "too_few", "at least two time differences or ranges are needed"))
        linked = self._linked(ref_clock, syncs)
        for c in clocks:
            if c not in linked:
                issues.append(Issue("warning", "clock_unlinked",
                                    f"clock {c} is not synchronised to the reference; only time differences within it are used"))
        return {"sensors": sensors, "onsets": onsets, "syncs": syncs, "flashes": flashes, "temp": temp, "eps": eps,
                "range_s": rng_s, "nuisance_s": nuis, "ref_clock": ref_clock, "clocks": clocks}, issues

    @staticmethod
    def _linked(ref, syncs) -> set:
        linked, changed = {ref}, True
        while changed:
            changed = False
            for (_, a, b, _, _, _) in syncs:
                if (a in linked) != (b in linked):
                    linked |= {a, b}
                    changed = True
        return linked

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    # ------------------------------------------------------------------ the linear Gaussian model
    def _design(self, P, frame):
        """Rows, their values and variances, the flat-parameter design A, and per-row distance terms."""
        sensors = P["sensors"]
        sid = sorted(sensors)
        s_index = {s: k for k, s in enumerate(sid)}
        xy = {s: frame.to_enu(sensors[s][1], sensors[s][2], 0.0)[:2] for s in sid}
        events = sorted({o[1] for o in P["onsets"]})
        clocks = [c for c in P["clocks"] if c != P["ref_clock"]]
        e_index = {e: k for k, e in enumerate(events)}
        c_index = {c: len(events) + k for k, c in enumerate(clocks)}
        p = len(events) + len(clocks)
        rows = []    # (y, var, A-row, terms) where terms = [(sign, sensor, point or None)]: + sign * d(point, sensor) / v
        for (_, e, s_, c, t, sd) in P["onsets"]:
            a = np.zeros(p)
            a[e_index[e]] = 1.0
            if c in c_index:
                a[c_index[c]] = -1.0
            rows.append((t, sd ** 2, a, [(1.0, s_, None)]))
        for (_, ca, cb, off, sd, ref) in P["syncs"]:
            a = np.zeros(p)
            if ca in c_index:
                a[c_index[ca]] = 1.0
            if cb in c_index:
                a[c_index[cb]] -= 1.0
            terms = []
            if ref:
                rxy = frame.to_enu(ref[0], ref[1], 0.0)[:2]
                terms = [(1.0, ref[3], rxy), (-1.0, ref[2], rxy)]
            rows.append((off, sd ** 2, a, terms))
        for (_, _, s_, d, sd) in P["flashes"]:
            rows.append((d, sd ** 2, np.zeros(p), [(1.0, s_, None)]))
        y = np.array([r[0] for r in rows])
        var = np.array([r[1] for r in rows])
        A = np.array([r[2] for r in rows]).reshape(len(rows), p)
        # Centre the broad prior of the emission times and clock offsets on their weighted least-squares
        # values (distances ignored): readings are then small residuals and the algebra stays well conditioned.
        if p:
            wA = A / np.sqrt(var)[:, None]
            theta0 = np.linalg.lstsq(wA, y / np.sqrt(var), rcond=None)[0]
            y = y - A @ theta0
        return sid, s_index, xy, y, var, A, [r[3] for r in rows]

    def _loglik(self, P, ex, ny, v, components: bool = False, cell_sd=None):
        """log-likelihood at cells (east ``ex``, north ``ny``, flattened) for sound speed ``v``."""
        sid, s_index, xy, y, var, A, terms = P["design"]
        n, p, S, N = len(y), A.shape[1], len(sid), ex.size
        q = 2 * S + 2
        mu = np.zeros((N, n))
        csd = np.zeros(N) if cell_sd is None else np.broadcast_to(np.asarray(cell_sd, dtype=float), (N,))
        U = np.zeros((N, n, q))           # derivative of the mean wrt sensor position errors, scaled by their sigmas
        for r, tr in enumerate(terms):
            for sign, s_, pt in tr:
                sx, sy = xy[s_]
                k = s_index[s_]
                ps = P["sensors"][s_][3]
                if pt is None:
                    dx, dy = sx - ex, sy - ny
                else:
                    dx, dy = np.full(N, sx - pt[0]), np.full(N, sy - pt[1])
                d = np.maximum(np.hypot(dx, dy), 1e-6)
                mu[:, r] += sign * d / v
                U[:, r, 2 * k] += sign * dx / d / v * ps
                U[:, r, 2 * k + 1] += sign * dy / d / v * ps
                if pt is None:                      # the source's place within its cell
                    U[:, r, 2 * S] -= sign * dx / d / v * csd
                    U[:, r, 2 * S + 1] -= sign * dy / d / v * csd
        G = np.concatenate([np.broadcast_to(A, (N, n, p)), U], axis=2)          # (N, n, m)
        m = p + q
        lam = np.concatenate([np.full(p, 1.0 / P["nuisance_s"] ** 2), np.ones(q)])
        w = 1.0 / var
        r = y[None, :] - mu                                                     # (N, n)
        GW = G * w[None, :, None]
        H = np.einsum("nim,nik->nmk", GW, G) + np.diag(lam)[None]
        h = np.einsum("nim,ni->nm", GW, r)
        L = np.linalg.cholesky(H)
        logdetH = 2 * np.log(np.diagonal(L, axis1=1, axis2=2)).sum(1)
        Hinv = np.linalg.inv(H)
        Hh = np.einsum("nmk,nk->nm", Hinv, h)
        base = (-0.5 * (w[None] * r ** 2).sum(1) + 0.5 * (h * Hh).sum(1) - 0.5 * logdetH
                + 0.5 * np.log(lam).sum() - 0.5 * np.log(var).sum() - 0.5 * n * LOG_2PI)
        eps = P["eps"]
        if eps <= 0:
            return base
        # leave reading i out: H_i = H - w_i g_i g_i^T and h_i = h - w_i g_i r_i (Sherman-Morrison)
        Hg = np.einsum("nmk,nik->nim", Hinv, G)                 # H^-1 g_i for every row
        gHg = np.einsum("nim,nim->ni", G, Hg)                   # g_i^T H^-1 g_i
        denom = 1.0 - w[None] * gHg                              # > 0 since H includes the prior
        hHg = np.einsum("nm,nim->ni", h, Hg)                     # h^T H^-1 g_i
        # h_i^T H_i^-1 h_i with h_i = h - w r g:  expand with the Sherman-Morrison inverse
        a_ = w[None] * r                                         # coefficient of g_i in h_i
        quad_h = (h * Hh).sum(1)[:, None]
        t1 = quad_h - 2 * a_ * hHg + a_ ** 2 * gHg               # h_i^T H^-1 h_i
        t2 = (hHg - a_ * gHg) ** 2                               # (g_i^T H^-1 h_i)^2
        quad_i = t1 + w[None] * t2 / denom
        drop = (-0.5 * ((w[None] * r ** 2).sum(1)[:, None] - w[None] * r ** 2) + 0.5 * quad_i
                - 0.5 * (logdetH[:, None] + np.log(denom)) + 0.5 * np.log(lam).sum()
                - 0.5 * (np.log(var).sum() - np.log(var))[None] - 0.5 * (n - 1) * LOG_2PI - np.log(P["range_s"]))
        comps = np.concatenate([(n * np.log1p(-eps) + base)[:, None], np.log(eps) + (n - 1) * np.log1p(-eps) + drop], axis=1)
        if components:
            return comps
        top = comps.max(1)
        return top + np.log(np.exp(comps - top[:, None]).sum(1))

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        P, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        ll = [(v[1], v[2]) for v in P["sensors"].values()]
        frame = LocalFrame(GeoPoint(float(np.mean([a for a, _ in ll])), float(np.mean([b for _, b in ll]))))
        P["design"] = self._design(P, frame)
        e, n_, _ = frame.to_enu(np.ravel(lat), np.ravel(lon), 0.0)
        e, n_ = np.asarray(e, dtype=float), np.asarray(n_, dtype=float)
        side = np.ravel(np.broadcast_to(grid.size_m if hasattr(grid, "size_m") else grid.step_m, np.shape(lat)))
        cell_sd = side / np.sqrt(12.0)
        t_mean, t_sd = P["temp"]
        acc = np.full(e.size, -np.inf)
        for z, lw in zip(GH_NODES, GH_LOGW):
            v = float(sound_speed(t_mean + t_sd * z))
            for lo in range(0, e.size, 4096):                     # bounded memory
                sl = slice(lo, lo + 4096)
                acc[sl] = np.logaddexp(acc[sl], lw + self._loglik(P, e[sl], n_[sl], v, cell_sd=cell_sd[sl]))
        params_out = {"outlier_probability": decimal_str(P["eps"], 9), "outlier_range_s": decimal_str(P["range_s"], 6),
                      "reference_clock": P["ref_clock"], "temperature_c": decimal_str(t_mean, 3), "temperature_sigma_c": decimal_str(t_sd, 3),
                      "readings": len(P["design"][3]), "cell_average": "linearised", "sound_speed": "331.3*sqrt(1+T/273.15)", "temperature_nodes": len(GH_NODES)}
        return LogLikelihoodField(grid, acc.reshape(np.shape(lat)), self.name, self.version, params_out)

    def outlier_weights(self, point: GeoPoint, observations: list[dict], params: dict) -> list[dict]:
        """At one place, the probability that each timing reading is the gross one (and that none is),
        with the temperature integrated out: which reading the analysis has set aside."""
        P, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        if P["eps"] <= 0:
            return []
        ll = [(v[1], v[2]) for v in P["sensors"].values()]
        frame = LocalFrame(GeoPoint(float(np.mean([a for a, _ in ll])), float(np.mean([b for _, b in ll]))))
        P["design"] = self._design(P, frame)
        e, n_, _ = frame.to_enu(point.lat_deg, point.lon_deg, 0.0)
        t_mean, t_sd = P["temp"]
        acc = None
        for z, lw in zip(GH_NODES, GH_LOGW):
            c = lw + self._loglik(P, np.atleast_1d(float(e)), np.atleast_1d(float(n_)), float(sound_speed(t_mean + t_sd * z)), True)[0]
            acc = c if acc is None else np.logaddexp(acc, c)
        w = np.exp(acc - acc.max())
        w /= w.sum()
        index = [o[0] for o in P["onsets"]] + [o[0] for o in P["syncs"]] + [o[0] for o in P["flashes"]]
        return [{"observation": None, "probability": decimal_str(float(w[0]), 6)}] + \
               [{"observation": i, "probability": decimal_str(float(x), 6)} for i, x in zip(index, w[1:])]

    # ------------------------------------------------------------------ simulation
    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Arrival times and synchronisation readings from a known source.

        ``truth``: ``unknown`` ({lat_deg, lon_deg}), ``sensors`` ([{sensor_id, lat_deg, lon_deg}], the true
        positions), ``events`` (count), ``temperature_c``, optional ``sync_reference`` ({lat_deg, lon_deg},
        a known common sound used to synchronise) and ``flash_sensors`` (sensor ids that also see the flash).
        ``noise``: ``position_sigma_m``, ``onset_sigma_s``, ``sync_sigma_s``, ``temperature_sigma_c``,
        ``flash_sigma_s``, ``outlier_probability`` (at most one gross reading, uniform over
        ``outlier_range_s``), and ``sync_error_s`` (added to one synchronisation reading, beyond its stated
        uncertainty: an injected error).
        """
        src = GeoPoint.from_record(truth["unknown"])
        sensors = truth["sensors"]
        frame = LocalFrame(src)
        f = lambda k: float(Decimal(str(noise.get(k, "0"))))                # noqa: E731
        ps, so, ss, ts, fs = (f("position_sigma_m"), f("onset_sigma_s"), f("sync_sigma_s"), f("temperature_sigma_c"), f("flash_sigma_s"))
        eps, rng_s = f("outlier_probability"), float(Decimal(str(noise.get("outlier_range_s", "60"))))
        T = float(Decimal(str(truth["temperature_c"])))
        v = float(sound_speed(T))
        xy = {s["sensor_id"]: frame.to_enu(float(s["lat_deg"]), float(s["lon_deg"]), 0.0)[:2] for s in sensors}
        dist = {k: float(np.hypot(*xy[k])) for k in xy}
        clock = {s["sensor_id"]: float(rng.uniform(-30, 30)) for s in sensors}                # o: reference minus local
        ids = [s["sensor_id"] for s in sensors]
        clock[ids[0]] = 0.0
        out = []
        for s in sensors:
            lat, lon, _ = frame.to_geodetic(*(np.array(xy[s["sensor_id"]]) + rng.normal(0, ps, 2)), 0.0) if ps > 0 else (float(s["lat_deg"]), float(s["lon_deg"]), 0)
            out.append({"kind": "position", "value": {"point_id": s["sensor_id"], "lat_deg": decimal_str(float(lat), 9), "lon_deg": decimal_str(float(lon), 9)},
                        "units": "metre", "uncertainty": {"type": "normal", "sigma": decimal_str(max(ps, 0.01), 3)},
                        "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}})
        out.append({"kind": "air_temperature", "value": {"celsius": decimal_str(T + rng.normal(0, ts), 3)}, "units": "celsius",
                    "uncertainty": {"type": "normal", "sigma": decimal_str(ts, 3)},
                    "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}})
        timing = []
        for k in range(int(truth["events"])):
            t0 = 1000.0 + 37.0 * k + float(rng.uniform(0, 5))
            for s_ in ids:
                timing.append(("onset", {"event_id": f"E{k + 1}", "sensor_id": s_, "clock_id": s_,
                                         "time": t0 + dist[s_] / v - clock[s_]}, so))
            for s_ in truth.get("flash_sensors") or []:
                timing.append(("flash", {"event_id": f"E{k + 1}", "sensor_id": s_, "time": dist[s_] / v}, fs))
        ref = truth.get("sync_reference")
        if ref:
            rxy = frame.to_enu(float(ref["lat_deg"]), float(ref["lon_deg"]), 0.0)[:2]
            dref = {k: float(np.hypot(xy[k][0] - rxy[0], xy[k][1] - rxy[1])) for k in ids}
        for s_ in ids[1:]:
            val = clock[ids[0]] - clock[s_] + ((dref[s_] - dref[ids[0]]) / v if ref else 0.0)
            timing.append(("sync", {"clock_a": ids[0], "clock_b": s_, "time": val,
                                    **({"sensor_a": ids[0], "sensor_b": s_, "ref_lat_deg": str(ref["lat_deg"]), "ref_lon_deg": str(ref["lon_deg"])} if ref else {})}, ss))
        # noise, then at most one gross reading, then any injected synchronisation error
        gross = None
        if eps > 0:
            hits = np.nonzero(rng.random(len(timing)) < eps)[0]
            while len(hits) > 1:                                    # the model allows at most one: redraw
                hits = np.nonzero(rng.random(len(timing)) < eps)[0]
            gross = int(hits[0]) if len(hits) else None
        sync_rows = [k for k, t in enumerate(timing) if t[0] == "sync"]
        inject = sync_rows[int(rng.integers(len(sync_rows)))] if f("sync_error_s") and sync_rows else None
        for k, (kind, val, sd) in enumerate(timing):
            t = val.pop("time") + rng.normal(0, sd)
            if k == gross:
                t += float(rng.uniform(-rng_s / 2, rng_s / 2))
            if k == inject:
                t += f("sync_error_s")
            unc = {"type": "normal", "sigma": decimal_str(sd, 6)}
            if kind == "onset":
                out.append({"kind": "acoustic_onset", "value": {**val, "time_s": decimal_str(t, 6)}, "units": "second", "uncertainty": unc,
                            "reference_frame": {"angle": "not_applicable", "time": "media_clock", "datum": "not_applicable"}})
            elif kind == "flash":
                out.append({"kind": "flash_to_bang", "value": {**val, "delay_s": decimal_str(max(t, 1e-4), 6)}, "units": "second", "uncertainty": unc,
                            "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}})
            else:
                out.append({"kind": "clock_offset", "value": {**val, "offset_s": decimal_str(t, 6)}, "units": "second", "uncertainty": unc,
                            "reference_frame": {"angle": "not_applicable", "time": "media_clock", "datum": "WGS84" if ref else "not_applicable"}})
        return out
