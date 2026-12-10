"""Phase 9 (work package 9.9): writing to a case from the interface, behind roles.

Covers: T-UI-009

Three people open the same synthetic case through the local server with their own keys: the author drafts
and submits a claim and records measurements on a picture, a reviewer reviews it, an auditor may only take
notes. Everything is signed by whoever opened the case, refused where their role does not allow it, and the
case verifies at the end. Keys and passphrases never appear in a response or in the ledger.
"""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from geoworkosint.case import Case
from geoworkosint.infer.record import record_model_run
from geoworkosint.keys import Signer
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_any
from geoworkosint.ui import server
from geoworkosint_verifier.verify import PASS, verify_case

PASSES = {"u_author": "author pass phrase", "u_rev": "reviewer pass phrase", "u_aud": "auditor pass phrase"}


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    pytest.importorskip("PIL")
    from PIL import Image
    root = tmp_path_factory.mktemp("uiwrite")
    keys = {u: Signer.generate(u) for u in PASSES}
    for u, k in keys.items():
        k.save(root / f"{u}.pem", PASSES[u])
    sc = generate("acoustic", 3)
    (root / "scenario.json").write_bytes(sc.to_bytes())
    Image.new("RGB", (64, 48), (90, 120, 150)).save(root / "picture.png")
    with Case.create(root / "case", "Interface writing (invented data)", keys["u_author"], "Author") as c:
        c.add_key(keys["u_rev"].public_key_hex, "u_rev", "Reviewer", "second analyst", roles=["reviewer"])
        c.add_key(keys["u_aud"].public_key_hex, "u_aud", "Auditor", "audit of the case", roles=["auditor"])
        s = c.ingest(root / "scenario.json")["outputs"][0]["sha256"]
        c.ingest(root / "picture.png")
        run = record_model_run(c, infer_any(sc), parents=[s])["model_run"]["id"]
    srv = server.AppServer(server.find_port(18871))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, srv, run
    srv.shutdown()
    srv.server_close()


def _post(srv, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=120)
    conn.request("POST", "/api/" + path, body=json.dumps(body).encode(),
                 headers={"Content-Type": "application/json", server.TOKEN_HEADER: srv.token, "Host": f"127.0.0.1:{srv.server_address[1]}"})
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    assert not any(p.encode() in raw for p in PASSES.values()), "a passphrase came back in a response"
    return r.status, json.loads(raw)


def _open(srv, root, user, passphrase=None):
    return _post(srv, "session/open", {"path": str(root / "case"),
                                       "key": {"file": str(root / f"{user}.pem"), "user_id": user, "passphrase": passphrase or PASSES[user]}})


def test_write_workflows_behind_roles(setup):
    """Covers: T-UI-009"""
    root, srv, run = setup
    assert _open(srv, root, "u_author", "wrong")[1]["error"] == "key_unusable"
    status, body = _post(srv, "session/open", {"path": str(root / "case"), "key": {}})
    assert status == 400 and body["error"] == "key_missing"

    # the author drafts a claim, submits it and records measurements on a picture
    status, a = _open(srv, root, "u_author")
    assert status == 200 and a["user_id"] == "u_author" and "case_lead" in a["roles"] and "claim" in a["allowed"]
    sid = a["session"]
    assert _open(srv, root, "u_author")[1]["error"] == "case_open_already"
    assert _post(srv, "session/runs", {"session": sid})[1]["result"]["runs"] == [run]
    status, r = _post(srv, "session/claim.create", {"session": sid, "statement": "The source lay within the 95 per cent region.",
                                                    "band": "likely", "runs": [run], "justification": "first draft"})
    assert status == 200, r
    claim = r["result"]["claim"]
    assert [c["status"] for c in r["state"]["claims"]] == ["draft"]
    assert _post(srv, "session/claim.submit", {"session": sid, "claim": claim})[0] == 200
    assert _post(srv, "session/review", {"session": sid, "claim": claim, "outcome": "approved"})[1]["error"] == "same_person"
    status, m = _post(srv, "media/open", {"path": str(root / "picture.png")})
    assert status == 200, m
    item = {"tool": "stated_time", "unix_s": "1780000000", "sigma_s": "60", "source": "stated"}
    status, rec = _post(srv, "session/measurements", {"session": sid, "id": m["id"], "lens": None, "items": [item],
                                                      "justification": "time stated on the picture"})
    assert status == 200 and rec["count"] == 1, rec
    assert _post(srv, "session/note", {"session": sid})[1]["error"] == "field_missing"
    assert _post(srv, "session/close", {"session": sid})[1]["closed"] is True
    assert _post(srv, "session/state", {"session": sid})[0] == 404

    # the reviewer may review but not write claims
    status, b = _open(srv, root, "u_rev")
    assert b["roles"] == ["reviewer"] and "claim" not in b["allowed"] and "review" in b["allowed"]
    status, r = _post(srv, "session/claim.create", {"session": b["session"], "statement": "x", "band": "likely", "runs": [run]})
    assert status == 403 and r["error"] == "role_denied"
    status, r = _post(srv, "session/review", {"session": b["session"], "claim": claim, "outcome": "approved", "justification": "checked"})
    assert status == 200, r
    _post(srv, "session/close", {"session": b["session"]})

    # the auditor may note but not finalise
    status, c = _open(srv, root, "u_aud")
    assert c["roles"] == ["auditor"] and c["allowed"] == ["checkpoint", "history", "members", "note"]
    assert _post(srv, "session/note", {"session": c["session"], "text": "Audit visit; nothing to add."})[0] == 200
    status, r = _post(srv, "session/finalise", {"session": c["session"], "claim": claim})
    assert status == 403 and r["error"] in ("role_denied", "not_author"), r
    _post(srv, "session/close", {"session": c["session"]})

    # the author finalises and exports
    sid = _open(srv, root, "u_author")[1]["session"]
    status, r = _post(srv, "session/finalise", {"session": sid, "claim": claim, "justification": "approved by the reviewer"})
    assert status == 200 and [x["status"] for x in r["state"]["claims"]] == ["final"]
    status, r = _post(srv, "session/export", {"session": sid, "out": str(root / "bundle"), "profile": "standard"})
    assert status == 200 and Path(r["result"]["out"]).joinpath("manifest.json").is_file(), r
    _post(srv, "session/close", {"session": sid})

    report = verify_case(root / "case")
    assert report.outcome == PASS, report.to_text()
    ledger = (root / "case" / "ledger" / "ledger.jsonl").read_text(encoding="utf-8")
    assert not any(p in ledger for p in PASSES.values())
    signers = [json.loads(line)["actor"]["user_id"] for line in ledger.splitlines()]
    assert {"u_author", "u_rev", "u_aud"} <= set(signers)


def test_sessions_close_with_the_server(tmp_path):
    """Covers: T-UI-009"""
    k = Signer.generate("u_x")
    k.save(tmp_path / "k.pem", "pass phrase x")
    Case.create(tmp_path / "case", "Closing", k, "X").close()
    from geoworkosint.ui.api import CaseSessions
    cs = CaseSessions()
    r = cs.open({"path": str(tmp_path / "case"), "key": {"file": str(tmp_path / "k.pem"), "user_id": "u_x", "passphrase": "pass phrase x"}})
    cs.close_all()
    # the case can be opened again at once, so its ledger was released
    Case.open(tmp_path / "case", k).close()
    with pytest.raises(Exception):
        cs.state({"session": r["session"]})
