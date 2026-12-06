"""Phase 9 (work packages 9.1 and 9.2): the PostgreSQL ledger (server mode), write-once replicas in object-lock
storage, transparency-log receipts and OpenTimestamps anchoring.

Covers: T-PLAT-004, T-LEDGER-014, T-LEDGER-015

The PostgreSQL tests run when ``GEOWORK_TEST_PG_DSN`` names a database (CI starts one); the replica tests use
an S3 emulator (moto); OpenTimestamps uses a stand-in for the ots program, since the public calendars cannot
be reached in tests.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import threading
import uuid
from pathlib import Path

import pytest

from geoworkosint.case import Case, CaseError
from geoworkosint.keys import Signer
from geoworkosint_verifier.verify import FAIL, PASS, WARN, verify_case

PG = os.environ.get("GEOWORK_TEST_PG_DSN")


def _f(tmp_path, name="a.txt", text="evidence"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


# --------------------------------------------------------------------------- PostgreSQL ledger
@pytest.mark.skipif(not PG, reason="set GEOWORK_TEST_PG_DSN to a PostgreSQL database to run server-mode tests")
def test_server_ledger_shared_by_two_machines(tmp_path, monkeypatch):
    """Covers: T-PLAT-004"""
    pytest.importorskip("pg8000")
    monkeypatch.setenv("GEOWORK_PG", PG)
    a, b = Signer.generate("u_a"), Signer.generate("u_b")
    c = Case.create(tmp_path / "case", "Server mode", a, "A", server_dsn_env="GEOWORK_PG")
    c.add_key(b.public_key_hex, "u_b", "B", "second analyst")
    assert not (tmp_path / "case" / "ledger" / "ledger.sqlite").exists()
    settings = json.loads((tmp_path / "case" / "ledger" / "server.json").read_text())
    assert settings["dsn_env"] == "GEOWORK_PG" and "postgresql://" not in json.dumps(settings)   # no secret in the folder
    # a second machine opens the same case and writes; both see one sequence
    cb = Case.open(tmp_path / "case", b)
    cb.ingest(_f(tmp_path, "b.txt", "from b"))
    c.ingest(_f(tmp_path, "a2.txt", "from a"))
    assert [e["seq"] for e in cb.store.events()] == list(range(4))
    assert [e["type"] for e in c.store.events()][-2:] == ["ingest", "ingest"]
    cb.close()
    c.close()
    r = verify_case(tmp_path / "case")
    assert r.outcome == PASS, r.to_text()
    assert "server-ledger" in r.codes()
    # the table refuses changes, and a mirror rewritten behind the database's back is noticed
    from geoworkosint.server_store import TABLE, _connect
    con = _connect(PG)
    with pytest.raises(Exception, match="append-only"):
        con.run(f"UPDATE {TABLE} SET body = body WHERE case_id = :c", c=settings["case_id"])
    con.close()
    mirror = tmp_path / "case" / "ledger" / "ledger.jsonl"
    lines = mirror.read_bytes().split(b"\n")
    mirror.write_bytes(b"\n".join(lines[:-2]) + b"\n")
    with pytest.raises(CaseError, match="disagree"):
        Case.open(tmp_path / "case", a)


# --------------------------------------------------------------------------- object-lock replica
def test_object_lock_replica(tmp_path):
    """Covers: T-PLAT-004"""
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    from geoworkosint.replica import ReplicaError, check_replica, replicate
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="eu-west-2")
        s3.create_bucket(Bucket="geowork-evidence", CreateBucketConfiguration={"LocationConstraint": "eu-west-2"},
                         ObjectLockEnabledForBucket=True)
        s3.create_bucket(Bucket="plain-bucket", CreateBucketConfiguration={"LocationConstraint": "eu-west-2"})
        a = Signer.generate("u_a")
        c = Case.create(tmp_path / "case", "Replica", a, "A")
        sha = c.ingest(_f(tmp_path))["outputs"][0]["sha256"]
        with pytest.raises(ReplicaError):
            replicate(c, "plain-bucket", client=s3)
        r = replicate(c, "geowork-evidence", retention_days=30, client=s3)
        assert r["sent"] == 1 and r["event"]["params"]["format"] == "geoworkosint/object-lock-replica/v1"
        assert replicate(c, "geowork-evidence", retention_days=30, client=s3)["already_there"] == 1
        head = s3.head_object(Bucket="geowork-evidence", Key=f"geowork/objects/{sha}")
        assert head["ObjectLockMode"] == "COMPLIANCE"
        with pytest.raises(Exception):
            s3.delete_object(Bucket="geowork-evidence", Key=f"geowork/objects/{sha}", VersionId=head["VersionId"])
        c.close()
        assert check_replica(tmp_path / "case", "geowork-evidence", r["manifest_key"], client=s3) == []
        # rewriting the case's ledger after replication is noticed against the replica
        mirror = tmp_path / "case" / "ledger" / "ledger.jsonl"
        mirror.write_bytes(mirror.read_bytes().replace(b'"Replica"', b'"Rewritten"', 1))
        assert any("rewritten" in p for p in check_replica(tmp_path / "case", "geowork-evidence", r["manifest_key"], client=s3))
    assert verify_case(tmp_path / "case").outcome == FAIL


# --------------------------------------------------------------------------- transparency log
def test_transparency_receipts(tmp_path):
    """Covers: T-LEDGER-015"""
    from geoworkosint.transparency import HTTPTransparencyProvider, TransparencyLog, TransparencyProvider, serve
    log_key = Signer.generate("transparency-log")
    log = TransparencyLog(tmp_path / "log.sqlite", log_key)
    a = Signer.generate("u_a")
    c = Case.create(tmp_path / "case", "Receipts", a, "A")
    c.ingest(_f(tmp_path))
    ev = c.anchor(TransparencyProvider(log))
    assert ev["params"]["status"] == "ok" and ev["params"]["provider"] == f"transparency:{log.log_id}"
    # over HTTP, as in server mode; the client checks the receipt before recording it
    srv = serve(log, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c.ingest(_f(tmp_path, "b.txt", "more"))
        ev2 = c.anchor(HTTPTransparencyProvider(f"http://127.0.0.1:{srv.server_address[1]}", log.public_key_hex))
        assert ev2["params"]["status"] == "ok"
        wrong = HTTPTransparencyProvider(f"http://127.0.0.1:{srv.server_address[1]}", Signer.generate("x").public_key_hex)
        ev3 = c.anchor(wrong)
        assert ev3["params"]["status"] == "failed" and "invalid receipt" in ev3["params"]["error"]
    finally:
        srv.shutdown()
    c.close()
    assert log.size() == 3
    trusted = {log.log_id: log.public_key_hex}
    r = verify_case(tmp_path / "case", log_keys=trusted)
    assert "receipt-verified" in r.codes() and r.facts["anchored_events"] > 0
    assert "receipt-unchecked" in verify_case(tmp_path / "case").codes(WARN)
    # a receipt from another log key, or for another checkpoint, fails
    other = Signer.generate("other-log")
    assert "receipt-unchecked" in verify_case(tmp_path / "case", log_keys={other.key_id: other.public_key_hex}).codes(WARN)
    from geoworkosint_verifier.receipts import check_receipt
    receipt = json.loads(base64.b64decode(ev["params"]["token_b64"]))
    assert check_receipt(receipt, b"another statement", trusted)[0] == "bad"
    receipt["signature"] = "00" * 64
    assert check_receipt(receipt, b"x", trusted)[0] == "bad"
    from geoworkosint_verifier.verify import main
    assert main([str(tmp_path / "case"), "--log-key", log.public_key_hex]) in (0, 2)


# --------------------------------------------------------------------------- OpenTimestamps
FAKE_OTS = """import sys, hashlib, pathlib
cmd, name = sys.argv[1], sys.argv[2]
if cmd == "stamp":
    data = pathlib.Path(name).read_bytes()
    pathlib.Path(name + ".ots").write_bytes(b"FAKEOTS" + hashlib.sha256(data).digest())
