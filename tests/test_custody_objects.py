"""File management, step C: moving individual objects between cases."""

from __future__ import annotations

import hashlib

import pytest

from conftest import load_events, rewrite_both
from geoworkosint.case import Case, CaseError
from geoworkosint.custody import TransferError, transfer_objects
from geoworkosint.inventory import build_inventory
from geoworkosint_verifier.verify import verify_case, verify_object_provenance


@pytest.fixture()
def second_case(tmp_path, signer):
    c = Case.create(tmp_path / "case2", "Second synthetic case", signer, "W Y Leong")
    yield c
    c.close()


def test_copy_objects_to_another_case(populated, second_case):
    """Covers: T-CUSTODY-007"""
    s = populated.shas
    result = transfer_objects(populated, [s["a"], s["c"]], second_case, "Shared with related inquiry")
    inv = build_inventory(second_case.case_dir)
    assert set(inv) == {s["a"], s["c"]}
    assert inv[s["a"]].acquisitions[0]["method"] == "received"
    assert inv[s["a"]].names == ["a.jpg"]
    src_inv = build_inventory(populated.case_dir)
    assert any(u.kind == "export" for u in src_inv[s["a"]].uses)
    assert src_inv[s["a"]].status == "live"
    assert verify_case(populated.case_dir).outcome == "PASS"
    assert verify_case(second_case.case_dir).outcome == "PASS"
    prov = verify_object_provenance(second_case.case_dir, [populated.case_dir])
    assert prov.codes() == {"provenance-ok"}
    assert result["export"]["params"]["destination_case_id"] == second_case.case_id


def test_move_objects_tombstones_source(populated, second_case):
    """Covers: T-CUSTODY-007"""
    sha = populated.shas["b"]
    transfer_objects(populated, [sha], second_case, "Belongs to the other inquiry", remove_from_source=True)
    assert build_inventory(populated.case_dir)[sha].status == "tombstoned"
    assert build_inventory(second_case.case_dir)[sha].integrity == "ok"
    assert verify_case(populated.case_dir).outcome == "PASS"


def test_altered_object_is_not_exported(populated, second_case):
    """Covers: T-CUSTODY-007"""
    import os
    import stat

    from geoworkosint.vault import IntegrityError

    path = populated.vault.path_for(populated.shas["a"])
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"altered")
    with pytest.raises(IntegrityError):
        transfer_objects(populated, [populated.shas["a"]], second_case, "should fail")
    assert build_inventory(second_case.case_dir) == {}


def test_tombstoned_object_cannot_be_exported(populated, second_case):
    """Covers: T-CUSTODY-007"""
    sha = populated.shas["b"]
    populated.tombstone(sha, "Removed under data-protection request", authorised_by="u_leong")
    with pytest.raises(CaseError, match="tombstoned"):
        transfer_objects(populated, [sha], second_case, "should fail")


def test_same_case_refused(populated):
    """Covers: T-CUSTODY-007"""
    with pytest.raises(TransferError):
        transfer_objects(populated, [populated.shas["a"]], populated, "loop")


def test_forged_provenance_detected(populated, second_case, signer):
    """Covers: T-CUSTODY-008"""
    from test_phase1_ledger import _rechain

    transfer_objects(populated, [populated.shas["a"]], second_case, "Shared")
    events = load_events(second_case.case_dir)
    ing = next(i for i, e in enumerate(events) if e["type"] == "ingest")
    events[ing]["params"]["provenance"]["transfer_id"] = "tr_" + "0" * 32
    events = _rechain(events, signer, start=ing)
    rewrite_both(second_case.case_dir, events)
    assert "provenance-mismatch" in verify_object_provenance(second_case.case_dir, [populated.case_dir]).codes("FAIL")


def test_unknown_source_reported_not_assumed(populated, second_case):
    """Covers: T-CUSTODY-008"""
    transfer_objects(populated, [populated.shas["a"]], second_case, "Shared")
    report = verify_object_provenance(second_case.case_dir, [])
    assert report.codes() == {"provenance-unchecked"}


def test_hash_unchanged_across_cases(populated, second_case):
    """Covers: T-CUSTODY-008"""
    sha = populated.shas["a"]
    transfer_objects(populated, [sha], second_case, "Shared")
    data = second_case.read_for_analysis(sha, "check")
    assert hashlib.sha256(data).hexdigest() == sha
