"""Phase 8: claims, the confidence scale, the claims map, four-eyes review, the case report and export
bundles, ending with the exit gate (a complete synthetic case exported and checked by the bundle's own
verifier in a separate Python process that cannot import GeoWork OSINT)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from geoworkosint import reason
from geoworkosint.case import Case
from geoworkosint.infer.record import record_model_run
from geoworkosint.keys import Signer
from geoworkosint.reason.review import finalise, respond, review, reviews_of
from geoworkosint.report import case_report, export_bundle, record_case_report
from geoworkosint.report.export import ExportError
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_any
from geoworkosint_verifier.verify import FAIL, PASS, WARN, verify_bundle, verify_case


def _as(case_dir: Path, signer: Signer) -> Case:
    return Case.open(case_dir, signer)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """A case with an author (Alice), a reviewer (Bob), one acoustic run and a tombstoned item."""
    d = tmp_path_factory.mktemp("p8")
    alice, bob = Signer.generate("u_alice"), Signer.generate("u_bob")
    c = Case.create(d / "case", "Phase 8 synthetic case", alice, "Alice")
    c.add_key(bob.public_key_hex, "u_bob", "Bob", "second analyst, for review")
    sc = generate("acoustic", 3)
    (d / "scenario.json").write_bytes(sc.to_bytes())
    s = c.ingest(d / "scenario.json")["outputs"][0]["sha256"]
    (d / "unused.txt").write_text("a note that turned out to be irrelevant", encoding="utf-8")
    u = c.ingest(d / "unused.txt")["outputs"][0]["sha256"]
    c.tombstone(u, "irrelevant to the question; removed", "u_alice")
    run = record_model_run(c, infer_any(sc), parents=[s])
    c.close()
    return {"dir": d, "case_dir": d / "case", "alice": alice, "bob": bob, "run": run["model_run"]["id"], "scenario": s, "unused": u}


def _final_claim(w, statement="The source lies within the 95 per cent region.") -> str:
    """Draft, review with a challenge, answer, revise, approve, finalise. Returns the claim lineage id."""
    rid = w["run"]
    with _as(w["case_dir"], w["alice"]) as c:
        cid = reason.create_claim(c, statement, "almost_certain", [rid], basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, cid)
    with _as(w["case_dir"], w["bob"]) as c:
        rv = review(c, cid, "changes_requested", "Say what the recorder positions were surveyed with.")
    with _as(w["case_dir"], w["alice"]) as c:
        respond(c, rv["review"]["id"], "Added: survey-grade GNSS, stated in the statement.")
        reason.revise_claim(c, cid, statement=statement + " Recorders were surveyed with survey-grade GNSS.")
        reason.submit_for_review(c, cid)
    with _as(w["case_dir"], w["bob"]) as c:
        review(c, cid, "approved", "")
    with _as(w["case_dir"], w["alice"]) as c:
        finalise(c, cid)
    return cid


# --------------------------------------------------------------------------- REASON
def test_scale_bands_and_gaps():
    """Covers: T-REASON-001"""
    assert reason.band_for("0.97") == "almost_certain"
    assert reason.band_for("0.6") == "likely"
    assert reason.band_for("0.92") is None          # a gap: no word
    assert reason.band_for("0.07") is None
    words = [b["band"] for b in reason.scale_record()["bands"]]
    from geoworkosint.schemas import load_schema as load
    assert words == load("claim")["properties"]["confidence_band"]["enum"]
    # the bands are ordered and do not overlap
    los = [(Decimal(b["from"]), Decimal(b["to"])) for b in reason.scale_record()["bands"]]
    assert all(a[1] < b[0] for a, b in zip(los, los[1:]))


def test_claim_band_must_match_basis_and_scale_is_ledgered(world):
    """Covers: T-REASON-002"""
    rid = world["run"]
    with _as(world["case_dir"], world["alice"]) as c:
        with pytest.raises(reason.ClaimError) as e:
            reason.create_claim(c, "Within the 95 per cent region.", "likely", [rid], basis={"kind": "region", "run": rid, "level": "0.95"})
        assert e.value.code == "band_mismatch"
        with pytest.raises(reason.ClaimError) as e:
            reason.create_claim(c, "x", "likely", ["run_" + "0" * 32])
        assert e.value.code == "run_unknown"
        with pytest.raises(reason.ClaimError) as e:
            reason.create_claim(c, "x", "likely", [rid], basis={"kind": "region", "run": rid, "level": "0.8"})
        assert e.value.code == "level_unknown"
        cl = reason.create_claim(c, "The source lies within the 50 per cent region.", "realistic_possibility", [rid],
                                 basis={"kind": "region", "run": rid, "level": "0.5"})
        assert cl["claim"]["status"] == "draft"
        rec = json.loads(c.vault.read_verified(cl["sha256"]))
        assert rec["basis"]["probability"] == "0.5" and rec["scale"] == reason.scale.SCALE_ID
        from geoworkosint.inventory import load_events
        scale_events = [e for e in load_events(c.case_dir) if e["type"] == "config.change" and e["params"]["key"] == "confidence_scale"]
        assert len(scale_events) == 1                     # recorded once, not per claim
        reason.withdraw(c, cl["claim"]["id"], "Superseded by the 95 per cent claim; kept for disclosure.")
        assert reason.latest(c.case_dir, cl["claim"]["id"])["status"] == "withdrawn"
        with pytest.raises(reason.ClaimError):
            reason.revise_claim(c, cl["claim"]["id"], statement="changed")


def test_within_layer_basis_is_computed_from_the_posterior(world, tmp_path):
    """Covers: T-REASON-002"""
    from geoworkosint.reason.claims import _posterior, model_run_shas
    rid = world["run"]
    with _as(world["case_dir"], world["alice"]) as c:
        cells, p = _posterior(c, model_run_shas(c)[rid])
        lat, lon = cells.latlon()
        i = int(p.argmax())
        d = 0.01
        poly = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[
            [lon[i] - d, lat[i] - d], [lon[i] + d, lat[i] - d], [lon[i] + d, lat[i] + d], [lon[i] - d, lat[i] + d], [lon[i] - d, lat[i] - d]]]}}]}
        (tmp_path / "area.geojson").write_text(json.dumps(poly), encoding="utf-8")
        from geoworkosint.geodata.layers import import_layer
        meta = {"title": "Marked area", "source": "test fixture (invented)", "licence": "CC0-1.0", "retrieved_on": "2026-11-30",
                "positional_accuracy_m": "5"}
        layer = import_layer(c, tmp_path / "area.geojson", meta)["layer_sha256"]
        with pytest.raises(reason.ClaimError) as e:
            reason.create_claim(c, "x", "likely", [rid], basis={"kind": "within_layer", "run": rid, "layer_sha256": world["scenario"]})
        assert e.value.code == "layer_unusable"
        cl = reason.create_claim(c, "The source lies within the marked area.", "almost_certain", [rid],
                                 basis={"kind": "within_layer", "run": rid, "layer_sha256": layer})
        prob = Decimal(json.loads(c.vault.read_verified(cl["sha256"]))["basis"]["probability"])
        assert prob >= Decimal("0.95")
        assert layer in {i["sha256"] for i in cl["event"]["inputs"]}       # the layer is an input of the claim
        reason.withdraw(c, cl["claim"]["id"], "Test of the within-layer basis only.")


def test_claims_map_links_every_node_to_ledger_events(world):
    """Covers: T-REASON-003"""
    cid = _final_claim(world, "Map test: within the 95 per cent region.")
    m = reason.claims_map(world["case_dir"])
    kinds = {n["kind"] for n in m["nodes"]}
    assert {"evidence", "model_run", "claim", "review"} <= kinds
    from geoworkosint.inventory import load_events
    ids = {e["event_id"]: e for e in load_events(world["case_dir"])}
    for n in m["nodes"]:
        assert n["event_id"] in ids and any(o["sha256"] == n["id"] for o in ids[n["event_id"]]["outputs"])
    for e in m["edges"]:
        ev = ids[e["event_id"]]
        assert any(o["sha256"] == e["to"] for o in ev["outputs"])
    run = next(n for n in m["nodes"] if n["kind"] == "model_run")
    assert {"posterior", "constraint_set", "observation_set"} <= set(run["members"])
    assert run["modules"] and run["modules"][0].startswith("M4_acoustic")
    # the scenario file is upstream of the final claim; the tombstoned note is not on the map
    ids_on_map = {n["id"] for n in m["nodes"]}
    assert world["scenario"] in ids_on_map and world["unused"] not in ids_on_map
    final = [n for n in m["nodes"] if n.get("status") == "final" and n.get("claim_id")]
    assert final
    full = reason.claims_map(world["case_dir"], everything=True)
    assert world["unused"] in {n["id"] for n in full["nodes"]}
    assert next(n for n in full["nodes"] if n["id"] == world["unused"])["tombstoned"]
    assert cid


# --------------------------------------------------------------------------- REVIEW
def test_four_eyes_review_workflow(world):
    """Covers: T-REVIEW-001"""
    rid = world["run"]
    with _as(world["case_dir"], world["alice"]) as c:
        cid = reason.create_claim(c, "Four-eyes test claim.", "almost_certain", [rid], basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        with pytest.raises(reason.ClaimError) as e:
            review(c, cid, "approved", "")
        assert e.value.code == "status_invalid"           # a draft is not open for review
        reason.submit_for_review(c, cid)
        with pytest.raises(reason.ClaimError) as e:
            review(c, cid, "approved", "")
        assert e.value.code == "same_person"               # authors cannot review their own claim
        with pytest.raises(reason.ClaimError) as e:
            finalise(c, cid)
        assert e.value.code == "review_required"
        with pytest.raises(reason.ClaimError):
            reason.revise_claim(c, cid, status="final")    # cannot bypass the review
    with _as(world["case_dir"], world["bob"]) as c:
        with pytest.raises(reason.ClaimError) as e:
            review(c, cid, "rejected", "")
        assert e.value.code == "challenge_missing"
        rv = review(c, cid, "rejected", "The 95 per cent region assumes the clock offsets are right; they were not checked.")
        with pytest.raises(reason.ClaimError) as e:
            respond(c, rv["review"]["id"], "I am not the author")
        assert e.value.code == "not_author"
    with _as(world["case_dir"], world["alice"]) as c:
        respond(c, rv["review"]["id"], "Accepted; the claim is withdrawn.")
        with pytest.raises(reason.ClaimError) as e:
            finalise(c, cid)
        assert e.value.code == "review_rejected"
        cur = reason.latest(c.case_dir, cid)
        revs = reviews_of(c.case_dir, cur["id"])
        assert revs[0]["challenge"].startswith("The 95 per cent") and revs[0]["response"].startswith("Accepted")
        assert revs[0]["reviewer"] == "u_bob" and revs[0]["signed_by"] == "u_alice" and revs[0]["reviewer_signed"] is True
        assert revs[0]["reviewer_sha256"] != revs[0]["sha256"]          # the challenge stays in the reviewer's own signed version
        reason.withdraw(c, cid, "Rejected on review: clock offsets unchecked.")
    # a full challenge, response, revision and approval cycle ends final
    cid2 = _final_claim(world, "Four-eyes cycle: within the 95 per cent region.")
    fin = reason.latest(world["case_dir"], cid2)
    assert fin["status"] == "final" and fin["versions"] == 5
    with _as(world["case_dir"], world["alice"]) as c:
        with pytest.raises(reason.ClaimError) as e:
            reason.revise_claim(c, cid2, statement="changed after approval")
        assert e.value.code == "claim_final"
    assert verify_case(world["case_dir"]).outcome == PASS


def test_verifier_detects_a_final_claim_without_independent_review(world, tmp_path):
    """Covers: T-REVIEW-002"""
    # Forge: Alice records a final claim through the low-level call, citing nothing.
    d = tmp_path / "copy"
    shutil.copytree(world["case_dir"], d)
    rid = world["run"]
    with _as(d, world["alice"]) as c:
        cid = reason.create_claim(c, "Forged final.", "almost_certain", [rid], basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, cid)
        reason.revise_claim(c, cid, status="final", _review_sha=reason.latest(c.case_dir, cid)["sha256"])
    r = verify_case(d)
    assert r.outcome == FAIL and "four-eyes" in r.codes(FAIL)
    # Forge 2: an "approval" written by the author with her own key
    d2 = tmp_path / "copy2"
    shutil.copytree(world["case_dir"], d2)
    import importlib
    rmod = importlib.import_module("geoworkosint.reason.review")
    with _as(d2, world["alice"]) as c:
        cid = reason.create_claim(c, "Self-approved.", "almost_certain", [rid], basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, cid)
        cur = reason.latest(c.case_dir, cid)
        import uuid

        from geoworkosint.case import new_event_id
        eid = new_event_id()
        fake = {"id": f"rev_{uuid.uuid4().hex}", "case_id": c.case_id, "created_event_id": eid, "supersedes": None, "claim_id": cur["id"],
                "reviewer": "u_bob", "challenge": "", "response": "", "outcome": "approved"}
        sha = rmod._store(c, fake, [cur["sha256"]], "review.approved", "forged approval", eid)["sha256"]
        reason.revise_claim(c, cid, status="final", _review_sha=sha)
    r = verify_case(d2)
    assert r.outcome == FAIL and {"review-signer", "four-eyes"} <= r.codes(FAIL)


# --------------------------------------------------------------------------- REPORT
def test_case_report_is_complete_and_deterministic(world):
    """Covers: T-REPORT-001"""
    cid = _final_claim(world, "Report test: within the 95 per cent region.")
    with _as(world["case_dir"], world["alice"]) as c:
        a, b = case_report(c), case_report(c)
        assert a["markdown"] == b["markdown"] and a["html"] == b["html"]
        md, page = a["markdown"], a["html"]
        for needle in ("Confidence scale", "almost certain", "realistic possibility", "Claims map", "Appendix A. Reproducibility",
                       "Method cards", "Objects relied on", "How to check this report", "Appendix B. Disclosure",
                       "Withdrawn claims and abandoned hypotheses", "Say what the recorder positions were surveyed with."):
            assert needle in md, needle
        assert md.count("<svg") == 0 and page.count("<svg") >= 2      # figures are drawn in the HTML only
        assert "<script" not in page and "http://" not in page.replace("http://www.w3.org/2000/svg", "")
        assert "default-src 'none'" in page
        latest = reason.latest(c.case_dir, cid)
        assert latest["sha256"] in a["relied_on"]
        rec = record_case_report(c)
        assert rec["reproduced"] and set(rec["reproduced"].values()) == {"identical"}
        ev = rec["event"]
        assert [o["role"] for o in ev["outputs"]] == ["report", "report"]
        assert {i["sha256"] for i in ev["inputs"]} == set(rec["relied_on"])
        assert "| identical |" in rec["markdown"]


# --------------------------------------------------------------------------- EXPORT
def test_standard_bundle_verifies_and_tampering_is_detected(world, tmp_path):
    """Covers: T-EXPORT-001"""
    with _as(world["case_dir"], world["alice"]) as c:
        b = export_bundle(c, tmp_path / "b")
        with pytest.raises(ExportError):
            export_bundle(c, tmp_path / "b")                # not into a used directory
        with pytest.raises(ExportError):
            export_bundle(c, tmp_path / "x", profile="nonsense")
    root = tmp_path / "b"
    m = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert m["profile"] == "standard" and m["objects"]["withheld"]
    assert world["unused"] in m["objects"]["tombstoned"]
    for part in ("ledger/events.jsonl", "ledger/proofs.json", "ledger/keys.json", "ledger/anchors.json", "report/report.html",
                 "verifier/geoworkosint_verifier/verify.py", "verifier/README.md", "method_cards/inference-engine.md"):
        assert part in m["files"], part
    r = verify_bundle(root)
    assert r.outcome == PASS, r.to_text()
    assert "objects-withheld" in r.codes()
    # the case records that the bundle left it
    from geoworkosint.inventory import load_events
    last = load_events(world["case_dir"])[-1]
    assert last["type"] == "object.export" and last["params"]["manifest_sha256"] == b["manifest_sha256"]
    assert verify_case(world["case_dir"]).outcome == PASS

    def broken(mut) -> set[str]:
        t = tmp_path / f"t{len(list(tmp_path.iterdir()))}"
        shutil.copytree(root, t)
        mut(t)
        return verify_bundle(t).codes(FAIL)
    obj = next(p for p in (root / "objects").iterdir())
    assert "bundle-file-altered" in broken(lambda t: (t / "objects" / obj.name).write_bytes(b"changed"))
    assert "bundle-file-missing" in broken(lambda t: (t / "report" / "report.md").unlink())

    def edit_ledger(t):
        lines = (t / "ledger" / "events.jsonl").read_bytes().split(b"\n")
        lines[3] = lines[3].replace(b'"justification":"', b'"justification":"edited ', 1)
        (t / "ledger" / "events.jsonl").write_bytes(b"\n".join(lines))
        mm = json.loads((t / "manifest.json").read_text(encoding="utf-8"))
        import hashlib
        mm["files"]["ledger/events.jsonl"] = hashlib.sha256((t / "ledger" / "events.jsonl").read_bytes()).hexdigest()
        (t / "manifest.json").write_text(json.dumps(mm), encoding="utf-8")
    assert "hash-mismatch" in broken(edit_ledger)

    def drop_object(t):
        mm = json.loads((t / "manifest.json").read_text(encoding="utf-8"))
        sha = mm["objects"]["included"][0]
        (t / "objects" / sha).unlink()
        del mm["files"][f"objects/{sha}"]
        (t / "manifest.json").write_text(json.dumps(mm), encoding="utf-8")
    assert "object-missing" in broken(drop_object)

    def bad_proof(t):
        pj = json.loads((t / "ledger" / "proofs.json").read_text(encoding="utf-8"))
        pj["proofs"][0]["proof"] = ["00" * 32] + pj["proofs"][0]["proof"][1:]
        (t / "ledger" / "proofs.json").write_text(json.dumps(pj), encoding="utf-8")
        mm = json.loads((t / "manifest.json").read_text(encoding="utf-8"))
        import hashlib
        mm["files"]["ledger/proofs.json"] = hashlib.sha256((t / "ledger" / "proofs.json").read_bytes()).hexdigest()
        (t / "manifest.json").write_text(json.dumps(mm), encoding="utf-8")
    assert "inclusion-proof" in broken(bad_proof)


def test_s90a_supporting_statement(world, tmp_path):
    """Covers: T-EXPORT-002"""
    with _as(world["case_dir"], world["alice"]) as c:
        c.record_incident("software_fault", "The laptop lost power during a derivation; the derivation was repeated.")
        c.change_config("map_cache_mb", 256, 512, "larger cache for the reference layers")
        export_bundle(c, tmp_path / "s", profile="my_s90a")
    text = (tmp_path / "s" / "s90a" / "supporting-statement.md").read_text(encoding="utf-8")
    assert text.startswith("# Statement in support of a certificate under section 90A of the Evidence Act 1950")
    assert "DRAFT" in text and "It is not the certificate" in text
    for needle in ("## 1. The system", "## 2. Ordinary use", "## 3. Operating conditions", "## 4. Integrity of the record",
                   "software_fault", "lost power", "map_cache_mb", "confidence_scale", "Alice (`u_alice`)", "Bob (`u_bob`)", "Signed:"):
        assert needle in text, needle
    assert verify_bundle(tmp_path / "s").outcome in (PASS, WARN)


def test_disclosure_schedule_lists_unused_and_abandoned_material(world, tmp_path):
    """Covers: T-EXPORT-003"""
    with _as(world["case_dir"], world["alice"]) as c:
        export_bundle(c, tmp_path / "d", profile="disclosure")
    s = json.loads((tmp_path / "d" / "disclosure" / "schedule.json").read_text(encoding="utf-8"))
    by_sha = {o["sha256"]: o for o in s["objects"]}
    assert by_sha[world["unused"]]["status"] == "tombstoned" and by_sha[world["unused"]]["reason"].startswith("irrelevant")
    assert by_sha[world["scenario"]]["status"] == "supplied"
    assert s["counts"]["withheld"] == 0                     # a disclosure bundle supplies every live object
    assert s["counts"]["withdrawn_claims"] >= 2 and s["counts"]["reviews_not_approving"] >= 2
    assert any(r["outcome"] == "rejected" for r in s["reviews"])
    md = (tmp_path / "d" / "disclosure" / "schedule.md").read_text(encoding="utf-8")
    assert "tombstoned" in md and "withdrawn" in md and "rejected" in md
    assert verify_bundle(tmp_path / "d").outcome == PASS


def test_tribunal_index(world, tmp_path):
    """Covers: T-EXPORT-001"""
    with _as(world["case_dir"], world["alice"]) as c:
        export_bundle(c, tmp_path / "t", profile="tribunal")
    idx = json.loads((tmp_path / "t" / "tribunal" / "index.json").read_text(encoding="utf-8"))
    m = json.loads((tmp_path / "t" / "manifest.json").read_text(encoding="utf-8"))
    assert [d["document"] for d in idx["documents"]][:2] == ["D0001", "D0002"]
    assert {d["sha256"] for d in idx["documents"]} == set(m["objects"]["included"])
    assert "practice direction" in idx["note"]
    assert (tmp_path / "t" / "tribunal" / "index.csv").read_text(encoding="utf-8").startswith("document,sha256,")


# --------------------------------------------------------------------------- exit gate
def test_exit_gate_bundle_checked_by_its_own_verifier_in_a_clean_process(world, tmp_path):
    """Covers: T-EXIT-003"""
    with _as(world["case_dir"], world["alice"]) as c:
        export_bundle(c, tmp_path / "bundle", profile="disclosure")
    # Move the bundle elsewhere and run its own copy of the verifier in a separate, isolated interpreter in
    # which importing GeoWork OSINT itself is made impossible: the copy must stand on its own.
    dest = tmp_path / "elsewhere" / "bundle"
    shutil.copytree(tmp_path / "bundle", dest)
    runner = tmp_path / "run_verifier.py"
    runner.write_text(RUNNER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}

    def run(*args):
        return subprocess.run([sys.executable, "-I", str(runner), str(dest / "verifier"), *args], cwd=dest,
                              capture_output=True, text=True, env=env)
    out = run("--bundle", str(dest), "--json", str(tmp_path / "r.json"))
    assert out.returncode == 0, out.stdout + out.stderr
    assert f"verifier loaded from {dest / 'verifier'}" in out.stderr
    rep = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert rep["outcome"] == PASS
    # and it fails the same bundle once altered
    (dest / "report" / "report.md").write_text("altered", encoding="utf-8")
    bad = run("--bundle", str(dest))
    assert bad.returncode == 1 and "bundle-file-altered" in bad.stdout


RUNNER = """
import importlib.abc, os, runpy, sys
verifier_dir = sys.argv.pop(1)
sys.path.insert(0, verifier_dir)

