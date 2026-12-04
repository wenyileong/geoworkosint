"""Consistency checks across metadata assertions about one evidence object.

Checks raise *flags* for a person to review; they never decide what is true.
Each flag names the assertions it is about, so a reviewer can trace it back to
the raw tags and the tools that produced them.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import strict_loads

from .. import __version__
from ..case import Case

REPORT_SCHEMA = "geoworkosint.consistency-report/1"
COORD_TOLERANCE = Decimal("0.0001")      # about 11 m of latitude: rounding, not disagreement
DURATION_TOLERANCE = Decimal("0.1")       # seconds
GPS_CLOCK_TOLERANCE = timedelta(minutes=2)
EARLIEST_PLAUSIBLE = datetime(1990, 1, 1, tzinfo=timezone.utc)

DECIMAL_KEYS = {"capture.gps.latitude", "capture.gps.longitude", "capture.gps.altitude", "capture.heading",
                "media.duration_s", "media.frame_rate", "lens.focal_length_mm", "lens.focal_length_35mm_mm",
                "media.rotation_deg"}
TIME_KEYS = {"capture.datetime", "media.encoded_datetime", "capture.gps.datetime", "document.created",
             "document.modified", "platform.upload_datetime"}


def _parse(a: dict[str, Any]) -> tuple[datetime, bool] | None:
    """(timestamp, is_absolute). Local times without offset are returned naive (not absolute)."""
    v = a.get("value")
    if not isinstance(v, str):
        return None
    t = v.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(t)
    except ValueError:
        return None
    return dt, dt.tzinfo is not None


def _flag(code: str, severity: str, key: str, assertions: list[dict[str, Any]], detail: str) -> dict[str, Any]:
    return {"code": code, "severity": severity, "canonical_key": key,
            "assertion_ids": sorted(a["id"] for a in assertions), "detail": detail}


def cross_check(assertions: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    flags: list[dict[str, Any]] = []
    by_key: dict[str, list[dict[str, Any]]] = {}
    for a in assertions:
        if a.get("value") is not None:
            by_key.setdefault(a["canonical_key"], []).append(a)

    # 1. Same key, different values from different sources.
    for key, group in sorted(by_key.items()):
        if len(group) < 2:
            continue
        if key in DECIMAL_KEYS:
            vals = [Decimal(a["value"]) for a in group]
            spread = max(vals) - min(vals)
            tol = DURATION_TOLERANCE if key == "media.duration_s" else COORD_TOLERANCE
            if spread == 0:
                continue
            if spread <= tol:
                flags.append(_flag("minor_disagreement", "info", key, group, f"values differ by {spread} (within rounding tolerance {tol})"))
            else:
                flags.append(_flag("conflict", "warning", key, group, f"values differ by {spread}"))
        elif key in TIME_KEYS:
            parsed = [(a, _parse(a)) for a in group]
            parsed = [(a, p) for a, p in parsed if p]
            absolute = [(a, p[0]) for a, p in parsed if p[1]]
            naive = [(a, p[0]) for a, p in parsed if not p[1]]
            if len({t for _, t in absolute}) > 1:
                spread = max(t for _, t in absolute) - min(t for _, t in absolute)
                flags.append(_flag("conflict", "warning", key, [a for a, _ in absolute], f"absolute times differ by {spread}"))
            if len({t for _, t in naive}) > 1:
                spread = max(t for _, t in naive) - min(t for _, t in naive)
                flags.append(_flag("conflict", "warning", key, [a for a, _ in naive], f"local times differ by {spread}"))
            for a, local in naive:
                for b, abs_t in absolute:
                    wall = abs_t.replace(tzinfo=None)                                  # its own local clock
                    utc_wall = abs_t.astimezone(timezone.utc).replace(tzinfo=None)    # the same instant in UTC
                    if local in (wall, utc_wall):
                        continue
                    d = local - utc_wall
                    if abs(d) <= timedelta(hours=14) and d.total_seconds() % 900 == 0:
                        flags.append(_flag("timezone_offset_mismatch", "info", key, [a, b],
                                           f"local time and absolute time differ by {d.total_seconds() / 3600:+g} h from UTC: "
                                           "probably a time-zone difference, not a different moment"))
                    else:
                        flags.append(_flag("conflict", "warning", key, [a, b], f"times differ by {d} from UTC"))
        elif key == "capture.gps.location_iso6709":
            from .base import parse_iso6709

            positions = {parse_iso6709(str(a["value"]))[:2] if parse_iso6709(str(a["value"])) else str(a["value"]) for a in group}
            if len(positions) > 1:
                lats = [Decimal(p[0]) for p in positions if isinstance(p, tuple)]
                lons = [Decimal(p[1]) for p in positions if isinstance(p, tuple)]
                if len(lats) == len(positions) and max(lats) - min(lats) <= COORD_TOLERANCE and max(lons) - min(lons) <= COORD_TOLERANCE:
                    flags.append(_flag("minor_disagreement", "info", key, group, "the same position written with different precision"))
                else:
                    flags.append(_flag("conflict", "warning", key, group, f"{len(positions)} different positions"))
        else:
            norm = {str(a["value"]).strip().casefold() for a in group}
            if len(norm) > 1:
                flags.append(_flag("conflict", "warning", key, group, f"{len(norm)} different values"))

    # 2. GPS clock against the camera clock, when both are absolute.
    gps = [(a, _parse(a)) for a in by_key.get("capture.gps.datetime", [])]
    cap = [(a, _parse(a)) for a in by_key.get("capture.datetime", [])]
    for g, gp in gps:
        for c, cp in cap:
            if gp and cp and gp[1] and cp[1] and abs(gp[0] - cp[0]) > GPS_CLOCK_TOLERANCE:
                flags.append(_flag("gps_time_mismatch", "warning", "capture.datetime", [g, c],
                                   f"GPS time and camera time differ by {abs(gp[0] - cp[0])}"))

    # 3. Implausible dates, and capture after upload.
    for key in TIME_KEYS:
        for a in by_key.get(key, []):
            p = _parse(a)
            if p and p[1] and (p[0] > now + timedelta(days=1) or p[0] < EARLIEST_PLAUSIBLE):
                flags.append(_flag("implausible_date", "warning", key, [a], f"{a['value']} is outside the plausible range"))
    for up in by_key.get("platform.upload_datetime", []):
        upp = _parse(up)
        for c in by_key.get("capture.datetime", []):
            cp = _parse(c)
            if upp and cp and upp[1] and cp[1] and cp[0] > upp[0]:
                flags.append(_flag("captured_after_upload", "warning", "capture.datetime", [c, up],
                                   "embedded capture time is later than the platform's upload time"))

    # 4. Signs of processing.
    processing = [a for a in assertions if {"software_tag_present", "edit_history_present"} & set(a.get("flags", []))]
    if processing:
        flags.append(_flag("processed_by_software", "info", "software.name", processing,
                           "software or edit history is recorded; the file may not be camera-original"))
    c2pa_bad = [a for a in assertions if "c2pa_not_valid" in a.get("flags", [])]
    if c2pa_bad:
        flags.append(_flag("c2pa_not_valid", "warning", "provenance.c2pa.validation_state", c2pa_bad,
                           "content credentials are present but did not validate"))
    return flags


def assertion_sets_for(case: Case, evidence_sha: str) -> list[tuple[str, dict[str, Any]]]:
    """(object hash, assertion-set document) for every normalisation of this evidence."""
    out = []
    for ev in case.store.events():
        if ev["type"] != "derive":
            continue
        for o in ev["outputs"]:
            if o["role"] == "metadata_assertions":
                doc = strict_loads(case.vault.read_verified(o["sha256"]).decode("utf-8"))
                if doc.get("evidence_sha256") == evidence_sha:
                    out.append((o["sha256"], doc))
    return out


def consistency_report(case: Case, evidence_sha: str, extra_assertions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Cross-check every assertion set about one object and record the report in the case."""
    sets = assertion_sets_for(case, evidence_sha)
    if not sets:
        raise ValueError("no metadata has been extracted for this object yet")
    assertions = [a for _, doc in sets for a in doc["assertions"]] + list(extra_assertions or [])
    report = {
        "schema": REPORT_SCHEMA,
        "evidence_sha256": evidence_sha,
        "assertion_sets": sorted(sha for sha, _ in sets),
        "checker_version": __version__,
        "flags": cross_check(assertions),
    }
    data = canonicalize(report)
    case.derive_many([sha for sha, _ in sorted(sets)], [(data, "consistency_report")],
                     tool={"name": "geoworkosint.checks", "version": __version__, "binary_sha256": None, "args": []},
                     params={"flags": len(report["flags"])}, justification="Cross-extractor consistency check")
    report["sha256"] = hashlib.sha256(data).hexdigest()
    return report