elif cmd == "verify":
    proof = pathlib.Path(name).read_bytes()
    data = pathlib.Path(name[:-4]).read_bytes()
    ok = proof == b"FAKEOTS" + hashlib.sha256(data).digest()
    print("Success! Bitcoin block 900000 attests existence" if ok else "Bad attestation")
    sys.exit(0 if ok else 1)
"""


def test_opentimestamps_anchor_through_the_ots_program(tmp_path):
    """Covers: T-LEDGER-014"""
    from geoworkosint.anchor import OpenTimestampsProvider, verify_opentimestamps
    script = tmp_path / "fake_ots.py"
    script.write_text(FAKE_OTS, encoding="utf-8")
    if os.name == "nt":
        ots = tmp_path / "ots.bat"
        ots.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        ots = tmp_path / "ots"
        ots.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        ots.chmod(0o755)
    prov = OpenTimestampsProvider(str(ots))
    a = Signer.generate("u_a")
    c = Case.create(tmp_path / "case", "OTS", a, "A")
    c.ingest(_f(tmp_path))
    ev = c.anchor(prov)
    assert ev["params"]["status"] == "ok" and ev["params"]["provider"] == "opentimestamps"
    missing = c.anchor(OpenTimestampsProvider(str(tmp_path / "no-such-ots")))
    assert missing["params"]["status"] == "failed"
    c.close()
    ok, out = verify_opentimestamps(tmp_path / "case", ev["seq"], prov)
    assert ok and "attests" in out
    r = verify_case(tmp_path / "case")
    assert "anchor-ots-unchecked" in r.codes(WARN) and "anchor-failed" in r.codes(WARN)
