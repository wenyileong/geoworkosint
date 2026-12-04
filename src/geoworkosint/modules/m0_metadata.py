"""M0 Metadata: a position read from embedded or platform metadata, which may have been forged.

A promoted metadata position is either genuine (the true location plus measurement error, an isotropic
normal of stated standard deviation in metres) or tampered (anywhere in the analysis region, uniformly).
The investigator states the tamper probability when promoting the assertion; the likelihood is the
mixture of the two. A forged GPS tag therefore cannot pin the answer: its weight is bounded by the stated
probability, and diagnostics show how much the result depends on it.

Frames: positions are WGS84 degrees; distances are geodesic metres; the normal is applied to the
geodesic distance (adequate while the standard deviation is small against the Earth's radius, which the
input check enforces at 50 km).

Observation (record parts): ``kind`` = ``promoted_metadata``; ``value`` = {``lat_deg``, ``lon_deg``} and
optionally ``assertion_id``; ``units`` = ``metre`` (of the uncertainty); ``uncertainty`` normal;
``tamper_probability`` a decimal string in (0, 1). Parameter ``tamper_region_area_m2`` (decimal string)
fixes the area over which a forgery is spread; by default the area of the grid's region.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str, inverse_many
from ..geo.frames import FrameError
from .base import InputError, Issue, LogLikelihoodField

MAX_SIGMA_M = 50_000.0


def _dec(value) -> float | None:
    try:
        d = Decimal(value)
        return float(d) if d.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


class MetadataModule:
    name = "M0_metadata"
    version = "1.0.0"
    method_card = "compliance/method_cards/m0-metadata.md"

    def parse(self, observations: list[dict], params: dict) -> tuple[list[tuple], list[Issue]]:
        issues: list[Issue] = []
        out = []
        for i, ob in enumerate(observations):
            if ob.get("kind") != "promoted_metadata":
                issues.append(Issue("error", "kind_unsupported", f"observation {i}: M0 reads promoted metadata only", i))
                continue
            if (ob.get("reference_frame") or {}).get("datum") != "WGS84":
                issues.append(Issue("error", "datum_unsupported", f"observation {i}: position is not on WGS84", i))
                continue
            if ob.get("units") != "metre":
                issues.append(Issue("error", "units_unexpected", f"observation {i}: the uncertainty must be in metres", i))
                continue
            v = ob.get("value") or {}
            lat, lon = _dec(v.get("lat_deg")), _dec(v.get("lon_deg"))
            unc = ob.get("uncertainty") or {}
            sigma = _dec(unc.get("sigma")) if unc.get("type") == "normal" else None
            tau = _dec(ob.get("tamper_probability")) if ob.get("tamper_probability") is not None else None
            if lat is None or lon is None:
                issues.append(Issue("error", "not_a_number", f"observation {i}: position is not a number", i))
                continue
            try:
                GeoPoint(lat, lon)
            except FrameError as exc:
                issues.append(Issue("error", "position_invalid", f"observation {i}: {exc}", i))
                continue
            if sigma is None or not 0 < sigma <= MAX_SIGMA_M:
                issues.append(Issue("error", "sigma_range_m", f"observation {i}: a normal uncertainty above 0 and at most {MAX_SIGMA_M:g} m is needed", i))
                continue
            if tau is None:
                issues.append(Issue("error", "tamper_missing", f"observation {i}: promoted metadata must state a tamper probability", i))
                continue
            if not 0 < tau < 1:
                issues.append(Issue("error", "tamper_range", f"observation {i}: the tamper probability must be above 0 and below 1", i))
                continue
            if tau < 0.01:
                issues.append(Issue("warning", "tamper_low", f"observation {i}: a tamper probability below 1 per cent lets this tag dominate", i))
            out.append((i, lat, lon, sigma, tau))
        if not observations:
            issues.append(Issue("error", "too_few", "no promoted metadata given"))
        area = params.get("tamper_region_area_m2")
        if area is not None and not ((_dec(area) or 0) > 0):
            issues.append(Issue("error", "area_invalid", "tamper_region_area_m2 must be a positive number"))
        return out, issues

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]:
        return self.parse(observations, params)[1]

    def likelihood(self, grid, observations: list[dict], params: dict) -> LogLikelihoodField:
        parsed, issues = self.parse(observations, params)
        if any(i.level == "error" for i in issues):
            raise InputError(issues)
        if params.get("tamper_region_area_m2") is not None:
            area = float(Decimal(params["tamper_region_area_m2"]))
        elif hasattr(grid, "total_area_m2"):
            area = float(grid.total_area_m2)
        else:
            area = float(np.prod(grid.shape)) * float(grid.cell_area_m2)
        lat, lon = grid.latlon()
        values = np.zeros(grid.shape)
        for _, plat, plon, sigma, tau in parsed:
            _, d = inverse_many(plat, plon, lat, lon)
            log_genuine = -0.5 * (d / sigma) ** 2 - np.log(2 * np.pi * sigma * sigma)
            values = values + np.logaddexp(np.log1p(-tau) + log_genuine, np.log(tau / area))
        return LogLikelihoodField(grid, values, self.name, self.version, {"tamper_region_area_m2": decimal_str(area, 0)})

    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]:
        """A metadata position: genuine (truth plus normal error) or, with the tamper probability, forged
        (uniform over the square ``region``: {lat_deg, lon_deg, half_width_m}).

        ``truth``: ``unknown`` and ``region``. ``noise``: ``sigma_m`` and ``tamper_probability`` (strings);
        ``force`` = ``genuine`` or ``tampered`` overrides the draw (for tests).
        """
        unknown = GeoPoint.from_record(truth["unknown"])
        sigma = float(Decimal(noise["sigma_m"]))
        tau = float(Decimal(noise["tamper_probability"]))
        reg = truth["region"]
        centre = GeoPoint(float(Decimal(reg["lat_deg"])), float(Decimal(reg["lon_deg"])))
        half = float(Decimal(reg["half_width_m"]))
        frame = LocalFrame(centre)
        tampered = noise.get("force") == "tampered" or (noise.get("force") != "genuine" and rng.random() < tau)
        if tampered:
            e, n = rng.uniform(-half, half, 2)
        else:
            e0, n0, _ = frame.to_enu(unknown.lat_deg, unknown.lon_deg)
            e, n = float(e0) + rng.normal(0, sigma), float(n0) + rng.normal(0, sigma)
        la, lo, _ = frame.to_geodetic(e, n, 0.0)
        p = GeoPoint(float(la), float(lo))
        return [{
            "kind": "promoted_metadata",
            "value": {"lat_deg": p.to_record()["lat_deg"], "lon_deg": p.to_record()["lon_deg"], "assertion_id": "gps_position"},
            "units": "metre",
            "uncertainty": {"type": "normal", "sigma": decimal_str(sigma, 3)},
            "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"},
            "tamper_probability": decimal_str(tau, 6),
        }]
