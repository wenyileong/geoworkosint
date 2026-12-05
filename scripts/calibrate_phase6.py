"""Calibration evidence for Phase 6: M4 acoustic and the end-to-end multi-video case.

    python scripts/calibrate_phase6.py docs/validation/phase6_calibration.json [--quick]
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

FIRST_SEED = 9000
CASES = {
    "m4_default": ({}, 200),
    "m4_injected_sync_error_0.2s": ({"sync_error_s": "0.2", "stated_outlier_probability": "0.05"}, 200),
    "m4_gross_readings": ({"outlier_probability": "0.05"}, 100),
    "m4_three_recorders_reference_and_flash": ({"sensors": 3, "sync_reference": "yes", "flash_sensors": 2}, 100),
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
    from geoworkosint.sim.acoustic_e2e import build_case
    from geoworkosint_verifier.verify import verify_case
    out = {}
    for err in (0.0, 0.25):
        rows = []
        for seed in seeds:
            d = Path(tempfile.mkdtemp(prefix="gwo-ac-"))
            t0 = time.time()
            case = Case.create(d / "case", f"Synthetic acoustic case {seed}", Signer.generate("u_evidence"), "Evidence script")
            res = build_case(case, seed, sync_error_s=err, workdir=d)
            case.close()
            post, truth = res["posterior"], res["truth"]
            cell = post.cells.locate_point(truth.source)
            top = max(res["outlier_weights"][1:], key=lambda x: float(x["probability"]))
            wrong = res["observations"][top["observation"]]
            rows.append({"seed": seed, "truth_level": None if cell < 0 else round(truth_level(post, cell), 4),
                         "map_error_m": round(inverse(map_point(post), truth.source).distance_m, 2),
                         "areas_m2": {r["level"]: r["area_m2"] for r in res["model_run"]["summary"]["regions"]},
                         "none_wrong_probability": res["outlier_weights"][0]["probability"],
                         "most_suspect": {"kind": wrong["kind"], "clock_b": wrong["value"].get("clock_b"), "probability": top["probability"]},
                         "flags": res["diagnostics"]["flags"], "verifier": verify_case(d / "case").outcome, "seconds": round(time.time() - t0, 1)})
            print("e2e", err, rows[-1], flush=True)
            shutil.rmtree(d, ignore_errors=True)
        lv = [1.0 if r["truth_level"] is None else r["truth_level"] for r in rows]
        found = sum(r["most_suspect"]["kind"] == "clock_offset" and r["most_suspect"]["clock_b"] == "V2" and float(r["most_suspect"]["probability"]) > 0.95
                    for r in rows)
        out[f"sync_error_{err}s"] = {"seeds": [int(s) for s in seeds], "runs": rows, "inside_50": sum(x <= 0.5 for x in lv),
                                    "inside_95": sum(x <= 0.95 for x in lv), "flagged_runs": sum(bool(r["flags"]) for r in rows),
                                    "verifier_pass": sum(r["verifier"] == "PASS" for r in rows),
                                    "injected_error_identified": found if err else None,
                                    "median_error_m": float(np.median([r["map_error_m"] for r in rows]))}
    return out


def main(out: str, quick: bool = False) -> None:
    doc = {"application_version": __version__, "engine_version": ENGINE_VERSION,
           "libraries": {k: version(k) for k in ("geographiclib", "pyproj", "numpy")}, "first_seed": FIRST_SEED, "cases": {}}
    for name, (params, runs) in CASES.items():
        runs = max(10, runs // 10) if quick else runs
        t0 = time.time()
        res = run_generic_calibration("acoustic", params, range(FIRST_SEED, FIRST_SEED + runs))
        n = len(res.truth_levels)
        doc["cases"][name] = {"generator": "acoustic", "params": params, **res.summary(), "calibrated": res.calibrated(z=3.0),
                              "ks_distance": round(ks_uniform(res.truth_levels), 4), "ks_critical_1pct": round(1.63 / n ** 0.5, 4),
                              "median_error_m": round(float(np.median(res.errors_m)), 2), "seconds": round(time.time() - t0, 1)}
        print(name, doc["cases"][name], flush=True)
    doc["end_to_end"] = e2e(range(1, 1 + (3 if quick else E2E_SEEDS)))
    Path(out).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], "--quick" in sys.argv)
