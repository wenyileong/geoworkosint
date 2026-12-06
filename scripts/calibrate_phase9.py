"""Calibration evidence for Phase 9: M6 transport tracks on synthetic aircraft, vessel and vehicle tracks.

    python scripts/calibrate_phase9.py docs/validation/phase9_calibration.json [--quick]
"""

from __future__ import annotations

import json
import sys
import time
from importlib.metadata import version
from pathlib import Path

import numpy as np

from geoworkosint import __version__
from geoworkosint.infer.fusion import ENGINE_VERSION
from geoworkosint.sim.calibration import run_generic_calibration

FIRST_SEED = 21000
CASES = {
    "m6_aircraft_bearings_and_visibility": ({}, 200),
    "m6_aircraft_visibility_only": ({"bearing_sigma_deg": "", "sightings_per_track": 3}, 200),
    "m6_vessel_bearing_and_range": ({"platform": "vessel", "range_sigma_m": "500", "fix_interval_s": "60",
                                     "track_sigma_m": "15", "time_sigma_s": "10"}, 200),
    "m6_vehicle_sparse_fixes": ({"platform": "vehicle", "fix_interval_s": "30", "max_range_m": "3000"}, 100),
    "m6_gross_sightings": ({"outlier_probability": "0.05", "tracks": 4}, 100),
}


def ks_uniform(levels) -> float:
    lv = np.sort(np.asarray(levels))
    n = len(lv)
    return float(max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n)))


def main(out: str, quick: bool = False) -> None:
    doc = {"application_version": __version__, "engine_version": ENGINE_VERSION,
           "libraries": {k: version(k) for k in ("pyproj", "numpy")}, "first_seed": FIRST_SEED, "cases": {}}
    for k, (name, (params, runs)) in enumerate(CASES.items()):
        runs = max(10, runs // 10) if quick else runs
        t0 = time.time()
        first = FIRST_SEED + 1000 * k                 # separate seeds, so that the cases are independent samples
        res = run_generic_calibration("tracks", params, range(first, first + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"generator": "tracks", "params": params, "first_seed": first, **res.summary(), "calibrated": res.calibrated(z=3.0),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 1), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    Path(out).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], "--quick" in sys.argv)
