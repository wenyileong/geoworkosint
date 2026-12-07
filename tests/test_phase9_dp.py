"""Phase 9 (work package 9.4): data-protection tooling.

Covers: T-DP-001, T-DP-002, T-VAULT-008
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from geoworkosint import dp
from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint_verifier.verify import FAIL, PASS, verify_bundle, verify_case


@pytest.fixture
def case(tmp_path):
    lead, inv = Signer.generate("u_lead"), Signer.generate("u_inv")
    c = Case.create(tmp_path / "case", "Data protection", lead, "Lead")
    c.add_key(inv.public_key_hex, "u_inv", "Investigator", "joins the case")
    yield c, lead, inv, tmp_path
    c.close()


def test_lawful_basis_and_dpia_template(case):
    """Covers: T-DP-001"""
    c, *_ = case
    with pytest.raises(dp.DPError):
        dp.record_lawful_basis(c, controller="", regime="UK GDPR", basis="x", purpose="y")
    dp.record_lawful_basis(c, controller="Example Unit (invented)", regime="UK GDPR", basis="Article 6(1)(e) public task",
                           purpose="Open-source verification of an invented incident", special_categories="none expected")
    dp.record_lawful_basis(c, controller="Example Unit (invented)", regime="UK GDPR", basis="Article 6(1)(e) public task",
                           purpose="Verification of an invented incident (revised)")
    ev = [e for e in c.store.events() if e["type"] == "config.change"]
    assert ev[-1]["params"]["old_value"]["purpose"].startswith("Open-source")       # the previous record is kept in the ledger
    assert dp.lawful_basis(c.case_dir)["purpose"].endswith("(revised)")
    text = dp.dpia_template(c.case_dir)
    for needle in ("DRAFT TEMPLATE", "Controller: Example Unit (invented)", "Article 6(1)(e)", "## 5. Risks to individuals",
                   "Encryption at rest: no", "## 7. Sign-off"):
        assert needle in text, needle
    assert verify_case(c.case_dir).outcome == PASS


def test_retention_rules_and_their_enforcement(case):
    """Covers: T-DP-002"""
    c, lead, inv, tmp = case
    (tmp / "a.txt").write_text("personal data", encoding="utf-8")
    sha = c.ingest(tmp / "a.txt")["outputs"][0]["sha256"]
    with pytest.raises(dp.DPError, match="never removed"):
        dp.set_retention(c, [{"role": "claim", "keep_days": 30, "basis": "x"}], "rules")
    with pytest.raises(dp.DPError):
        dp.set_retention(c, [{"role": "original", "keep_days": 0, "basis": "x"}], "rules")
    dp.set_retention(c, [{"role": "original", "keep_days": 90, "basis": "case policy 4.2"},
                         {"role": "*", "keep_days": 365, "basis": "default"}], "retention policy recorded")
    assert dp.retention_due(c.case_dir) == []
    later = datetime.now(timezone.utc) + timedelta(days=91)
    due = dp.retention_due(c.case_dir, later)
    assert [d["sha256"] for d in due] == [sha] and due[0]["rule"]["keep_days"] == 90
    c.close()
    with Case.open(c.case_dir, inv) as ci:            # only a case lead may remove
        with pytest.raises(PermissionError):
            dp.apply_retention(ci, later)
    c2 = Case.open(c.case_dir, lead)
    done = dp.apply_retention(c2, later)
    assert [d["sha256"] for d in done] == [sha] and c2.object_status(sha) == "tombstoned"
    ev = list(c2.store.events())[done[0]["event_seq"]]
    assert "Retention period ended (90 days for original; case policy 4.2)" == ev["justification"]
    assert dp.retention_due(c2.case_dir, later) == []
    c2.close()
    assert verify_case(c.case_dir).outcome == PASS


def test_redaction_as_derivatives_with_restricted_originals(case):
    """Covers: T-VAULT-008"""
    pytest.importorskip("PIL")
    from PIL import Image
    c, lead, inv, tmp = case
    img = Image.new("RGB", (40, 30), (200, 50, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=b"Exif\x00\x00II*\x00\x08\x00\x00\x00\x00\x00")
    (tmp / "face.jpg").write_bytes(buf.getvalue())
    (tmp / "note.txt").write_text("Witness Jane Example lives at 1 Invented Road.", encoding="utf-8")
    c.close()
    ci = Case.open(c.case_dir, inv)
    photo = ci.ingest(tmp / "face.jpg")["outputs"][0]["sha256"]
    note = ci.ingest(tmp / "note.txt")["outputs"][0]["sha256"]
    with pytest.raises(dp.DPError):
        dp.redact_image(ci, photo, [[10, 10, 5, 20]], "bad box", restrict_original=False)
    ci.close()
    cl = Case.open(c.case_dir, lead)         # restricting is a setting: a case lead redacts and restricts
    r = dp.redact_image(cl, photo, [[0, 0, 20, 30]], "face of a bystander")
    out = Image.open(io.BytesIO(cl.read_for_analysis(r["redacted_sha256"], "check redaction")))
    assert out.format == "PNG" and out.getpixel((5, 5)) == (0, 0, 0) and out.getpixel((30, 15))[0] > 150
    assert not out.info.get("exif")
    t = dp.redact_text(cl, note, ["Jane Example", "1 Invented Road"], "witness identity")
    assert cl.read_for_analysis(t["redacted_sha256"], "check").decode() == "Witness [REDACTED] lives at [REDACTED]."
    assert dp.restricted(cl.case_dir) == {photo, note}
    cl.read_for_analysis(photo, "a case lead may still read the original")
    cl.close()
    ci = Case.open(c.case_dir, inv)
    with pytest.raises(PermissionError, match="restricted to case leads"):
        ci.read_for_analysis(note, "an investigator may not")
    assert ci.read_for_analysis(t["redacted_sha256"], "the redacted copy is open")
    from geoworkosint.report import export_bundle
    b = export_bundle(ci, tmp / "bundle", profile="disclosure")
    ci.close()
    assert photo not in b["manifest"]["objects"]["included"] and r["redacted_sha256"] in b["manifest"]["objects"]["included"]
    sched = json.loads((tmp / "bundle" / "disclosure" / "schedule.json").read_text(encoding="utf-8"))
    assert {o["sha256"]: o["status"] for o in sched["objects"]}[photo] == "restricted"
    assert verify_bundle(tmp / "bundle").outcome == PASS
    assert verify_case(c.case_dir).outcome == PASS
    # a view of a restricted original by an investigator, written by software that ignores the rule, fails
    import shutil
    from geoworkosint_verifier.roles import RoleBook
    shutil.copytree(c.case_dir, tmp / "forged")
    real = RoleBook.denied
    RoleBook.denied = lambda self, ev, ku: None
    try:
        with Case.open(tmp / "forged", inv) as cf:
            cf.read_for_analysis(note, "forbidden")
    finally:
        RoleBook.denied = real
    r2 = verify_case(tmp / "forged")
    assert r2.outcome == FAIL and "role-denied" in r2.codes(FAIL)
