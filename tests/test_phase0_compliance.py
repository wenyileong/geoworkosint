"""Phase 0: compliance checker tests.

The synthetic fault fixtures below build the marker string from two halves so
that this file never itself declares coverage of a test ID it invents.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from geoworkosint import compliance

ROOT = Path(__file__).resolve().parents[1]
MARK = "Cov" + "ers:"


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A disposable copy of the repository's compliance inputs."""
    dst = tmp_path / "repo"
    shutil.copytree(ROOT / "compliance", dst / "compliance")
    shutil.copytree(ROOT / "tests", dst / "tests", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "pyproject.toml", dst / "pyproject.toml")
    return dst


def codes(report: compliance.Report, level: str = "error") -> set[str]:
    return {f.code for f in report.findings if f.level == level}


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"fixture text not found in {path.name}: {old!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# --- the real repository ---------------------------------------------------------

def test_repository_passes_the_checker():
    """Covers: T-GOV-001"""
    report = compliance.run_all(ROOT)
    assert report.errors == [], "\n".join(map(str, report.errors))


def test_cli_exit_status(capsys):
    """Covers: T-GOV-001"""
    assert compliance.main([str(ROOT)]) == 0
    assert "0 error(s)" in capsys.readouterr().out


# --- traceability faults ---------------------------------------------------------

def test_detects_unknown_feature(repo):
    """Covers: T-GOV-002"""
    edit(repo / "compliance/rtm.csv", "VAULT-01;VAULT-03,", "VAULT-01;VAULT-99,")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "rtm-feature" in codes(r)


def test_detects_unknown_framework(repo):
    """Covers: T-GOV-002"""
    edit(repo / "compliance/rtm.csv", "R-001,F2,", "R-001,F99,")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "rtm-framework" in codes(r)


def test_detects_duplicate_requirement(repo):
    """Covers: T-GOV-002"""
    append(repo / "compliance/rtm.csv", "R-001,F2,x,duplicate,VAULT-01,T-VAULT-001,Planned,")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "duplicate-id" in codes(r)


def test_detects_malformed_csv_row(repo):
    """Covers: T-GOV-002"""
    append(repo / "compliance/rtm.csv", "R-099,F2,too,few")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "csv-shape" in codes(r)


def test_detects_unjustified_feature(repo):
    """Covers: T-GOV-002"""
    append(repo / "compliance/features.csv", "ZZZ-01,misc,3,Planned,A feature nobody asked for")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "feature-unjustified" in codes(r)


def test_detects_feature_implemented_ahead_of_phase(repo):
    """Covers: T-GOV-002"""
    edit(repo / "compliance/features.csv", "VAULT-07,vault,9,Planned,", "VAULT-07,vault,9,Implemented,")
    r = compliance.Report(); compliance.check_traceability(repo, r, current_phase=1)
    assert "feature-ahead" in codes(r)


def test_detects_verified_requirement_without_existing_test(repo):
    """Covers: T-GOV-002"""
    edit(repo / "compliance/rtm.csv", "GOV-04,T-GOV-004,Verified", "GOV-04,T-GOV-404,Verified")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "rtm-test-missing" in codes(r)


def test_detects_verified_requirement_with_pending_feature(repo):
    """Covers: T-GOV-002"""
    edit(repo / "compliance/rtm.csv", "DP-01;VAULT-07,T-DP-001;T-DP-002;T-VAULT-008,Planned", "DP-01;VAULT-07,T-GOV-001,Verified")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "rtm-feature-pending" in codes(r)


def test_detects_orphan_test_id(repo):
    """Covers: T-GOV-002"""
    (repo / "tests" / "test_orphan.py").write_text(f'"""{MARK} T-ZZZ-001"""\n', encoding="utf-8")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "test-orphan" in codes(r)


def test_requires_tests_for_next_phase_requirements(repo):
    """Covers: T-GOV-002"""
    # R-028 (data protection, phase 9) without tests is fine while phase 7 is current, an error once phase 8 is.
    edit(repo / "compliance/rtm.csv", "DP-01;VAULT-07,T-DP-001;T-DP-002;T-VAULT-008,", "DP-01;VAULT-07,,")
    r = compliance.Report(); compliance.check_traceability(repo, r, current_phase=7)
    assert not any(f.code == "rtm-no-test" and "R-028" in f.message for f in r.findings)
    r = compliance.Report(); compliance.check_traceability(repo, r, current_phase=8)
    assert any(f.code == "rtm-no-test" and "R-028" in f.message for f in r.findings)


def test_coverage_marker_must_be_on_a_covers_line(repo):
    """A test ID mentioned elsewhere in a test file does not count as coverage.

    Covers: T-GOV-002
    """
    (repo / "tests" / "test_mention.py").write_text("# see T-ZZZ-002 in the docs\n", encoding="utf-8")
    found = compliance.covered_test_ids(repo / "tests")
    assert "T-ZZZ-002" not in found


