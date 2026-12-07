"""Integration review after Phase 9: how the Phase 9 features work with each other and with earlier parts.

Covers: T-VAULT-009, T-PLAT-001, T-PLAT-003, T-PLAT-004, T-DP-001, T-UI-009

Each test is a regression test for a defect found in the review (0.11.1):
- closing a case left its vault's key in memory, so an encrypted case stayed readable after "Close";
- the interface reported an encrypted, unopened case as having no claims, and its report as a raw error;
- a backup of a server-mode case restored to a folder that shared the original's database rows, and could
  never be opened;
- an investigator's image redaction recorded the redacted copy and then failed to restrict the original;
- anyone but a case lead could take restricted objects out in a backup, a replica or a custody transfer;
- a refused backup or export still left its files on disk (and a replica would have uploaded under object
  lock before the refusal).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint_verifier.verify import FAIL

pytest.importorskip("pyrage")
VAULT_PASS = "vault pass phrase"
PG = os.environ.get("GEOWORK_TEST_PG_DSN")


def _files(tmp_path):
    from PIL import Image
    Image.new("RGB", (40, 30), (10, 20, 30)).save(tmp_path / "p.png")
    (tmp_path / "a.txt").write_text("bystander's personal details", encoding="utf-8")
    (tmp_path / "b.txt").write_text("ordinary evidence", encoding="utf-8")


def test_closing_a_case_forgets_its_vault_key(tmp_path):
    """Covers: T-VAULT-009"""
    from geoworkosint.vault import VaultLocked, WrongPassphrase, _UNLOCKED, vault_decryptor
    _files(tmp_path)
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Key held only while open", a, "A", vault_passphrase=VAULT_PASS) as c:
        c.ingest(tmp_path / "b.txt")
        assert vault_decryptor(tmp_path / "c") is not None
    with pytest.raises(VaultLocked):
        vault_decryptor(tmp_path / "c")
    # two open cases on one folder: the key stays until the last one closes
    one = Case.open(tmp_path / "c", a, vault_passphrase=VAULT_PASS)
    two = Case.open(tmp_path / "c", a, vault_passphrase=VAULT_PASS)
    one.close()
    assert vault_decryptor(tmp_path / "c") is not None
    two.close()
    with pytest.raises(VaultLocked):
        vault_decryptor(tmp_path / "c")
    # a failed open leaves nothing unlocked
    with pytest.raises(WrongPassphrase):
        Case.open(tmp_path / "c", a, vault_passphrase="not the passphrase")
    with pytest.raises(PermissionError):
        Case.open(tmp_path / "c", Signer.generate("u_x"), vault_passphrase=VAULT_PASS)
    assert str((tmp_path / "c").resolve()) not in _UNLOCKED


def test_interface_on_a_locked_encrypted_case(tmp_path):
    """Covers: T-UI-009"""
    from geoworkosint.ui import api
    _files(tmp_path)
    a = Signer.generate("u_a")
    a.save(tmp_path / "a.pem", "key pass phrase")
    with Case.create(tmp_path / "c", "Locked case", a, "A", vault_passphrase=VAULT_PASS) as c:
        c.ingest(tmp_path / "b.txt")
    r = api.case_inspect({"path": str(tmp_path / "c")})
    assert r["vault_locked"] is True and r["reason_error"] is None
    cs = api.CaseSessions()
    key = {"file": str(tmp_path / "a.pem"), "user_id": "u_a", "passphrase": "key pass phrase"}
    for vp in (None, "not the passphrase"):
        with pytest.raises(api.ApiError) as e:
            cs.open({"path": str(tmp_path / "c"), "key": key, "vault_passphrase": vp})
        assert e.value.code == "vault_passphrase"
    r = cs.open({"path": str(tmp_path / "c"), "key": key, "vault_passphrase": VAULT_PASS})
    assert cs.state(r)["state"]["vault_locked"] is False
    cs.close(r)
    assert api.case_inspect({"path": str(tmp_path / "c")})["vault_locked"] is True


def test_redaction_by_an_investigator_is_refused_before_anything_is_written(tmp_path):
    """Covers: T-DP-001"""
    from geoworkosint import dp
    _files(tmp_path)
    lead, inv = Signer.generate("u_lead"), Signer.generate("u_inv")
    with Case.create(tmp_path / "c", "Redaction roles", lead, "Lead") as c:
        c.add_key(inv.public_key_hex, "u_inv", "Inv", "investigator", roles=["investigator"])
        pic = c.ingest(tmp_path / "p.png")["outputs"][0]["sha256"]
    with Case.open(tmp_path / "c", inv) as c:
        before = len(list(c.store.events()))
        with pytest.raises(PermissionError, match="case lead"):
            dp.redact_image(c, pic, [[0, 0, 5, 5]], "privacy redaction")
        assert len(list(c.store.events())) == before
        r = dp.redact_image(c, pic, [[0, 0, 5, 5]], "privacy redaction", restrict_original=False)
        assert r["event"]["type"] == "derive" and pic not in dp.restricted(c.case_dir)


def test_restricted_objects_leave_the_case_only_with_a_case_lead(tmp_path):
    """Covers: T-PLAT-001, T-DP-001"""
    from geoworkosint import dp
    from geoworkosint.backup import backup_case
    from geoworkosint.custody import export_bundle as transfer_bundle
    from geoworkosint.report.export import export_bundle
    _files(tmp_path)
    lead, inv = Signer.generate("u_lead"), Signer.generate("u_inv")
    with Case.create(tmp_path / "c", "Restricted stays in", lead, "Lead") as c:
        c.add_key(inv.public_key_hex, "u_inv", "Inv", "investigator", roles=["investigator"])
        sha = c.ingest(tmp_path / "a.txt")["outputs"][0]["sha256"]
        c.ingest(tmp_path / "b.txt")
        dp.restrict(c, [sha], "personal data of a bystander")
    with Case.open(tmp_path / "c", inv) as c:
        before = len(list(c.store.events()))
        with pytest.raises(PermissionError, match="restricted"):
            backup_case(c, tmp_path / "inv.gwbackup", passphrase="investigator pass phrase")
        with pytest.raises(PermissionError, match="restricted"):
            transfer_bundle(c, tmp_path / "inv.gwbundle", mode="copy")
        with pytest.raises(PermissionError, match="restricted"):
            export_bundle(c, tmp_path / "inv-bundle", include_restricted=True)
        assert not (tmp_path / "inv.gwbackup").exists() and not (tmp_path / "inv.gwbundle").exists()
        assert not (tmp_path / "inv-bundle").exists()
        assert len(list(c.store.events())) == before                  # nothing recorded either
        out = export_bundle(c, tmp_path / "plain-bundle")             # restricted objects stay behind
        assert sha not in out["manifest"]["objects"]["included"]
    with Case.open(tmp_path / "c", lead) as c:
        assert backup_case(c, tmp_path / "lead.gwbackup", passphrase="lead pass phrase here").path.is_file()


def test_refused_replica_uploads_nothing(tmp_path):
    """Covers: T-PLAT-004"""
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    from geoworkosint import dp
    from geoworkosint.replica import replicate
    _files(tmp_path)
    lead, inv = Signer.generate("u_lead"), Signer.generate("u_inv")
    with Case.create(tmp_path / "c", "Replica roles", lead, "Lead") as c:
        c.add_key(inv.public_key_hex, "u_inv", "Inv", "investigator", roles=["investigator"])
        sha = c.ingest(tmp_path / "a.txt")["outputs"][0]["sha256"]
        dp.restrict(c, [sha], "personal data of a bystander")
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="eu-west-2")
        s3.create_bucket(Bucket="geowork-evidence", CreateBucketConfiguration={"LocationConstraint": "eu-west-2"},
                         ObjectLockEnabledForBucket=True)
        with Case.open(tmp_path / "c", inv) as c:
            with pytest.raises(PermissionError, match="restricted"):
                replicate(c, "geowork-evidence", retention_days=1, client=s3)
        assert s3.list_objects_v2(Bucket="geowork-evidence").get("KeyCount", 0) == 0


def test_backup_of_an_encrypted_case_restores_and_relocks(tmp_path):
    """Covers: T-PLAT-003, T-VAULT-009"""
    from geoworkosint.backup import backup_case, restore_case
    from geoworkosint.vault import VaultLocked, vault_decryptor
    _files(tmp_path)
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Backup and lock", a, "A", vault_passphrase=VAULT_PASS) as c:
        c.ingest(tmp_path / "b.txt")
        backup_case(c, tmp_path / "b.gwbackup", passphrase="backup pass phrase")
    r = restore_case(tmp_path / "b.gwbackup", tmp_path / "r", passphrase="backup pass phrase", signer=a, vault_passphrase=VAULT_PASS)
    assert r["outcome"] != FAIL and r["event"]["type"] == "backup.restore" and "standalone" not in r
    with pytest.raises(VaultLocked):
        vault_decryptor(tmp_path / "r")


@pytest.mark.skipif(not PG, reason="set GEOWORK_TEST_PG_DSN to a PostgreSQL database to run server-mode tests")
def test_server_mode_backup_restores_as_a_standalone_copy(tmp_path, monkeypatch):
    """Covers: T-PLAT-003, T-PLAT-004"""
    pytest.importorskip("pg8000")
    from geoworkosint.backup import BackupError, backup_case, restore_case
    from geoworkosint.ledger import LedgerStore
    monkeypatch.setenv("GEOWORK_PG", PG)
    _files(tmp_path)
    a = Signer.generate("u_a")
    with Case.create(tmp_path / "c", "Server backup", a, "A", server_dsn_env="GEOWORK_PG", vault_passphrase=VAULT_PASS) as c:
        c.ingest(tmp_path / "b.txt")
        backup_case(c, tmp_path / "b.gwbackup", passphrase="backup pass phrase")
        c.checkpoint()                                    # the original moves on after the backup
        original = len(list(c.store.events()))
    # the database still holds the case, so it cannot be restored into it
    with pytest.raises(BackupError, match="standalone"):
        restore_case(tmp_path / "b.gwbackup", tmp_path / "into-db", passphrase="backup pass phrase", server_dsn_env="GEOWORK_PG")
    assert not (tmp_path / "into-db").exists()
    r = restore_case(tmp_path / "b.gwbackup", tmp_path / "r", passphrase="backup pass phrase", signer=a, vault_passphrase=VAULT_PASS)
    assert r["standalone"] is True and not (tmp_path / "r" / "ledger" / "server.json").exists()
    with Case.open(tmp_path / "r", a, vault_passphrase=VAULT_PASS) as rc:
        assert isinstance(rc.store, LedgerStore)
        rc.ingest(tmp_path / "a.txt")                     # the copy writes to its own ledger...
        assert rc.verify().outcome != FAIL
    with Case.open(tmp_path / "c", a, vault_passphrase=VAULT_PASS) as c:
        assert len(list(c.store.events())) == original    # ...and the original is untouched


def test_verifier_flags_a_whole_case_copy_of_restricted_objects(tmp_path, monkeypatch):
    """Covers: T-PLAT-001"""
    from geoworkosint import dp
    from geoworkosint.backup import backup_case
    from geoworkosint_verifier.verify import verify_case
    _files(tmp_path)
    lead, inv = Signer.generate("u_lead"), Signer.generate("u_inv")
    with Case.create(tmp_path / "c", "Verifier role rule", lead, "Lead") as c:
        c.add_key(inv.public_key_hex, "u_inv", "Inv", "investigator", roles=["investigator"])
        sha = c.ingest(tmp_path / "a.txt")["outputs"][0]["sha256"]
        dp.restrict(c, [sha], "personal data of a bystander")
    # another copy of the software, without the check, records the backup anyway
    monkeypatch.setattr(Case, "require", lambda self, *a, **k: None)
    with Case.open(tmp_path / "c", inv) as c:
        backup_case(c, tmp_path / "inv.gwbackup", passphrase="investigator pass phrase")
    monkeypatch.undo()
    r = verify_case(tmp_path / "c")
    assert r.outcome == FAIL and "role-denied" in r.codes(FAIL)
