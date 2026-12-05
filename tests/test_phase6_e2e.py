"""Phase 6 exit gate: synthetic multi-video scenarios located within their stated uncertainty, including an
injected synchronisation error.

Covers: T-EXIT-002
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
                                reason="ffmpeg and ffprobe are needed to write and read the videos")


@pytest.fixture(scope="module", params=[0.0, 0.25], ids=["synchronised", "injected_sync_error"])
def built(request, tmp_path_factory):
    from geoworkosint.case import Case
    from geoworkosint.keys import Signer
    from geoworkosint.sim.acoustic_e2e import build_case
    d = tmp_path_factory.mktemp("ac")
    case = Case.create(d / "case", "Synthetic acoustic case", Signer.generate("u_leong"), "W Y Leong")
    out = build_case(case, seed=2, sync_error_s=request.param, workdir=d)
    yield request.param, case, out
    case.close()


def test_the_source_is_found_within_the_stated_uncertainty(built):
    """Covers: T-EXIT-002"""
    err, case, out = built
    post, truth = out["posterior"], out["truth"]
    cell = post.cells.locate_point(truth.source)
    assert cell >= 0 and credible_region(post, 0.95)[cell]
    assert float(out["model_run"]["summary"]["regions"][1]["area_m2"]) < 5_000
    assert out["diagnostics"]["flags"] == []
    kinds = {o["kind"] for o in out["observations"]}
    assert kinds == {"position", "air_temperature", "acoustic_onset", "clock_offset", "flash_to_bang"}


def test_an_injected_synchronisation_error_is_identified(built):
    """Covers: T-EXIT-002"""
    err, case, out = built
    w = out["outlier_weights"]
    none = float(w[0]["probability"])
    top = max(w[1:], key=lambda x: float(x["probability"]))
    if err:
        wrong = out["observations"][top["observation"]]
        assert wrong["kind"] == "clock_offset" and wrong["value"]["clock_b"] == "V2" and float(top["probability"]) > 0.95
    else:
        assert none > 0.9


def test_every_reading_traces_to_a_recording_and_the_case_verifies(built):
    """Covers: T-EXIT-002"""
    err, case, out = built
    events = load_events(case.case_dir)
    producer = {o["sha256"]: e for e in events for o in e.get("outputs") or []}
    for ms in out["measurement_sets"]:
        ev = producer[ms]
        assert ev["params"]["action"] in ("mark_audio", "synchronise")
        for i in ev["inputs"]:
            ing = producer[i["sha256"]]
            assert ing["type"] == "ingest" and ing["params"]["original_name"].endswith(".mkv")
    assert summary(case, out["model_run_sha256"]) == out["report"]["text"] and "M4_acoustic" in out["report"]["text"]
    assert verify_case(case.case_dir).outcome == "PASS"
    from geoworkosint.infer.reproduce import reproduce_model_run
    assert reproduce_model_run(case, out["model_run_sha256"])["outcome"] == "identical"