# --- licence policy --------------------------------------------------------------

@pytest.mark.parametrize(
    "expr,tier",
    [
        ("MIT", "A"),
        ("Apache-2.0 OR BSD-3-Clause", "A"),
        ("GPL-2.0-only", "B"),
        ("LGPL-2.1-or-later OR GPL-2.0-or-later", "B"),
        ("GPL-1.0-or-later OR Artistic-1.0-Perl", "B"),
        ("MIT OR GPL-3.0-only", "A"),
        ("MIT AND GPL-3.0-only", "B"),
        ("AGPL-3.0-only", "C"),
        ("CC-BY-NC-4.0", "C"),
        ("Proprietary-Thing", None),
    ],
)
def test_licence_tier_mapping(expr, tier):
    """Covers: T-GOV-003"""
    assert compliance.licence_tier(expr) == tier


def test_detects_laxer_tier_than_licence_allows(repo):
    """Covers: T-GOV-003"""
    edit(repo / "compliance/licence_register.csv", "gallery-dl,GPL-2.0-only,B,", "gallery-dl,GPL-2.0-only,A,")
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-tier" in codes(r)


def test_detects_tier_b_imported(repo):
    """Covers: T-GOV-003"""
    edit(repo / "compliance/licence_register.csv", "hachoir,GPL-2.0-or-later,B,subprocess", "hachoir,GPL-2.0-or-later,B,import")
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-policy" in codes(r)


def test_detects_tier_c_in_use(repo):
    """Covers: T-GOV-003"""
    edit(repo / "compliance/licence_register.csv", "PyMuPDF,AGPL-3.0-only,C,none", "PyMuPDF,AGPL-3.0-only,C,subprocess")
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-policy" in codes(r)


def test_detects_unregistered_dependency(repo):
    """Covers: T-GOV-003"""
    edit(repo / "pyproject.toml", '"jsonschema>=4.18",', '"jsonschema>=4.18",\n    "requests>=2",')
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-unregistered" in codes(r)


def test_detects_stale_registration(repo):
    """Covers: T-GOV-003"""
    edit(repo / "pyproject.toml", '"jsonschema>=4.18",', "")
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-stale" in codes(r)


def test_detects_scope_mismatch(repo):
    """Covers: T-GOV-003"""
    edit(repo / "compliance/licence_register.csv", "pytest,MIT,A,import,N,test,", "pytest,MIT,A,import,N,runtime,")
    r = compliance.Report(); compliance.check_licences(repo, r)
    assert "licence-scope" in codes(r)


# --- method cards ----------------------------------------------------------------

def test_detects_missing_method_card_section(repo):
    """Covers: T-GOV-004"""
    edit(repo / "compliance/method_cards/audit-ledger.md", "## Known failure modes", "## Failure modes")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "method-card-section" in codes(r)


def test_detects_empty_method_card_section(repo):
    """Covers: T-GOV-004"""
    card = repo / "compliance/method_cards/audit-ledger.md"
    text = card.read_text(encoding="utf-8")
    start = text.index("## Uncertainty treatment")
    end = text.index("## Known failure modes")
    card.write_text(text[:start] + "## Uncertainty treatment\n\nTBD\n\n" + text[end:], encoding="utf-8")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "method-card-empty" in codes(r)


def test_detects_method_card_citing_unknown_test(repo):
    """Covers: T-GOV-004"""
    append(repo / "compliance/method_cards/audit-ledger.md", "See also T-NOPE-001.")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "method-card-test" in codes(r)


# --- threat model ----------------------------------------------------------------

def test_detects_threat_with_unknown_feature(repo):
    """Covers: T-GOV-007"""
    edit(repo / "compliance/threat_model.md", "| EXTRACT-01 |", "| EXTRACT-99 |")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "threat-feature" in codes(r)


def test_detects_unmitigated_threat(repo):
    """Covers: T-GOV-007"""
    append(repo / "compliance/threat_model.md", "| TM-99 | Tampering | Something | | None |")
    r = compliance.Report(); compliance.check_traceability(repo, r)
    assert "threat-unmitigated" in codes(r)


def test_every_threat_has_mitigation_in_real_model():
    """Covers: T-GOV-007"""
    r = compliance.Report(); compliance.check_traceability(ROOT, r)
    assert not {"threat-feature", "threat-unmitigated", "threat-empty", "threat-shape"} & codes(r)


# --- governance document ---------------------------------------------------------

def test_contributing_rules_present():
    """The governance rules the compliance model relies on are written down.

    Covers: T-GOV-008
    """
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    for phrase in (
        "No first-party cryptographic primitives",
        "No first-party geodesy",
        "No first-party file-format parsers",
        "Clean-room record",
        "Tier B",
        "Covers:",
        "No floating-point numbers enter hashed records",
        "author's name only",
    ):
        assert phrase in text, phrase


def test_readme_acknowledges_ai_assistance():
    """Covers: T-GOV-008"""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Acknowledgements" in text
