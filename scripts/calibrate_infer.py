"""Calibration evidence for the inference engine with M0 and M1 combined (Phase 4 exit gate).

Runs seeded combined scenarios on the adaptive grid and records, for each configuration, the coverage
of the 50 and 95 per cent regions, the Kolmogorov-Smirnov distance of the truth's credible levels from
uniform, and the library versions; then checks that forged metadata is flagged and genuine metadata is
not, over the same seeds.

    python scripts/calibrate_infer.py docs/validation/infer_calibration.json
"""

from __future__ import annotations

import json
import sys
import time
from importlib.metadata import version

import numpy as np

from geoworkosint import __version__
from geoworkosint.infer.diagnostics import run_all
from geoworkosint.infer.fusion import ENGINE_VERSION
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_scenario, run_combined_calibration

CASES = {
    "m1_plus_m0_tamper_0.2": ({}, 300),
    "m1_plus_m0_tamper_0.5": ({"tamper_probability": "0.5"}, 300),
    "m1_outliers_plus_m0": ({"outlier_probability": "0.1", "tamper_probability": "0.1"}, 300),
    "two_bearings_plus_m0": ({"points": 2, "tamper_probability": "0.3"}, 300),
    "m1_only_adaptive": ({"metadata": "no"}, 300),
    "image_axes_plus_m0": ({"frame": "image_axes", "sigma_deg": "2", "points": 4}, 100),
}
FIRST_SEED = 5000


def ks_uniform(levels) -> float:
    lv = np.sort(np.asarray(levels))
    n = len(lv)
    return float(max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n)))


def main(out: str) -> None:
    doc = {"application_version": __version__, "engine_version": ENGINE_VERSION,
           "libraries": {k: version(k) for k in ("geographiclib", "pyproj", "numpy")}, "first_seed": FIRST_SEED, "cases": {}}
    for name, (params, runs) in CASES.items():
        t0 = time.time()
        res = run_combined_calibration(params, range(FIRST_SEED, FIRST_SEED + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"params": params, **res.summary(), "calibrated": res.calibrated(),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 2), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    det = {}
    for tau in ("0.05", "0.2", "0.5"):
        caught = clean = 0
        for seed in range(FIRST_SEED, FIRST_SEED + 100):
            forged = run_all(infer_scenario(generate("combined", seed, {"force_tamper": "tampered", "tamper_probability": tau})))
            genuine = run_all(infer_scenario(generate("combined", seed, {"force_tamper": "genuine", "tamper_probability": tau})))
            caught += "suspected_forgery" in forged["flags"]
            clean += "suspected_forgery" not in genuine["flags"]
        det[tau] = {"runs": 100, "forged_flagged": caught, "genuine_not_flagged": clean}
        print("forgery", tau, det[tau], flush=True)
    doc["forgery_detection"] = det
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "infer_calibration.json")
