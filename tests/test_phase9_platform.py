"""Phase 9 (work package 9.3): roles, keys in the operating system's credential store, encryption at rest,
and encrypted backup with verified restore.

Covers: T-PLAT-001, T-PLAT-002, T-PLAT-003, T-VAULT-009
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from geoworkosint import reason
from geoworkosint.case import Case, CaseError
from geoworkosint.keys import KEYRING_SERVICE, Signer
from geoworkosint.reason.review import finalise, review
from geoworkosint.vault import IntegrityError, VaultLocked, lock
from geoworkosint_verifier.verify import FAIL, PASS, WARN, verify_case

pytest.importorskip("pyrage")


def _file(tmp_path, name="a.txt", text="evidence"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


# --------------------------------------------------------------------------- roles
@pytest.fixture
def team(tmp_path):
    lead, inv, rev, aud = (Signer.generate(u) for u in ("u_lead", "u_inv", "u_rev", "u_aud"))
    c = Case.create(tmp_path / "case", "Roles", lead, "Lead")
    c.add_key(inv.public_key_hex, "u_inv", "Investigator", "joins the case")                       # default roles
    c.add_key(rev.public_key_hex, "u_rev", "Reviewer", "reviews only", roles=["reviewer"])
    c.add_key(aud.public_key_hex, "u_aud", "Auditor", "audits the case", roles=["auditor"])
    sha = c.ingest(_file(tmp_path))["outputs"][0]["sha256"]
    c.close()
    return {"dir": tmp_path / "case", "lead": lead, "inv": inv, "rev": rev, "aud": aud, "sha": sha, "tmp": tmp_path}


def test_roles_are_enforced_when_recording(team):
    """Covers: T-PLAT-001"""
    d = team["dir"]
    with Case.open(d, team["lead"]) as c:
        assert c.roles_of("u_lead") == ["case_lead", "investigator", "reviewer"]
        assert c.roles_of("u_inv") == ["investigator", "reviewer"]
        assert c.roles_of("u_aud") == ["auditor"]
    with Case.open(d, team["aud"]) as c:
        with pytest.raises(PermissionError, match="ingest needs"):
            c.ingest(_file(team["tmp"], "b.txt", "more"))
        c.read_for_analysis(team["sha"], "audit")                 # an auditor may read (logged) and note
        c.note("audit started")
    with Case.open(d, team["inv"]) as c:
        c.ingest(_file(team["tmp"], "c.txt", "found"))
        with pytest.raises(PermissionError, match="tombstone needs"):
            c.tombstone(team["sha"], "removing evidence", "u_inv")
        with pytest.raises(PermissionError, match="another person's key"):
            c.add_key(Signer.generate("u_x").public_key_hex, "u_x", "X", "an unknown person")
        with pytest.raises(PermissionError, match="role.set needs"):
            c.set_roles("u_aud", ["investigator"], "promoting the auditor")
        with pytest.raises(PermissionError, match="config.change needs"):
            c.change_config("x", None, "y", "a setting")
    with Case.open(d, team["lead"]) as c:
        with pytest.raises(CaseError, match="without a case lead"):
            c.set_roles("u_lead", ["investigator"], "stepping down as lead")
        c.set_roles("u_inv", ["case_lead", "investigator"], "second lead for leave cover")
        c.set_roles("u_lead", ["investigator"], "hands the lead to the investigator")
        with pytest.raises(PermissionError):
            c.set_roles("u_aud", ["read_only"], "no longer lead")
    r = verify_case(d)
    assert r.outcome == PASS, r.to_text()


def test_verifier_finds_events_outside_a_role(team, monkeypatch):
    """Covers: T-PLAT-001"""
    d2 = team["tmp"] / "forged"
    shutil.copytree(team["dir"], d2)
    from geoworkosint_verifier.roles import RoleBook
    with Case.open(d2, team["aud"]) as c:
        monkeypatch.setattr(RoleBook, "denied", lambda self, ev, ku: None)     # a writer that ignores roles
        c.ingest(_file(team["tmp"], "z.txt", "planted"))
    monkeypatch.undo()
    r = verify_case(d2)
    assert r.outcome == FAIL and "role-denied" in r.codes(FAIL)


def test_review_and_finalise_follow_roles(team, tmp_path):
    """Covers: T-PLAT-001"""
    from geoworkosint.infer.record import record_model_run
    from geoworkosint.sim import generate
    from geoworkosint.sim.calibration import infer_any
    d = team["dir"]
    with Case.open(d, team["inv"]) as c:
        sc = generate("solar", 2)
        f = tmp_path / "s.json"
        f.write_bytes(sc.to_bytes())
        s = c.ingest(f)["outputs"][0]["sha256"]
        rid = record_model_run(c, infer_any(sc), parents=[s])["model_run"]["id"]
        cid = reason.create_claim(c, "Within the 95 per cent region.", "almost_certain", [rid],
                                  basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, cid)
    with Case.open(d, team["aud"]) as c:
        with pytest.raises(PermissionError, match="only a reviewer"):
            review(c, cid, "approved", "")
    with Case.open(d, team["rev"]) as c:
        review(c, cid, "approved", "")
        with pytest.raises(reason.ClaimError) as e:
            finalise(c, cid)
        assert e.value.code == "reviewer_finalising"
    with Case.open(d, team["lead"]) as c:          # a case lead who is not the author may finalise
        finalise(c, cid)
    assert verify_case(d).outcome == PASS


# --------------------------------------------------------------------------- credential store
class MemoryKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, name):
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self.store[(service, name)] = value

    def delete_password(self, service, name):
        del self.store[(service, name)]


def test_keys_in_the_credential_store_and_rotation(tmp_path):
    """Covers: T-PLAT-002"""
    kr = MemoryKeyring()
    a = Signer.generate("u_a")
    kid = a.save_to_keyring(backend=kr)
    assert kr.get_password(KEYRING_SERVICE, kid).startswith("u_a\n-----BEGIN PRIVATE KEY-----")
    with pytest.raises(FileExistsError):
        a.save_to_keyring(backend=kr)
    assert Signer.load_from_keyring(kid, backend=kr).public_key_hex == a.public_key_hex
    b = Signer.generate("u_b")
    b.save_to_keyring("a long passphrase here", backend=kr)
    assert "ENCRYPTED" in kr.get_password(KEYRING_SERVICE, b.key_id)
    with pytest.raises(ValueError):
        Signer.load_from_keyring(b.key_id, "wrong passphrase!!", backend=kr)
    assert Signer.load_from_keyring(b.key_id, "a long passphrase here", backend=kr).key_id == b.key_id
    Signer.delete_from_keyring(kid, backend=kr)
    with pytest.raises(KeyError):
        Signer.load_from_keyring(kid, backend=kr)
    # rotation: the new key is introduced, the old one revoked, and work continues with the new one
    c = Case.create(tmp_path / "case", "Rotation", a, "A")
    new = Signer.generate("u_a")
    ev = c.rotate_key(new, "scheduled rotation")
    assert ev["params"] == {"key_id": a.key_id, "reason": "superseded"} and ev["actor"]["key_id"] == new.key_id
    c.ingest(_file(tmp_path))
    assert c.roles_of("u_a") == ["case_lead", "investigator", "reviewer"]
    c.close()
    with pytest.raises(PermissionError):
        Case.open(tmp_path / "case", a)
    assert verify_case(tmp_path / "case").outcome == PASS


# --------------------------------------------------------------------------- encryption at rest
def test_encrypted_vault(tmp_path):
    """Covers: T-VAULT-009"""
    a = Signer.generate("u_a")
    pw = "correct horse battery staple"
    c = Case.create(tmp_path / "case", "Encrypted", a, "A", vault_passphrase=pw)
    sha = c.ingest(_file(tmp_path, text="secret evidence"))["outputs"][0]["sha256"]
    stored = c.vault.path_for(sha).read_bytes()
    assert stored.startswith(b"age-encryption.org/v1") and b"secret evidence" not in stored
    assert c.read_for_analysis(sha, "check") == b"secret evidence"
    assert not any(b"secret evidence" in p.read_bytes() for p in (tmp_path / "case").rglob("*") if p.is_file())
    cfg = [e for e in c.store.events() if e["type"] == "config.change"]
    assert cfg[0]["params"]["key"] == "vault_encryption"
    assert c.verify().outcome == PASS
    c.close()
    # the standalone verifier, without the key, checks presence only and says so
    r = verify_case(tmp_path / "case")
    assert r.outcome == WARN and "vault-encrypted" in r.codes(WARN)
    lock(tmp_path / "case")
    with pytest.raises(VaultLocked):
        Case.open(tmp_path / "case", a)
    with pytest.raises(ValueError, match="wrong passphrase"):
        Case.open(tmp_path / "case", a, vault_passphrase="not the passphrase at all")
    c = Case.open(tmp_path / "case", a, vault_passphrase=pw)
    from geoworkosint.inventory import build_inventory
    assert build_inventory(c.case_dir)[sha].integrity == "ok"
    # export bundles carry plaintext, so a recipient can check them without the key
    from geoworkosint.report import export_bundle
    from geoworkosint_verifier.verify import verify_bundle
    export_bundle(c, tmp_path / "bundle", profile="disclosure")
    c.close()
    assert verify_bundle(tmp_path / "bundle").outcome == PASS
    lock(tmp_path / "case")
    assert build_inventory(tmp_path / "case")[sha].integrity == "encrypted"
    # tampering with the ciphertext is found once the key is given
    from geoworkosint.vault import unlock, vault_decryptor
    p = Path(tmp_path / "case").joinpath("vault", "objects", "sha256", sha[:2], sha[2:4], sha)
    p.chmod(0o644)
    p.write_bytes(stored[:-5] + b"xxxxx")
    unlock(tmp_path / "case", pw)
    r = verify_case(tmp_path / "case", decrypt=vault_decryptor(tmp_path / "case"))
    assert r.outcome == FAIL and "object-undecryptable" in r.codes(FAIL)
    from geoworkosint.vault import Vault
    with pytest.raises(IntegrityError):
        Vault(tmp_path / "case").read_verified(sha)


# --------------------------------------------------------------------------- backup and restore
def test_backup_and_verified_restore(tmp_path):
    """Covers: T-PLAT-003"""
    from geoworkosint.backup import BackupError, backup_case, read_header, restore_case
    import pyrage
    a = Signer.generate("u_a")
    c = Case.create(tmp_path / "case", "Backed up", a, "A")
    c.ingest(_file(tmp_path, text="evidence one"))
    res = backup_case(c, tmp_path / "b1.gwbackup", passphrase="a long backup passphrase")
    assert res.event["type"] == "backup.create" and res.files >= 3
    assert b"evidence one" not in (tmp_path / "b1.gwbackup").read_bytes()
    assert read_header(tmp_path / "b1.gwbackup")["key"] == "passphrase"
    team = pyrage.x25519.Identity.generate()
    backup_case(c, tmp_path / "b2.gwbackup", recipients=[str(team.to_public())])
    c.close()
    with pytest.raises(BackupError, match="wrong passphrase"):
        restore_case(tmp_path / "b1.gwbackup", tmp_path / "r0", passphrase="not the right one!!")
    out = restore_case(tmp_path / "b1.gwbackup", tmp_path / "r1", passphrase="a long backup passphrase", signer=a)
    assert out["outcome"] == PASS and out["event"]["type"] == "backup.restore"
    assert verify_case(tmp_path / "r1").outcome == PASS
    with pytest.raises(BackupError, match="already exists"):
        restore_case(tmp_path / "b1.gwbackup", tmp_path / "r1", passphrase="a long backup passphrase")
    out2 = restore_case(tmp_path / "b2.gwbackup", tmp_path / "r2", identities=[str(team)])
    assert out2["outcome"] == PASS
    with pytest.raises(BackupError):
        restore_case(tmp_path / "b2.gwbackup", tmp_path / "r3", identities=[str(pyrage.x25519.Identity.generate())])
    raw = bytearray((tmp_path / "b1.gwbackup").read_bytes())
    raw[-40] ^= 0xFF
    (tmp_path / "bad.gwbackup").write_bytes(bytes(raw))
    with pytest.raises(BackupError):
        restore_case(tmp_path / "bad.gwbackup", tmp_path / "r4", passphrase="a long backup passphrase")
    assert not (tmp_path / "r4").exists()


def test_backup_of_an_encrypted_case(tmp_path):
    """Covers: T-PLAT-003"""
    from geoworkosint.backup import restore_case, backup_case
    a = Signer.generate("u_a")
    pw = "correct horse battery staple"
    c = Case.create(tmp_path / "case", "Encrypted and backed up", a, "A", vault_passphrase=pw)
    c.ingest(_file(tmp_path, text="sealed"))
    backup_case(c, tmp_path / "b.gwbackup", passphrase="another long passphrase")
    c.close()
    r = restore_case(tmp_path / "b.gwbackup", tmp_path / "restored", passphrase="another long passphrase", vault_passphrase=pw)
    assert r["outcome"] == PASS
    assert json.loads((tmp_path / "restored" / "vault" / "encryption.json").read_text())["scheme"] == "age-x25519"


@pytest.mark.parametrize("name", ["case/C:x", "case/..\\x", "case/../x", "/case/x", "case//x", "case/a:b", "other/x", "case"])
def test_backup_restore_refuses_unsafe_member_names(name):
    """Covers: T-PLAT-003"""
    from geoworkosint.backup import BackupError, _safe_member
    with pytest.raises(BackupError):
        _safe_member(name)
    assert str(_safe_member("case/vault/objects/ab/x")).replace("\\", "/") == "vault/objects/ab/x"
