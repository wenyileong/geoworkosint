"""The case workspace in the interface (0.12): adding evidence, people and roles, the case's history, running an
analysis on a scenario file in the case, reports, backup and restore, data protection, and native dialogs.

Covers: T-UI-010
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint.sim import generate
from geoworkosint.ui import api
from geoworkosint_verifier.verify import FAIL, verify_case

P = {"u_lead": "lead pass phrase", "u_inv": "investigator pass phrase"}


@pytest.fixture()
def ws(tmp_path):
    keys = {u: Signer.generate(u) for u in P}
    for u, k in keys.items():
        k.save(tmp_path / f"{u}.pem", P[u])
    with Case.create(tmp_path / "case", "Workspace (invented data)", keys["u_lead"], "Lead") as c:
        c.add_key(keys["u_inv"].public_key_hex, "u_inv", "Investigator", "investigator", roles=["investigator"])
    ev = tmp_path / "evidence"
    (ev / "sub").mkdir(parents=True)
    (ev / "a.txt").write_text("first", encoding="utf-8")
    (ev / "sub" / "b.txt").write_text("second", encoding="utf-8")
    (ev / ".hidden").write_text("skipped", encoding="utf-8")
    (tmp_path / "scenario.json").write_bytes(generate("tracks", 2).to_bytes())
    cs = api.CaseSessions()

    def open_as(user):
        return cs.open({"path": str(tmp_path / "case"), "key": {"file": str(tmp_path / f"{user}.pem"), "user_id": user, "passphrase": P[user]}})
    yield tmp_path, cs, open_as, keys
    cs.close_all()


def _act(cs, sid, action, **body):
    return cs.act(action, {"session": sid, **body})


def test_evidence_history_analysis_and_report(ws):
    """Covers: T-UI-010"""
    root, cs, open_as, keys = ws
    lead = open_as("u_lead")
    assert lead["title"] == "Workspace (invented data)" and {"ingest", "manage_people", "data_protection"} <= set(lead["allowed"])
    sid = lead["session"]
    r = _act(cs, sid, "ingest", paths=[str(root / "evidence"), str(root / "scenario.json")])
    names = sorted(x["name"] for x in r["result"]["added"])
    assert names == ["a.txt", "b.txt", "scenario.json"]               # folders are walked, hidden files left out
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "ingest", paths=[str(root / "nowhere")])
    assert e.value.code == "path_not_found"
    sc = next(x["sha256"] for x in r["result"]["added"] if x["name"] == "scenario.json")
    run = _act(cs, sid, "analyse", sha256=sc)["result"]["model_run"]
    assert run.startswith("run_")
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "analyse", sha256=next(x["sha256"] for x in r["result"]["added"] if x["name"] == "a.txt"))
    assert e.value.code == "not_a_scenario"
    rep = _act(cs, sid, "report")["result"]
    assert "Workspace (invented data)" in rep["markdown"] and rep["html"].lstrip().startswith("<")
    hist = _act(cs, sid, "history")["result"]["events"]
    types = [h["type"] for h in hist]
    assert types[0] == "case.create" and types.count("ingest") == 3 and "derive" in types
    assert all(h["time"] and h["user"] for h in hist)
    assert verify_case(root / "case").outcome != FAIL


def test_people_and_roles(ws):
    """Covers: T-UI-010"""
    root, cs, open_as, keys = ws
    inv = open_as("u_inv")
    assert "manage_people" not in inv["allowed"]
    new = Signer.generate("u_aud")
    with pytest.raises(api.ApiError) as e:
        _act(cs, inv["session"], "member.add", public_key=new.public_key_hex, user_id="u_aud", display_name="Auditor", roles=["auditor"])
    assert e.value.code == "role_denied"
    cs.close({"session": inv["session"]})
    sid = open_as("u_lead")["session"]
    for bad, code in (({"public_key": "xyz"}, "key_invalid"), ({"roles": []}, "field_missing")):
        body = {"public_key": new.public_key_hex, "user_id": "u_aud", "display_name": "Auditor", "roles": ["auditor"], **bad}
        with pytest.raises(api.ApiError) as e:
            _act(cs, sid, "member.add", **body)
        assert e.value.code == code
    _act(cs, sid, "member.add", public_key=new.public_key_hex, user_id="u_aud", display_name="Auditor", roles=["auditor"],
         justification="external audit")
    _act(cs, sid, "member.roles", user_id="u_inv", roles=["investigator", "reviewer"], justification="also reviews now")
    members = {m["user_id"]: m for m in _act(cs, sid, "members")["result"]["members"]}
    assert members["u_aud"]["roles"] == ["auditor"] and members["u_inv"]["roles"] == ["investigator", "reviewer"]
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "member.revoke", key_id=members["u_aud"]["keys"][0]["key_id"], reason="audit finished")
    assert e.value.code == "field_invalid"
    _act(cs, sid, "member.revoke", key_id=members["u_aud"]["keys"][0]["key_id"], reason="user_left", justification="audit finished")
    members = {m["user_id"]: m for m in _act(cs, sid, "members")["result"]["members"]}
    assert members["u_aud"]["live"] is False
    assert verify_case(root / "case").outcome != FAIL


def test_backup_restore_and_data_protection(ws):
    """Covers: T-UI-010"""
    root, cs, open_as, keys = ws
    sid = open_as("u_lead")["session"]
    sha = _act(cs, sid, "ingest", paths=[str(root / "evidence" / "a.txt")])["result"]["added"][0]["sha256"]
    _act(cs, sid, "dp.lawful_basis", controller="Example Unit", regime="UK GDPR", basis="legal obligation", purpose="investigation",
         justification="recorded at opening")
    _act(cs, sid, "dp.retention", rules=[{"role": "original", "keep_days": 365, "basis": "policy"}], justification="one year")
    _act(cs, sid, "dp.restrict", objects=[sha], justification="a bystander's details")
    st = _act(cs, sid, "dp.state")["result"]
    assert st["restricted"] == [sha] and st["lawful_basis"]["regime"] == "UK GDPR" and st["due"] == []
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "backup", out=str(root / "b.gwbackup"), passphrase="short")
    assert e.value.code == "passphrase_short"
    r = _act(cs, sid, "backup", out=str(root / "b.gwbackup"), passphrase="backup pass phrase")["result"]
    assert Path(r["path"]).is_file()
    cs.close({"session": sid})
    with pytest.raises(api.ApiError) as e:
        api.case_restore({"backup": str(root / "b.gwbackup"), "dest": str(root / "restored"), "passphrase": "wrong pass phrase"})
    assert e.value.code == "restore_failed"
    out = api.case_restore({"backup": str(root / "b.gwbackup"), "dest": str(root / "restored"), "passphrase": "backup pass phrase"})
    assert out["outcome"] != FAIL and Path(out["path"]).joinpath("ledger", "ledger.jsonl").is_file()
    # an investigator may not use the data-protection tools
    inv = open_as("u_inv")
    assert "data_protection" not in inv["allowed"]
    with pytest.raises(api.ApiError) as e:
        _act(cs, inv["session"], "dp.restrict", objects=[sha], justification="trying")
    assert e.value.code == "role_denied"


def test_native_dialogs_only_in_the_program_window():
    """Covers: T-UI-010"""
    with pytest.raises(api.ApiError) as e:
        api.native_pick({"kind": "open"}, None)
    assert e.value.code == "not_native"
    pytest.importorskip("webview")

    class Window:
        def __init__(self, answer):
            self.answer, self.calls = answer, []

        def create_file_dialog(self, dtype, **kw):
            self.calls.append((dtype, kw))
            return self.answer
    w = Window(("C:/cases/a.jpg", "C:/cases/b.jpg"))
    assert api.native_pick({"kind": "open_many"}, w)["paths"] == ["C:/cases/a.jpg", "C:/cases/b.jpg"]
    assert w.calls[0][1]["allow_multiple"] is True
    import webview
    if hasattr(webview, "FileDialog"):                   # the real dialog kinds, not just names
        assert w.calls[0][0] in list(webview.FileDialog)
    assert api.native_pick({"kind": "folder"}, Window(None))["paths"] == []
    assert api.native_pick({"kind": "save", "filename": "b.gwbackup"}, Window("C:/b.gwbackup"))["paths"] == ["C:/b.gwbackup"]
    with pytest.raises(api.ApiError):
        api.native_pick({"kind": "format c:"}, w)
