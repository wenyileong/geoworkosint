"""Calibration evidence for Phase 7: M5 Doppler on synthetic satellite passes.

    python scripts/calibrate_phase7.py docs/validation/phase7_calibration.json [--quick]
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

FIRST_SEED = 11000
CASES = {
    "m5_doppler_one_pass": ({}, 200),
    "m5_fdoa_formation": ({"fdoa": "yes"}, 200),
    "m5_drift_and_0.3s_ephemeris_error": ({"drift": "yes", "timing_sigma_s": "0.3"}, 200),
    "m5_gross_readings": ({"outlier_probability": "0.03"}, 100),
    "m5_loose_readings_10hz": ({"frequency_sigma_hz": "10"}, 100),
}


def ks_uniform(levels) -> float:
    lv = np.sort(np.asarray(levels))
    n = len(lv)
    return float(max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n)))


def main(out: str, quick: bool = False) -> None:
    doc = {"application_version": __version__, "engine_version": ENGINE_VERSION,
           "libraries": {k: version(k) for k in ("skyfield", "sgp4", "pyproj", "numpy")}, "first_seed": FIRST_SEED, "cases": {}}
    for k, (name, (params, runs)) in enumerate(CASES.items()):
        runs = max(10, runs // 10) if quick else runs
        t0 = time.time()
        first = FIRST_SEED + 1000 * k                 # separate seeds, so that the cases are independent samples
        res = run_generic_calibration("doppler", params, range(first, first + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"generator": "doppler", "params": params, "first_seed": first, **res.summary(), "calibrated": res.calibrated(z=3.0),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 1), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    Path(out).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], "--quick" in sys.argv)
