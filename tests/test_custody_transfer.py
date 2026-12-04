"""File management, step B: moving and copying cases between folders and devices."""

from __future__ import annotations

import os
import stat
import zipfile

import pytest

from geoworkosint.case import Case, CaseError
from geoworkosint.custody import (
    TransferError,
    build_manifest,
    check_against_manifest,
    export_bundle,
    import_bundle,
    transfer_case,
)
from geoworkosint.inventory import build_inventory
from geoworkosint.keys import Signer
from geoworkosint_verifier.verify import compare_ledgers, verify_case


def _types(case_dir):
    from geoworkosint.inventory import load_events

    return [e["type"] for e in load_events(case_dir)]


# ------------------------------------------------------------- folder handoff

def test_handoff_moves_custody_and_keeps_every_hash(populated, tmp_path):
    """Covers: T-CUSTODY-001"""
    src = populated.case_dir
    before = build_inventory(src)
    result = transfer_case(populated, tmp_path / "elsewhere" / "case", mode="handoff", label="new workstation folder")
    dest = result.destination
    after = build_inventory(dest)
    assert set(before) == set(after)
    assert all(r.integrity == "ok" for r in after.values())
    assert _types(src)[-1] == "transfer.out"
    assert _types(dest)[-2:] == ["transfer.out", "transfer.in"]
    report = verify_case(dest)
    assert report.outcome == "PASS" and report.facts["custody_state"] == "active"
    assert verify_case(src).facts["custody_state"] == "handed_off"
    assert compare_ledgers(src, dest)["relation"] == "a_prefix_of_b"


def test_handed_off_source_cannot_be_written(populated, signer, tmp_path):
    """Covers: T-CUSTODY-001"""
    transfer_case(populated, tmp_path / "dest", mode="handoff")
    with pytest.raises(CaseError, match="handed off"):
        Case.open(populated.case_dir, signer)
    with Case.open(tmp_path / "dest", signer) as moved:
        moved.note("work continues at the destination")
    assert verify_case(tmp_path / "dest").outcome == "PASS"


def test_handoff_to_another_investigator(populated, tmp_path):
    """Covers: T-CUSTODY-001"""
    colleague = Signer.generate("u_colleague")
    populated.add_key(colleague.public_key_hex, "u_colleague", "Colleague", "Will take custody")
    transfer_case(populated, tmp_path / "dest", mode="handoff", receiver=colleague)
    from geoworkosint.inventory import load_events

    last = load_events(tmp_path / "dest")[-1]
    assert last["type"] == "transfer.in" and last["actor"]["user_id"] == "u_colleague"


def test_handoff_to_unregistered_receiver_is_refused_and_rolled_back(populated, signer, tmp_path):
    """Covers: T-CUSTODY-002"""
    stranger = Signer.generate("u_stranger")
    with pytest.raises(PermissionError):
        transfer_case(populated, tmp_path / "dest", mode="handoff", receiver=stranger)
    assert not (tmp_path / "dest").exists()
    assert not any(p.name.startswith(".dest.partial") for p in tmp_path.iterdir())
    assert _types(populated.case_dir)[-2:] == ["transfer.out", "transfer.abort"]
    populated.note("source still usable after the failed handoff")
    assert verify_case(populated.case_dir).outcome == "PASS"


def test_move_with_source_removal(populated, tmp_path):
    """Covers: T-CUSTODY-001"""
    src = populated.case_dir
    result = transfer_case(populated, tmp_path / "moved", mode="handoff", remove_source=True)
    assert not src.exists()
    assert verify_case(result.destination).outcome == "PASS"


def test_transfer_never_overwrites(populated, tmp_path):
    """Covers: T-CUSTODY-002"""
    (tmp_path / "taken").mkdir()
    with pytest.raises(TransferError, match="already exists"):
        transfer_case(populated, tmp_path / "taken")
    assert _types(populated.case_dir)[-1] == "note"  # nothing recorded


def test_damaged_source_is_not_transferred(populated, tmp_path):
    """Covers: T-CUSTODY-002"""
    path = populated.vault.path_for(populated.shas["a"])
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"altered")
    with pytest.raises(TransferError, match="fails verification"):
        transfer_case(populated, tmp_path / "dest")


def test_corruption_during_copy_is_caught(populated, tmp_path, monkeypatch):
    """A byte flipped between source and destination is caught by the manifest check.

    Covers: T-CUSTODY-002
    """
    import geoworkosint.custody as custody

    real = custody._copy_verified

    def flaky(src, dst, want):
        real(src, dst, want)
        if dst.parts[-4:-2] == ("objects", "sha256") or "sha256" in dst.parts:
            data = bytearray(dst.read_bytes())
            if data:
                data[0] ^= 0xFF
                dst.write_bytes(bytes(data))

    monkeypatch.setattr(custody, "_copy_verified", flaky)
    with pytest.raises(TransferError, match="altered"):
        transfer_case(populated, tmp_path / "dest", mode="handoff")
    assert not (tmp_path / "dest").exists()
    assert _types(populated.case_dir)[-1] == "transfer.abort"


# ------------------------------------------------------------------ copies

def test_read_only_copy(populated, signer, tmp_path):
    """Covers: T-CUSTODY-003"""
    result = transfer_case(populated, tmp_path / "copy", mode="copy", label="disclosure copy")
    report = verify_case(result.destination)
    assert report.outcome == "PASS" and "read-only-copy" in report.codes()
    with pytest.raises(CaseError, match="read-only copy"):
        Case.open(result.destination, signer)
    populated.note("source carries on after the copy")
    assert compare_ledgers(result.destination, populated.case_dir)["relation"] == "a_prefix_of_b"
    for p in result.destination.rglob("*"):
        if p.is_file():
            assert not p.stat().st_mode & stat.S_IWUSR


