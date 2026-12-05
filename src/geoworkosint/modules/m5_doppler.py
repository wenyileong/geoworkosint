"""M5 Doppler: locating a ground transmitter from the frequencies a satellite receives (Doppler), and from
frequency differences between two satellites receiving the same signal (FDOA).

Observations (record parts; numbers are decimal strings):

* ``orbital_elements``: ``value`` = {``satellite_id``, ``line1``, ``line2``} (a two-line element set);
  normal uncertainty in seconds = the along-track error of the propagated orbit expressed as a timing error
  (one second is about 7 km for a low orbit). One per satellite.
* ``frequency``: ``value`` = {``satellite_id``, ``unix_s``, ``frequency_hz``}, the frequency of the
  transmitter's carrier as received on the satellite at a UTC instant; normal uncertainty in hertz.
* ``frequency_difference``: ``value`` = {``satellite_a``, ``satellite_b``, ``unix_s``, ``difference_hz``}
  (a minus b, the same signal received at the same instant); normal uncertainty in hertz.

Parameters: ``nominal_frequency_hz`` (required), ``emitter_height_m`` (above the ellipsoid, default 0),
``offset_sigma_hz`` (prior width of the transmitter's oscillator offset, default 10 000),
``drift_sigma_hz_per_s`` (prior width of a linear oscillator drift; 0, the default, means no drift),
``outlier_probability`` and ``outlier_range_hz`` (at most one gross reading, uniform over that range).

Model. Satellite states come from SGP4 through Skyfield in ITRS (``geo.orbit``). A received frequency is
``f0 + d + b (t - tm) - (f0 / c) rr(x, t + tau)`` where ``d`` is the oscillator offset, ``b`` its drift,
``tm`` the mean time of the readings, ``rr`` the range rate between the transmitter at ``x`` and the
satellite and ``tau`` the satellite's along-track timing error. A frequency difference is
``-(f0 / c) (rr_a - rr_b)``, in which the oscillator cancels. The timing errors enter to first order
through the range acceleration (from Skyfield states half a second either side); with the offset, the
drift and the transmitter's place within its cell (as for M4, the cell's average likelihood) they are
normal nuisances, integrated out exactly at every cell (``_gaussian.marginal_loglik``).

Neglected, with their size at 400 MHz for a low orbit: light travel time (under 0.1 Hz); the product of the
offset and the Doppler shift (about 0.05 Hz for a 2 kHz offset); relativistic shifts (a few tenths of a
hertz, nearly constant over a pass, so largely absorbed by the offset). Ionospheric and tropospheric
effects, multipath and receiver errors must be covered by the stated uncertainty.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str
from ..geo.orbit import C_M_S, OrbitError, ecef, itrs_states, range_rate, satellite
from ._gaussian import marginal_loglik
from .base import InputError, Issue, LogLikelihoodField

MAX_READINGS = 5000


def _dec(v):
    try:
        d = Decimal(str(v))
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _sigma(ob):
    unc = ob.get("uncertainty") or {}
    s = _dec(unc.get("sigma")) if unc.get("type") == "normal" else None
    return s if s is not None and s > 0 else None


class DopplerModule:
    name = "M5_doppler"
    version = "1.0.0"
    method_card = "compliance/method_cards/m5-doppler.md"

    def parse(self, observations: list[dict], params: dict):
        issues: list[Issue] = []

        def num(key, default, lo, hi, required=False):
            if key not in params:
                if required:
                    issues.append(Issue("error", "param_missing", f"{key} is needed"))
                return default
            v = _dec(params[key])
            if v is None or not lo <= v <= hi:
                issues.append(Issue("error", "param_range", f"{key} must be between {lo} and {hi}"))
                return default
            return v
        f0 = num("nominal_frequency_hz", 1.0, 1e3, 1e12, required=True)
        P = {"f0": f0, "h": num("emitter_height_m", 0.0, -500, 9000), "off_sd": num("offset_sigma_hz", 1e4, 0.001, 1e8),
             "drift_sd": num("drift_sigma_hz_per_s", 0.0, 0.0, 1e4), "eps": num("outlier_probability", 0.0, 0.0, 0.5),
             "range": num("outlier_range_hz", 1e5, 1.0, 1e9)}
        sats, freqs, diffs = {}, [], []
        for i, ob in enumerate(observations):
            kind, v = ob.get("kind"), ob.get("value") or {}
            s = _sigma(ob)
            if kind not in ("orbital_elements", "frequency", "frequency_difference"):
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M5 does not read {kind!r}", i))
                continue
            if s is None:
                issues.append(Issue("error", "uncertainty_not_numeric", f"observation {i}: a positive normal uncertainty is needed", i))
                continue
            if (ob.get("reference_frame") or {}).get("time") != "utc":
                issues.append(Issue("error", "time_frame", f"observation {i}: times must be UTC", i))
                continue
            if kind == "orbital_elements":
                sid = v.get("satellite_id")
                if not sid:
                    issues.append(Issue("error", "elements_invalid", f"observation {i}: a satellite_id is needed", i))
                    continue
                if sid in sats:
                    issues.append(Issue("error", "elements_duplicate", f"observation {i}: two sets of elements for {sid}", i))
                    continue
                try:
                    sats[str(sid)] = (i, satellite(str(v.get("line1", "")), str(v.get("line2", ""))), s)
                except OrbitError as exc:
                    issues.append(Issue("error", exc.code, f"observation {i}: {exc}", i))
                continue
            t = _dec(v.get("unix_s"))
            if t is None:
                issues.append(Issue("error", "not_a_number", f"observation {i}: unix_s is not a number", i))
                continue
            if kind == "frequency":
                f = _dec(v.get("frequency_hz"))
                if f is None or f <= 0 or not v.get("satellite_id"):
                    issues.append(Issue("error", "frequency_invalid", f"observation {i}: a positive frequency_hz and a satellite_id are needed", i))
                    continue
                freqs.append((i, str(v["satellite_id"]), t, f - f0, s))
            else:
                dfr = _dec(v.get("difference_hz"))
                a, b = v.get("satellite_a"), v.get("satellite_b")
                if dfr is None or not a or not b or a == b:
                    issues.append(Issue("error", "frequency_invalid", f"observation {i}: two different satellites and difference_hz are needed", i))
                    continue
                diffs.append((i, str(a), str(b), t, dfr, s))
        named = {r[1] for r in freqs} | {x for r in diffs for x in (r[1], r[2])}
        for sid in sorted(named - set(sats)):
            issues.append(Issue("error", "elements_missing", f"no orbital elements for satellite {sid}"))
        for sid in sorted(set(sats) - named):
            issues.append(Issue("warning", "satellite_unused", f"elements for {sid} are not used by any reading"))
        if len(freqs) + len(diffs) > MAX_READINGS:
            issues.append(Issue("error", "too_many", f"at most {MAX_READINGS} readings"))
        free = 1 + (1 if P["drift_sd"] > 0 else 0) if freqs else 0
        if len(freqs) + len(diffs) - free < 2:
            issues.append(Issue("error", "too_few", "at least two readings beyond the oscillator's unknowns are needed"))
        if freqs and len(freqs) < 5:
            issues.append(Issue("warning", "short_series", "fewer than five frequencies: the offset is poorly separated from the place"))
        P.update({"sats": sats, "freqs": freqs, "diffs": diffs})
        return P, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    # ------------------------------------------------------------------ states at the reading times
    def _states(self, P):
        """For each satellite: states at its reading times and half a second either side."""
        need: dict[str, list[float]] = {}
        for (_, sid, t, _, _) in P["freqs"]:
            need.setdefault(sid, []).append(t)
        for (_, a, b, t, _, _) in P["diffs"]:
            need.setdefault(a, []).append(t)
            need.setdefault(b, []).append(t)
        out = {}
        for sid, ts in need.items():
            u = np.unique(np.asarray(ts))
            sat = P["sats"][sid][1]
            p0, v0 = itrs_states(sat, u)
            pm, vm = itrs_states(sat, u - 0.5)
            pp, vp = itrs_states(sat, u + 0.5)
            out[sid] = (u, (p0, v0), (pm, vm), (pp, vp))
        return out

    def _rates(self, states, sid, t, ground):
        """Range rate and range acceleration (finite difference over one second) at time t, per ground place."""
        u, s0, sm, sp = states[sid]
        k = int(np.searchsorted(u, t))
        sl = slice(k, k + 1)
        _, rr = range_rate(s0[0][:, sl], s0[1][:, sl], ground)
        _, rm = range_rate(sm[0][:, sl], sm[1][:, sl], ground)
        _, rp = range_rate(sp[0][:, sl], sp[1][:, sl], ground)
        return rr[:, 0], (rp - rm)[:, 0]

    def _loglik(self, P, lat, lon, cell_sd, states):
        f0, k_ = P["f0"], P["f0"] / C_M_S
        frame = LocalFrame(GeoPoint(float(np.mean(lat)), float(np.mean(lon))))
        e, n, _ = frame.to_enu(lat, lon, 0.0)
        ground = ecef(lat, lon, P["h"])
        la_e, lo_e, _ = frame.to_geodetic(np.asarray(e) + 5.0, np.asarray(n), 0.0)
        la_n, lo_n, _ = frame.to_geodetic(np.asarray(e), np.asarray(n) + 5.0, 0.0)
        g_e, g_n = ecef(la_e, lo_e, P["h"]), ecef(la_n, lo_n, P["h"])
        sids = sorted({r[1] for r in P["freqs"]} | {x for r in P["diffs"] for x in (r[1], r[2])})
        s_index = {s: k for k, s in enumerate(sids)}
        N, S = lat.size, len(sids)
        rows_y, rows_var, mu, cols = [], [], [], []
        drift = P["drift_sd"] > 0
        tm = float(np.mean([r[2] for r in P["freqs"]])) if P["freqs"] else 0.0
        p = (1 + (1 if drift else 0)) if P["freqs"] else 0
        m = p + S + 2
        G_rows = []
        for (_, sid, t, y, sd) in P["freqs"]:
            rr, ra = self._rates(states, sid, t, ground)
            re, _ = self._rates(states, sid, t, g_e)
            rn, _ = self._rates(states, sid, t, g_n)
            g = np.zeros((N, m))
            g[:, 0] = P["off_sd"]
            if drift:
                g[:, 1] = P["drift_sd"] * (t - tm)
            g[:, p + s_index[sid]] = -k_ * ra * P["sats"][sid][2]
            g[:, p + S] = -k_ * (re - rr) / 5.0 * cell_sd
            g[:, p + S + 1] = -k_ * (rn - rr) / 5.0 * cell_sd
            rows_y.append(y); rows_var.append(sd ** 2); mu.append(-k_ * rr); G_rows.append(g)
        for (_, a, b, t, y, sd) in P["diffs"]:
            ra_, aa = self._rates(states, a, t, ground)
            rb_, ab = self._rates(states, b, t, ground)
            rea, _ = self._rates(states, a, t, g_e)
            reb, _ = self._rates(states, b, t, g_e)
            rna, _ = self._rates(states, a, t, g_n)
            rnb, _ = self._rates(states, b, t, g_n)
            g = np.zeros((N, m))
            g[:, p + s_index[a]] = -k_ * aa * P["sats"][a][2]
            g[:, p + s_index[b]] += k_ * ab * P["sats"][b][2]
            g[:, p + S] = -k_ * ((rea - ra_) - (reb - rb_)) / 5.0 * cell_sd
            g[:, p + S + 1] = -k_ * ((rna - ra_) - (rnb - rb_)) / 5.0 * cell_sd
            rows_y.append(y); rows_var.append(sd ** 2); mu.append(-k_ * (ra_ - rb_)); G_rows.append(g)
        r = np.asarray(rows_y)[None, :] - np.stack(mu, axis=1)
        G = np.stack(G_rows, axis=1)
        return marginal_loglik(r, np.asarray(rows_var), G, np.ones(m), P["eps"], P["range"])

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        P, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        lat, lon = grid.latlon()
        la, lo = np.ravel(lat), np.ravel(lon)
        side = np.ravel(np.broadcast_to(grid.size_m if hasattr(grid, "size_m") else grid.step_m, np.shape(lat)))
        states = self._states(P)
        out = np.empty(la.size)
        for s in range(0, la.size, 2048):
            sl = slice(s, s + 2048)
            out[sl] = self._loglik(P, la[sl], lo[sl], side[sl] / np.sqrt(12.0), states)
        rec = {"nominal_frequency_hz": decimal_str(P["f0"], 6), "emitter_height_m": decimal_str(P["h"], 3),
               "offset_sigma_hz": decimal_str(P["off_sd"], 6), "drift_sigma_hz_per_s": decimal_str(P["drift_sd"], 9),
               "outlier_probability": decimal_str(P["eps"], 9), "readings": len(P["freqs"]) + len(P["diffs"]),
               "satellites": sorted(P["sats"]), "propagator": "SGP4 via Skyfield (ITRS)", "cell_average": "linearised"}
        return LogLikelihoodField(grid, out.reshape(np.shape(lat)), self.name, self.version, rec)

    # ------------------------------------------------------------------ simulation
    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """Received frequencies (and optionally frequency differences) from a known transmitter.

        ``truth``: ``unknown`` ({lat_deg, lon_deg}), ``satellites`` ([{satellite_id, line1, line2,
        timing_error_s}], the elements as published and the true along-track error), ``times`` ({satellite_id:
        [unix_s]}), ``nominal_frequency_hz``, ``offset_hz``, ``drift_hz_per_s``, optional ``fdoa_times``
        ([unix_s], both of the first two satellites) and ``emitter_height_m``. ``noise``: ``frequency_sigma_hz``,
        ``timing_sigma_s`` (stated along-track error), ``fdoa_sigma_hz``, ``outlier_probability`` (at most one
        gross reading, uniform over ``outlier_range_hz``).
        """
        f0 = float(Decimal(str(truth["nominal_frequency_hz"])))
        k_ = f0 / C_M_S
        x = GeoPoint.from_record(truth["unknown"])
        g = ecef(np.array([x.lat_deg]), np.array([x.lon_deg]), float(truth.get("emitter_height_m", 0)))
        f = lambda key, d="0": float(Decimal(str(noise.get(key, d))))       # noqa: E731
        off, drift = float(truth["offset_hz"]), float(truth.get("drift_hz_per_s", 0))
        all_t = [float(Decimal(str(t))) for ts in truth["times"].values() for t in ts]
        tm = float(np.mean(all_t))
        sats = {s["satellite_id"]: s for s in truth["satellites"]}

        def rr(sid, t):
            sat = satellite(sats[sid]["line1"], sats[sid]["line2"])
            p, v = itrs_states(sat, np.atleast_1d(t) + float(sats[sid]["timing_error_s"]))
            return range_rate(p, v, g)[1][0]
        out = []
        for sid, s in sats.items():
            out.append({"kind": "orbital_elements", "value": {"satellite_id": sid, "line1": s["line1"], "line2": s["line2"]}, "units": "second",
                        "uncertainty": {"type": "normal", "sigma": decimal_str(max(f("timing_sigma_s"), 1e-3), 6)},
                        "reference_frame": {"angle": "not_applicable", "time": "utc", "datum": "WGS84"}})
        rows = []
        for sid, ts in truth["times"].items():
            ts = np.asarray([float(Decimal(str(t))) for t in ts])
            vals = f0 + off + drift * (ts - tm) - k_ * rr(sid, ts)
            rows += [("f", sid, t, v_, f("frequency_sigma_hz")) for t, v_ in zip(ts, vals)]
        ids = list(sats)
        for t in truth.get("fdoa_times") or []:
            t = float(Decimal(str(t)))
            v_ = float(-k_ * (rr(ids[0], t)[0] - rr(ids[1], t)[0]))
            rows.append(("d", (ids[0], ids[1]), float(t), v_, f("fdoa_sigma_hz")))
        eps = f("outlier_probability")
        gross = None
        if eps > 0:
            hits = np.nonzero(rng.random(len(rows)) < eps)[0]
            while len(hits) > 1:
                hits = np.nonzero(rng.random(len(rows)) < eps)[0]
            gross = int(hits[0]) if len(hits) else None
        rng_hz = f("outlier_range_hz", "100000")
        for k, (kind, sid, t, v_, sd) in enumerate(rows):
            v_ = float(np.ravel(v_)[0]) + rng.normal(0, sd)
            if k == gross:
                v_ += float(rng.uniform(-rng_hz / 2, rng_hz / 2))
            unc = {"type": "normal", "sigma": decimal_str(sd, 6)}
            frame = {"angle": "not_applicable", "time": "utc", "datum": "WGS84"}
            if kind == "f":
                out.append({"kind": "frequency", "value": {"satellite_id": sid, "unix_s": decimal_str(t, 3), "frequency_hz": decimal_str(v_, 4)},
                            "units": "hertz", "uncertainty": unc, "reference_frame": frame})
            else:
                out.append({"kind": "frequency_difference", "value": {"satellite_a": sid[0], "satellite_b": sid[1], "unix_s": decimal_str(t, 3),
                                                                      "difference_hz": decimal_str(v_, 4)},
                            "units": "hertz", "uncertainty": unc, "reference_frame": frame})
        return out
