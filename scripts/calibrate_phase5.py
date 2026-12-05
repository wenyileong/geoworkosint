"""Calibration evidence for Phase 5: M2 solar, M3 terrain, and the end-to-end synthetic case.

For M2 and M3, seeded scenarios are analysed on the adaptive grid and the coverage of the 50 and 95 per
cent regions and the Kolmogorov-Smirnov distance of the truth's credible levels from uniform are recorded.
For the end-to-end case (images drawn from a hidden truth, measured from their pixels, M1 + M2 + M3 fused),
each seed's credible level of the truth, error of the most likely cell, region areas and flags are recorded.

    python scripts/calibrate_phase5.py docs/validation/phase5_calibration.json [--quick]
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

import numpy as np

from geoworkosint import __version__
from geoworkosint.infer.fusion import ENGINE_VERSION
from geoworkosint.sim.calibration import run_generic_calibration

FIRST_SEED = 7000
CASES = {
    "m2_default": ("solar", {}, 200),
    "m2_time_window_1h": ("solar", {"time_half_width_s": "1800"}, 100),
    "m2_two_objects_outliers": ("solar", {"objects": 2, "outlier_probability": "0.1"}, 100),
    "m3_true_north": ("terrain", {}, 200),
    "m3_image_axes": ("terrain", {"frame": "image_axes"}, 40),
}
E2E_SEEDS = 20


def ks_uniform(levels) -> float:
    lv = np.sort(np.asarray(levels))
    n = len(lv)
    return float(max(np.max(np.arange(1, n + 1) / n - lv), np.max(lv - np.arange(n) / n)))


def e2e(seeds) -> dict:
    from geoworkosint.case import Case
    from geoworkosint.geo import inverse
    from geoworkosint.infer.regions import map_point, truth_level
    from geoworkosint.keys import Signer
    from geoworkosint.sim.e2e import build_case
    from geoworkosint_verifier.verify import verify_case
    rows = []
    for seed in seeds:
        d = Path(tempfile.mkdtemp(prefix="gwo-e2e-"))
        t0 = time.time()
        case = Case.create(d / "case", f"Synthetic exit-gate case {seed}", Signer.generate("u_evidence"), "Evidence script")
        out = build_case(case, seed, workdir=d)
        case.close()
        post, truth = out["posterior"], out["truth"]
        cell = post.cells.locate_point(truth.camera)
        rows.append({"seed": seed, "truth_level": None if cell < 0 else round(truth_level(post, cell), 4),
                     "map_error_m": round(inverse(map_point(post), truth.camera).distance_m, 2),
                     "areas_m2": {r["level"]: r["area_m2"] for r in out["model_run"]["summary"]["regions"]},
                     "flags": out["diagnostics"]["flags"], "verifier": verify_case(d / "case").outcome,
                     "seconds": round(time.time() - t0, 1)})
        print("e2e", rows[-1], flush=True)
        shutil.rmtree(d, ignore_errors=True)
    lv = [1.0 if r["truth_level"] is None else r["truth_level"] for r in rows]
    return {"seeds": [int(s) for s in seeds], "runs": rows, "inside_50": sum(x <= 0.5 for x in lv), "inside_95": sum(x <= 0.95 for x in lv),
            "flagged_runs": sum(bool(r["flags"]) for r in rows), "verifier_pass": sum(r["verifier"] == "PASS" for r in rows)}


def main(out: str, quick: bool = False) -> None:
    doc = {"application_version": __version__, "engine_version": ENGINE_VERSION,
           "libraries": {k: version(k) for k in ("geographiclib", "pyproj", "numpy", "skyfield", "rasterio")},
           "first_seed": FIRST_SEED, "cases": {}}
    for name, (gen, params, runs) in CASES.items():
        runs = max(10, runs // 10) if quick else runs
        t0 = time.time()
        res = run_generic_calibration(gen, params, range(FIRST_SEED, FIRST_SEED + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"generator": gen, "params": params, **res.summary(), "calibrated": res.calibrated(z=3.0),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 2), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    doc["end_to_end"] = e2e(range(1, 1 + (3 if quick else E2E_SEEDS)))
    Path(out).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], "--quick" in sys.argv)
