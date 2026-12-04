"""Phase 1: standalone verifier."""

from __future__ import annotations

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import geoworkosint_verifier
from conftest import db_path, jsonl_path, load_events, rewrite_both
from geoworkosint_verifier.merkle import tree_hash
from geoworkosint_verifier.verify import main, verify_case

VERIFIER_DIR = Path(geoworkosint_verifier.__file__).parent


def test_verifier_never_imports_the_application():
    """The independent check must not depend on the code it checks.

    Covers: T-VERIFY-001
    """
    allowed_third_party = {"cryptography", "rfc3161_client"}
    for path in VERIFIER_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                assert top != "geoworkosint", f"{path.name} imports {name}"
                assert top in allowed_third_party or top in sys.stdlib_module_names, f"{path.name} imports {name}"


def test_cli_runs_in_a_separate_process(populated, tmp_path):
    """Covers: T-VERIFY-001"""
    out = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, "-m", "geoworkosint_verifier", str(populated.case_dir), "--json", str(out)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Outcome: PASS" in proc.stdout
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["outcome"] == "PASS" and data["facts"]["events"] == 7


def test_cli_exit_codes_and_witness_option(populated, capsys):
    """Covers: T-VERIFY-001"""
    hashes = populated.store.hashes()
    root = tree_hash([bytes.fromhex(h) for h in hashes]).hex()
    assert main([str(populated.case_dir), "--witness", f"{len(hashes)}:{root}"]) == 0
    assert main([str(populated.case_dir), "--witness", f"{len(hashes)}:{'0' * 64}"]) == 1
    path = jsonl_path(populated.case_dir)
    path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
    assert main([str(populated.case_dir)]) == 2  # mirror behind: warning only
    capsys.readouterr()


def test_unlogged_and_stray_vault_files_reported(populated):
    """Covers: T-VERIFY-002"""
    import hashlib

    data = b"slipped in without an ingest event"
    sha = hashlib.sha256(data).hexdigest()
    target = populated.vault.path_for(sha)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    (populated.vault.objects / "notes.txt").write_text("stray", encoding="utf-8")
    codes = verify_case(populated.case_dir).codes("WARN")
    assert {"vault-unlogged-object", "vault-stray-file"} <= codes


def test_ingest_size_and_sha3_cross_checked(populated, signer):
    """Covers: T-VERIFY-002"""
    from test_phase1_ledger import _rechain

    events = load_events(populated.case_dir)
    events[1]["params"]["size_bytes"] += 1
    events[1]["params"]["sha3_256"] = "0" * 64
    events = _rechain(events, signer, start=1)
    cp = next(i for i, e in enumerate(events) if e["type"] == "checkpoint")
    events[cp]["params"]["root"] = tree_hash([bytes.fromhex(e["event_hash"]) for e in events[:cp]]).hex()
    events = _rechain(events, signer, start=cp)
    rewrite_both(populated.case_dir, events)
    assert {"object-size", "object-sha3"} <= verify_case(populated.case_dir).codes("FAIL")


def test_event_from_another_case_detected(populated, signer):
    """Covers: T-VERIFY-002"""
    from test_phase1_ledger import _rechain

    events = load_events(populated.case_dir)
    events[-1]["case_id"] = "case_" + "f" * 32
    events = _rechain(events, signer, start=len(events) - 1)
    rewrite_both(populated.case_dir, events)
    assert "case-mismatch" in verify_case(populated.case_dir).codes("FAIL")


def test_reference_to_unknown_object_detected(populated, signer):
    """Covers: T-VERIFY-002"""
    from test_phase1_ledger import _rechain

    events = load_events(populated.case_dir)
    view = next(i for i, e in enumerate(events) if e["type"] == "view")
    events[view]["inputs"][0]["sha256"] = "e" * 64
    events = _rechain(events, signer, start=view)
    cp = next(i for i, e in enumerate(events) if e["type"] == "checkpoint")
    events[cp]["params"]["root"] = tree_hash([bytes.fromhex(e["event_hash"]) for e in events[:cp]]).hex()
    events = _rechain(events, signer, start=cp)
    rewrite_both(populated.case_dir, events)
    assert "dangling-ref" in verify_case(populated.case_dir).codes("FAIL")


def test_missing_stores_reported(populated, tmp_path):
    """Covers: T-VERIFY-002"""
    copy1 = tmp_path / "only-mirror"
    shutil.copytree(populated.case_dir, copy1)
    os.remove(db_path(copy1))
    report = verify_case(copy1)
    assert "no-database" in report.codes("WARN") and report.outcome == "WARN"

    copy2 = tmp_path / "nothing"
    copy2.mkdir()
    assert "no-ledger" in verify_case(copy2).codes("FAIL")


def test_report_text_is_honest_about_limits(populated):
    """Covers: T-VERIFY-002"""
    text = verify_case(populated.case_dir).to_text()
    assert "does not show that the actions recorded were correct or complete" in text
    assert "truncated without detection" in text


def test_verifier_works_on_read_only_copy(populated, tmp_path):
    """Third parties often receive a read-only copy; verification must not write.

    Covers: T-VERIFY-002
    """
    copy = tmp_path / "ro"
    shutil.copytree(populated.case_dir, copy)
    for p in copy.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD)
    before = {p: p.stat().st_mtime_ns for p in copy.rglob("*") if p.is_file()}
    assert verify_case(copy).outcome == "PASS"
    after = {p: p.stat().st_mtime_ns for p in copy.rglob("*") if p.is_file()}
    assert before == after


def test_line_ending_conversion_is_diagnosed(populated):
    """A text-mode copy (CRLF) of the mirror is a modification and is named as such.

    Covers: T-VERIFY-002
    """
    path = jsonl_path(populated.case_dir)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert "mirror-line-endings" in verify_case(populated.case_dir).codes("FAIL")
