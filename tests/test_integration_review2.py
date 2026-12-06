"""Second integration review (after Phase 8): seams between custody, removal, claims, reports, bundles,
anchors and the command line, found by exercising the phases together."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from geoworkosint import reason
from geoworkosint.case import Case, CaseError
from geoworkosint.infer.record import record_model_run
from geoworkosint.inventory import load_events
from geoworkosint.keys import Signer
from geoworkosint.report import case_report, export_bundle, record_case_report
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_any
from geoworkosint_verifier.verify import FAIL, PASS, verify_bundle, verify_case

sys.path.insert(0, str(Path(__file__).parent))
from local_tsa import OPENSSL, LocalTSA  # noqa: E402


@pytest.fixture
def analysed(tmp_path):
    a = Signer.generate("u_a")
    c = Case.create(tmp_path / "case", "Integration review", a, "Alice")
    sc = generate("solar", 2)
    (tmp_path / "s.json").write_bytes(sc.to_bytes())
    s = c.ingest(tmp_path / "s.json")["outputs"][0]["sha256"]
    ev = record_model_run(c, infer_any(sc), parents=[s])["event"]
    yield c, ev, tmp_path
    c.close()


def _role(ev, role):
    return next(o["sha256"] for o in ev["outputs"] if o["role"] == role)


def test_report_and_bundle_survive_removed_run_records(analysed):
    """Covers: T-REPORT-002"""
    c, ev, tmp = analysed
    c.tombstone(_role(ev, "posterior"), "removed in a test of removal handling", "u_a")
    r = case_report(c)
    assert "The posterior was removed, so no figure can be drawn." in r["markdown"]
    assert "posterior (event" in r["markdown"] and _role(ev, "posterior") not in r["relied_on"]
    rec = record_case_report(c)                              # reproduction is reported as impossible, not raised
    assert set(rec["reproduced"].values()) == {"not possible: records it needs were removed"}
    export_bundle(c, tmp / "b")
    assert verify_bundle(tmp / "b").outcome == PASS
    assert verify_case(c.case_dir).outcome == PASS


def test_reasoning_records_cannot_be_removed(analysed):
    """Covers: T-REASON-004"""
    c, ev, _ = analysed
    run_id = None
    for e in load_events(c.case_dir):
        if any(o["role"] == "model_run" for o in e.get("outputs") or []):
            import json
            run_id = json.loads(c.vault.read_verified(_role(e, "model_run")))["id"]
    cl = reason.create_claim(c, "A judgement.", "likely", [run_id])
    with pytest.raises(CaseError, match="withdraw a claim instead"):
        c.tombstone(cl["sha256"], "trying to remove a claim", "u_a")
    rep = record_case_report(c, reproduce=False)
    with pytest.raises(CaseError):
        c.tombstone(rep["markdown_sha256"], "trying to remove a report", "u_a")
    # removing the run record leaves the claim, the map and the report readable
    c.tombstone(_role(ev, "model_run"), "run record removed in a test", "u_a")
    assert reason.latest(c.case_dir, cl["claim"]["id"])["status"] == "draft"
    assert "Run recorded at event" in case_report(c)["markdown"]
    with pytest.raises(reason.ClaimError):
        reason.create_claim(c, "On a removed run.", "likely", [run_id])


def test_report_of_a_case_with_nothing_analysed(tmp_path):
    """Covers: T-REPORT-002"""
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Nothing yet", a, "Alice") as c:
        with pytest.raises(ValueError, match="nothing for a report"):
            record_case_report(c)
        (tmp_path / "note.txt").write_text("a lead", encoding="utf-8")
        sha = c.ingest(tmp_path / "note.txt")["outputs"][0]["sha256"]
        rec = record_case_report(c)
        assert rec["relied_on"] == [sha]
        export_bundle(c, tmp_path / "b")
    assert verify_bundle(tmp_path / "b").outcome == PASS


@pytest.mark.skipif(OPENSSL is None, reason="needs the openssl command")
def test_bundle_anchors_checked_against_a_trusted_root(tmp_path):
    """Covers: T-EXPORT-001"""
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Anchored", a, "Alice") as c:
        (tmp_path / "f.txt").write_text("x", encoding="utf-8")
        c.ingest(tmp_path / "f.txt")
        tsa = LocalTSA()
        c.anchor(tsa)
        export_bundle(c, tmp_path / "b")
    assert "anchor-signature-unchecked" in verify_bundle(tmp_path / "b").codes("WARN")
    r = verify_bundle(tmp_path / "b", tsa_roots=[tsa.root_cert])
    assert r.outcome == PASS and "anchor-verified" in r.codes()


def test_a_file_given_as_a_bundle_is_explained(tmp_path):
    """Covers: T-EXPORT-001"""
    (tmp_path / "case.zip").write_bytes(b"PK")
    r = verify_bundle(tmp_path / "case.zip")
    assert r.outcome == FAIL and r.codes(FAIL) == {"bundle-is-file"}


def test_simulations_create_their_work_folder_and_legacy_scenarios_explain_themselves(tmp_path):
    """Covers: T-INT-002"""
    from geoworkosint.sim.acoustic_e2e import build_case
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Acoustic", a, "Alice") as c:
        build_case(c, 2, workdir=tmp_path / "not" / "yet" / "made")
    assert (tmp_path / "not" / "yet" / "made").is_dir()
    with pytest.raises(ValueError, match="predate the inference engine"):
        infer_any(generate("geometry", 1))


def test_command_line_entry_points(capsys):
    """Covers: T-INT-002"""
    from geoworkosint import compliance
    with pytest.raises(SystemExit) as e:
        compliance.main(["--help"])
    assert e.value.code == 0 and "geoworkosint-compliance" in capsys.readouterr().out