class NoGeoWork(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "geoworkosint" or name.startswith("geoworkosint."):
            raise ImportError("GeoWork OSINT is not available to the standalone verifier")
        return None

sys.meta_path.insert(0, NoGeoWork())
import geoworkosint_verifier
assert os.path.dirname(geoworkosint_verifier.__file__).startswith(verifier_dir), geoworkosint_verifier.__file__
print("verifier loaded from", verifier_dir, file=sys.stderr)
sys.argv[0] = "geoworkosint-verify"
runpy.run_module("geoworkosint_verifier", run_name="__main__")
"""


# --------------------------------------------------------------------------- interface
def test_case_page_shows_claims_map_and_report_without_changing_the_case(world):
    """Covers: T-UI-008"""
    from geoworkosint.inventory import load_events
    from geoworkosint.ui import api
    _final_claim(world, "Interface test: within the 95 per cent region.")
    with _as(world["case_dir"], world["alice"]) as c:
        gone = reason.create_claim(c, "Interface test: an abandoned idea.", "unlikely", [world["run"]])["claim"]["id"]
        reason.withdraw(c, gone, "Abandoned for the interface test.")
    before = load_events(world["case_dir"])
    r = api.case_inspect({"path": str(world["case_dir"])})
    assert r["reason_error"] is None and r["claims"]
    final = [c for c in r["claims"] if c["status"] == "final" and c["statement"].startswith("Interface test")]
    assert final and final[0]["band"] == "almost_certain" and final[0]["probability"] == "0.95"
    assert any(c["status"] == "withdrawn" for c in r["claims"])
    assert any(rv["outcome"] == "changes_requested" and rv["response"] for c in r["claims"] for rv in c["reviews"])
    assert {n["kind"] for n in r["claims_map"]["nodes"]} >= {"evidence", "model_run", "claim", "review"}
    rep = api.case_report({"path": str(world["case_dir"])})
    assert rep["markdown"].startswith("# Case report: Phase 8 synthetic case") and "<svg" in rep["html"]
    assert "not checked in this report" in rep["markdown"]          # the preview does not re-run models
    assert load_events(world["case_dir"]) == before                  # nothing was added to the case
    with pytest.raises(api.ApiError):
        api.case_report({"path": str(world["dir"])})
