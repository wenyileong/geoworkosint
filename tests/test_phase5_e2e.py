"""Phase 5 exit gate: an end-to-end synthetic case, from images to measurements to M1, M2 and M3 fused to
a stored summary, verified by the standalone verifier.

Covers: T-EXIT-001
"""

from __future__ import annotations

import json
import shutil

import pytest

from geoworkosint.infer.regions import credible_region
from geoworkosint.inventory import load_events
from geoworkosint.report import summary
from geoworkosint_verifier.verify import verify_case

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg and ffprobe are needed to extract frames")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from geoworkosint.case import Case
    from geoworkosint.keys import Signer
    from geoworkosint.sim.e2e import build_case
    d = tmp_path_factory.mktemp("e2e")
    case = Case.create(d / "case", "Synthetic exit-gate case", Signer.generate("u_leong"), "W Y Leong")
    out = build_case(case, seed=1, workdir=d)
    yield case, out
    case.close()


def test_the_camera_is_found_and_nothing_is_flagged(built):
    """Covers: T-EXIT-001"""
    case, out = built
    post, truth = out["posterior"], out["truth"]
    cell = post.cells.locate_point(truth.camera)
    assert cell >= 0 and credible_region(post, 0.95)[cell]
    assert [c.module.name for c in post.constraints] == ["M1_geometry", "M2_solar", "M3_terrain"]
    assert out["diagnostics"]["flags"] == [], out["diagnostics"]
    assert float(out["model_run"]["summary"]["regions"][1]["area_m2"]) < 10_000     # under a hectare at 95 per cent


def test_every_observation_traces_back_to_an_ingested_image(built):
    """Covers: T-EXIT-001"""
    case, out = built
    events = load_events(case.case_dir)
    producer = {o["sha256"]: e for e in events for o in e.get("outputs") or []}
    for ms, image in zip(out["measurement_sets"], ("panorama.png", "shadow.png")):
        measure = producer[ms]
        assert measure["params"]["action"] == "measure"
        frame = producer[measure["inputs"][0]["sha256"]]
        assert any(o["role"] == "frame" for o in frame["outputs"])
        ingest = producer[frame["inputs"][0]["sha256"]]
        assert ingest["type"] == "ingest" and ingest["params"]["original_name"] == image
    # the observations the model run recorded are exactly the measured ones
    run_ev = producer[out["model_run_sha256"]]
    assert {i["sha256"] for i in run_ev["inputs"]} >= set(out["measurement_sets"])
    obs_sha = [o["sha256"] for o in run_ev["outputs"] if o["role"] == "observation_set"][0]
    recorded = json.loads(case.read_for_analysis(obs_sha, "test"))
    sets = [json.loads(case.read_for_analysis(s, "test"))["observations"] for s in out["measurement_sets"]]
    measured = [(o["kind"], json.dumps(o["value"], sort_keys=True)) for s in sets for o in s]
    stored = [(o["kind"], json.dumps(o["value"], sort_keys=True)) for o in recorded if o["kind"] != "position"]
    assert sorted(measured) == sorted(stored)


def test_the_summary_is_stored_reproducible_and_the_case_verifies(built):
    """Covers: T-EXIT-001"""
    case, out = built
    text = out["report"]["text"]
    assert summary(case, out["model_run_sha256"]) == text
    for word in ("M1_geometry", "M2_solar", "M3_terrain", "95 per cent", out["model_run"]["model_run"]["posterior_sha256"]):
        assert word in text
    assert "—" not in text and "–" not in text
    assert verify_case(case.case_dir).outcome == "PASS"
    from geoworkosint.infer.reproduce import reproduce_model_run
    assert reproduce_model_run(case, out["model_run_sha256"])["outcome"] == "identical"