def test_writing_to_a_copy_is_detected(populated, tmp_path):
    """Someone strips the protections and appends to the copy: the verifier
    and the ledger comparison both expose the fork.

    Covers: T-CUSTODY-003
    """
    from geoworkosint.ledger import LedgerStore
    from geoworkosint.custody import _make_writable_tree

    copy = transfer_case(populated, tmp_path / "copy", mode="copy").destination
    populated.note("source carries on")
    _make_writable_tree(copy)
    notice = (copy / "COPY-NOTICE.json").read_bytes()
    (copy / "COPY-NOTICE.json").unlink()
    with Case.open(copy, populated.signer) as c:
        c.note("written into the copy")
    (copy / "COPY-NOTICE.json").write_bytes(notice)
    assert "copy-written-to" in verify_case(copy).codes("FAIL")
    rel = compare_ledgers(copy, populated.case_dir)
    assert rel["relation"] == "fork"


# --------------------------------------------------------------- manifests

def test_manifest_detects_missing_extra_and_altered_files(populated, tmp_path):
    """Covers: T-CUSTODY-004"""
    manifest = build_manifest(populated.case_dir)
    assert check_against_manifest(populated.case_dir, manifest) == []
    (populated.case_dir / "vault" / "extra.txt").write_text("x", encoding="utf-8")
    path = populated.vault.path_for(populated.shas["b"])
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"changed")
    problems = check_against_manifest(populated.case_dir, manifest)
    assert any(p.startswith("unexpected: vault/extra.txt") for p in problems)
    assert any(p.startswith("altered:") for p in problems)


# ------------------------------------------------------------ device bundles

def test_bundle_handoff_between_devices(populated, tmp_path):
    """Covers: T-CUSTODY-005"""
    colleague = Signer.generate("u_colleague")
    populated.add_key(colleague.public_key_hex, "u_colleague", "Colleague", "Receives on laptop")
    bundle = tmp_path / "case.gwbundle"
    export_bundle(populated, bundle, mode="handoff", label="USB drive to laptop")
    assert verify_case(populated.case_dir).facts["custody_state"] == "handed_off"
    result = import_bundle(bundle, tmp_path / "laptop" / "case", receiver=colleague, received_from="USB drive")
    report = verify_case(result.destination)
    assert report.outcome == "PASS" and report.facts["custody_state"] == "active"
    assert set(build_inventory(result.destination)) == set(populated.shas.values())


def test_bundle_copy_between_devices(populated, tmp_path):
    """Covers: T-CUSTODY-005"""
    bundle = tmp_path / "copy.gwbundle"
    export_bundle(populated, bundle, mode="copy")
    result = import_bundle(bundle, tmp_path / "reviewer" / "case")
    assert "read-only-copy" in verify_case(result.destination).codes()


def test_lost_bundle_can_be_aborted(populated, signer, tmp_path):
    """Covers: T-CUSTODY-005"""
    export_bundle(populated, tmp_path / "lost.gwbundle", mode="handoff")
    Case.abort_transfer(populated.case_dir, signer, "USB drive lost in transit")
    with Case.open(populated.case_dir, signer) as c:
        c.note("back in use")
    assert verify_case(populated.case_dir).outcome == "PASS"


def test_import_after_abort_creates_a_detectable_fork(populated, signer, tmp_path):
    """Covers: T-CUSTODY-005"""
    bundle = tmp_path / "b.gwbundle"
    export_bundle(populated, bundle, mode="handoff")
    Case.abort_transfer(populated.case_dir, signer, "Assumed lost but later found")
    dest = import_bundle(bundle, tmp_path / "dest", receiver=signer).destination
    assert compare_ledgers(populated.case_dir, dest)["relation"] == "fork"


def _rewrite_zip(src, dst, transform):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_STORED) as zout:
        for info in zin.infolist():
            out = transform(info.filename, zin.read(info.filename))
            if out is not None:
                name, data = out
                zout.writestr(name, data)


@pytest.mark.parametrize("attack", ["tamper-object", "path-traversal", "drop-file", "extra-file", "tamper-manifest"])
def test_tampered_bundles_are_rejected(populated, signer, tmp_path, attack):
    """Covers: T-CUSTODY-006"""
    bundle = tmp_path / "ok.gwbundle"
    export_bundle(populated, bundle, mode="copy")
    bad = tmp_path / "bad.gwbundle"
    target = "case/vault/objects/sha256/" + populated.shas["a"][:2] + "/" + populated.shas["a"][2:4] + "/" + populated.shas["a"]

    def transform(name, data):
        if attack == "tamper-object" and name == target:
            return name, data[:-1] + b"X"
        if attack == "path-traversal" and name == target:
            return "case/../../evil.txt", data
        if attack == "drop-file" and name == target:
            return None
        if attack == "tamper-manifest" and name == "manifest.json":
            return name, data.replace(populated.shas["a"].encode(), b"0" * 64)
        return name, data

    _rewrite_zip(bundle, bad, transform)
    if attack == "extra-file":
        with zipfile.ZipFile(bad, "a") as zf:
            zf.writestr("case/vault/notes.txt", b"extra")
    with pytest.raises(TransferError):
        import_bundle(bad, tmp_path / "dest")
    assert not (tmp_path / "dest").exists()
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path.parent / "evil.txt").exists()
    assert not any(p.name.startswith(".dest.partial") for p in tmp_path.iterdir())
