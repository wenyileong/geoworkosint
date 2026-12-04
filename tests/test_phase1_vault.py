"""Phase 1: evidence vault."""

from __future__ import annotations

import hashlib
import os
import stat

import pytest

from geoworkosint import schemas
from geoworkosint.case import CaseError
from geoworkosint.vault import IntegrityError, Vault


def _make_writable(path):
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)


def test_objects_are_read_only_after_write(populated):
    """Covers: T-VAULT-001"""
    for sha in populated.shas.values():
        mode = populated.vault.path_for(sha).stat().st_mode
        assert not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


def test_reingesting_does_not_rewrite_the_original(case, tmp_path):
    """Covers: T-VAULT-001"""
    src = tmp_path / "x.bin"
    src.write_bytes(b"same content")
    first = case.ingest(src)
    sha = first["outputs"][0]["sha256"]
    before = case.vault.path_for(sha).stat()
    second = case.ingest(src, justification="acquired again from another source")
    assert second["outputs"][0]["sha256"] == sha
    assert case.vault.path_for(sha).stat().st_mtime_ns == before.st_mtime_ns
    assert case.verify().outcome == "PASS"


def test_altered_original_detected_on_reingest(case, tmp_path):
    """Deduplication must not paper over a damaged stored copy.

    Covers: T-VAULT-002
    """
    src = tmp_path / "x.bin"
    src.write_bytes(b"original")
    sha = case.ingest(src)["outputs"][0]["sha256"]
    path = case.vault.path_for(sha)
    _make_writable(path)
    path.write_bytes(b"tampered")
    with pytest.raises(IntegrityError):
        case.ingest(src)


def test_digests_recorded_at_acquisition_are_correct(case, tmp_path):
    """Covers: T-VAULT-003"""
    data = os.urandom(3 * (1 << 20) + 17)  # spans several read chunks
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    ev = case.ingest(src)
    assert ev["outputs"][0]["sha256"] == hashlib.sha256(data).hexdigest()
    assert ev["params"]["sha3_256"] == hashlib.sha3_256(data).hexdigest()
    assert ev["params"]["size_bytes"] == len(data)
    assert ev["params"]["original_name"] == "big.bin"
    schemas.validate("ledger-event", ev)


def test_empty_file_can_be_ingested(case, tmp_path):
    """Covers: T-VAULT-003"""
    src = tmp_path / "empty"
    src.write_bytes(b"")
    ev = case.ingest(src)
    assert ev["outputs"][0]["sha256"] == hashlib.sha256(b"").hexdigest()
    assert case.verify().outcome == "PASS"


def test_read_for_analysis_reverifies_and_logs(populated):
    """Covers: T-VAULT-004"""
    sha = populated.shas["a"]
    before = populated.store.head()[0]
    data = populated.read_for_analysis(sha, "measure shadow")
    assert hashlib.sha256(data).hexdigest() == sha
    ev = populated.store.event(before)
    assert ev["type"] == "view" and ev["inputs"][0]["sha256"] == sha


def test_read_of_altered_object_refused_and_incident_logged(populated):
    """Covers: T-VAULT-004"""
    sha = populated.shas["a"]
    path = populated.vault.path_for(sha)
    _make_writable(path)
    path.write_bytes(b"altered")
    before = populated.store.head()[0]
    with pytest.raises(IntegrityError):
        populated.read_for_analysis(sha, "measure")
    ev = populated.store.event(before)
    assert ev["type"] == "incident" and ev["params"]["kind"] == "integrity_failure"
    assert populated.store.head()[0] == before + 1  # no view event was written
    assert "object-altered" in populated.verify().codes("FAIL")


def test_tombstoned_object_remains_listed_in_the_ledger(populated):
    """Covers: T-VAULT-005"""
    sha = populated.shas["b"]
    populated.tombstone(sha, "Duplicate of item already held elsewhere", authorised_by="u_leong")
    assert not populated.vault.exists(sha)
    events = list(populated.store.events())
    assert any(e["type"] == "ingest" and e["outputs"][0]["sha256"] == sha for e in events)
    assert any(e["type"] == "tombstone" and e["inputs"][0]["sha256"] == sha for e in events)
    report = populated.verify()
    assert report.outcome == "PASS"
    assert report.facts["objects_tombstoned"] == 1


def test_tombstone_needs_justification(populated):
    """Covers: T-VAULT-006"""
    from jsonschema import ValidationError

    with pytest.raises(ValidationError):
        populated.tombstone(populated.shas["b"], "short", authorised_by="u_leong")
    assert populated.vault.exists(populated.shas["b"])


def test_deletion_without_tombstone_is_detected(populated):
    """Covers: T-VAULT-006"""
    path = populated.vault.path_for(populated.shas["b"])
    _make_writable(path)
    path.unlink()
    assert "object-missing" in populated.verify().codes("FAIL")


def test_tombstoned_object_cannot_be_used_afterwards(populated):
    """Covers: T-VAULT-006"""
    sha = populated.shas["b"]
    populated.tombstone(sha, "Removed under data-protection request", authorised_by="u_leong")
    with pytest.raises(CaseError, match="tombstoned"):
        populated.read_for_analysis(sha, "x")
    with pytest.raises(CaseError, match="tombstoned"):
        populated.tombstone(sha, "Second removal attempt for the same item", authorised_by="u_leong")


def test_derivative_linked_to_parent_and_tool(populated):
    """Covers: T-VAULT-007"""
    ev = next(e for e in populated.store.events() if e["type"] == "derive")
    assert ev["inputs"] == [{"sha256": populated.shas["a"], "role": "parent"}]
    assert ev["outputs"] == [{"sha256": populated.shas["c"], "role": "crop"}]
    assert ev["tool"]["name"] == "first-party-crop"


def test_derive_from_unknown_parent_refused(case):
    """Covers: T-VAULT-007"""
    with pytest.raises(CaseError, match="unknown"):
        case.derive(["0" * 64], b"x", {"name": "t", "version": "1", "binary_sha256": None, "args": []}, "crop")


def test_vault_rejects_malformed_hash_paths(tmp_path):
    """A hash is validated before it is turned into a path.

    Covers: T-VAULT-001
    """
    v = Vault(tmp_path)
    for bad in ("../../etc/passwd", "A" * 64, "0" * 63, ""):
        with pytest.raises(ValueError):
            v.path_for(bad)


def test_failed_logging_leaves_no_unlogged_object(case, tmp_path, monkeypatch):
    """If the ingest event cannot be written, the new object is removed again.

    Covers: T-VAULT-002
    """
    src = tmp_path / "x.bin"
    src.write_bytes(b"never logged")

    def refuse(*a, **k):
        raise RuntimeError("simulated failure while writing the event")

    monkeypatch.setattr(case, "_append", refuse)
    with pytest.raises(RuntimeError):
        case.ingest(src)
    monkeypatch.undo()
    assert list(case.vault.iter_hashes()) == []
    assert case.verify().outcome == "PASS"
