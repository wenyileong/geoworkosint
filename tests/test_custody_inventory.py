"""File management, step A: inventory of files held and their use."""

from __future__ import annotations

import csv
import os
import shutil
import stat

from geoworkosint.inventory import build_inventory, locate, unlogged_objects, write_csv


def test_inventory_lists_every_object_with_provenance(populated):
    """Covers: T-INV-001"""
    inv = build_inventory(populated.case_dir)
    s = populated.shas
    assert set(inv) == set(s.values())
    a, b, c = inv[s["a"]], inv[s["b"]], inv[s["c"]]
    assert a.names == ["a.jpg"] and a.acquisitions[0]["method"] == "local_import"
    assert b.acquisitions[0]["source_url"] == "https://example.org/b"
    assert c.parents == [s["a"]] and a.children == [s["c"]]
    assert c.acquisitions[0]["tool"] == "first-party-crop"
    assert all(r.integrity == "ok" and r.status == "live" for r in inv.values())


def test_inventory_records_who_used_what(populated):
    """Covers: T-INV-001"""
    populated.read_for_analysis(populated.shas["b"], "compare captions")
    inv = build_inventory(populated.case_dir)
    a_uses = [(u.kind, u.actor) for u in inv[populated.shas["a"]].uses]
    assert ("view", "u_leong") in a_uses and ("derive", "u_leong") in a_uses
    b_view = [u for u in inv[populated.shas["b"]].uses if u.kind == "view"]
    assert b_view and b_view[0].detail == "compare captions"


def test_inventory_reports_integrity_and_tombstones(populated):
    """Covers: T-INV-001"""
    s = populated.shas
    populated.tombstone(s["b"], "Removed under data-protection request", authorised_by="u_leong")
    path = populated.vault.path_for(s["a"])
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"altered")
    inv = build_inventory(populated.case_dir)
    assert inv[s["a"]].integrity == "altered"
    assert inv[s["b"]].status == "tombstoned" and inv[s["b"]].integrity == "removed"
    assert inv[s["c"]].integrity == "ok"


def test_locate_outside_file_by_content(populated, tmp_path):
    """A file elsewhere on disk is recognised by content, whatever its name.

    Covers: T-INV-002
    """
    renamed = tmp_path / "renamed-copy.bin"
    renamed.write_bytes(b"\xff\xd8synthetic image A")
    found = locate(populated.case_dir, renamed)
    assert found is not None and found.sha256 == populated.shas["a"]
    other = tmp_path / "unrelated.bin"
    other.write_bytes(b"not in the case")
    assert locate(populated.case_dir, other) is None


def test_unlogged_objects_listed(populated):
    """Covers: T-INV-002"""
    import hashlib

    data = b"slipped in"
    sha = hashlib.sha256(data).hexdigest()
    target = populated.vault.path_for(sha)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    assert unlogged_objects(populated.case_dir) == [sha]


def test_inventory_is_read_only(populated, tmp_path):
    """Covers: T-INV-001"""
    copy = tmp_path / "ro"
    shutil.copytree(populated.case_dir, copy)
    for p in copy.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD)
    before = {p: p.stat().st_mtime_ns for p in copy.rglob("*") if p.is_file()}
    inv = build_inventory(copy)
    assert len(inv) == 3
    assert before == {p: p.stat().st_mtime_ns for p in copy.rglob("*") if p.is_file()}


def test_inventory_csv_export(populated, tmp_path):
    """Covers: T-INV-001"""
    out = tmp_path / "inventory.csv"
    write_csv(build_inventory(populated.case_dir), out)
    rows = list(csv.DictReader(out.open(encoding="utf-8", newline="")))
    assert len(rows) == 3
    assert {r["sha256"] for r in rows} == set(populated.shas.values())
    a = next(r for r in rows if r["sha256"] == populated.shas["a"])
    assert a["views"] == "1" and a["derivations"] == "1" and a["integrity"] == "ok"
