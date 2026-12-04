"""Calibration evidence for the M1 geometry module (method card, Validation evidence).

Runs seeded geometry scenarios for each configuration and writes the coverage of the 50 and 95 per cent
highest-density regions, the Kolmogorov-Smirnov distance of the truth's credible levels from uniform,
and the library versions used. Re-running with the same versions reproduces the file exactly, apart
from the timing fields.

    python scripts/calibrate_m1.py docs/validation/m1_calibration.json
"""

from __future__ import annotations

import json
import sys
import time
from importlib.metadata import version

import numpy as np

from geoworkosint import __version__
from geoworkosint.modules import GeometryModule
from geoworkosint.sim import run_calibration

CASES = {
    "resection_true_north": ({}, 400),
    "intersection_true_north": ({"mode": "intersection"}, 400),
    "resection_outliers_0.1": ({"outlier_probability": "0.1"}, 400),
    "resection_point_sigma_50m": ({"point_sigma_m": "50"}, 400),
    "resection_image_axes": ({"frame": "image_axes", "sigma_deg": "2"}, 200),
}
FIRST_SEED = 1000


def ks_uniform(levels) -> float:
    lv = np.sort(np.asarray(levels))
    n = len(lv)
    return float(max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n)))


def main(out: str) -> None:
    doc = {"application_version": __version__, "module": GeometryModule.name, "module_version": GeometryModule.version,
           "libraries": {k: version(k) for k in ("geographiclib", "pyproj", "numpy")}, "first_seed": FIRST_SEED, "cases": {}}
    for name, (params, runs) in CASES.items():
        t0 = time.time()
        res = run_calibration(params, range(FIRST_SEED, FIRST_SEED + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"params": params, **res.summary(), "calibrated": res.calibrated(),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 2), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "m1_calibration.json")
