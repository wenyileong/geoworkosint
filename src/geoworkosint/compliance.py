"""Consistency checks for the compliance artefacts in ``compliance/``.

Run ``python -m geoworkosint.compliance [repo_root]``. The exit status is 1 if
any error is found and 0 otherwise; warnings are printed but do not fail.

What is checked:

* frameworks, features and requirements have unique, well-formed identifiers;
* every requirement names an existing framework and existing features;
* every feature is justified by at least one requirement;
* nothing is marked implemented ahead of the current build phase;
* a requirement marked Implemented or Verified has tests, and those tests
  exist in the test suite (a test declares coverage with a ``Covers:`` line);
* every test ID used in the test suite is declared in the RTM;
* the licence register agrees with the tier policy and with the dependencies
  declared in ``pyproject.toml``;
* every threat in the threat model is mitigated by existing features;
* method cards contain every required section and cite only known tests;
* every schema is a valid JSON Schema and has at least one valid example.
"""

from __future__ import annotations

import csv
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator

from . import CURRENT_PHASE
from . import schemas as schema_mod

REQ_STATUSES = {"Planned", "Implemented", "Verified"}
FEATURE_STATUSES = {"Planned", "Implemented", "Verified"}
DONE = {"Implemented", "Verified"}

FRAMEWORK_ID = re.compile(r"^F[0-9]+$")
FEATURE_ID = re.compile(r"^[A-Z]+-[0-9]{2}[A-Z]?$")
REQ_ID = re.compile(r"^R-[0-9]{3}$")
TEST_ID = re.compile(r"^T-[A-Z]+-[0-9]{3}$")
TEST_ID_ANYWHERE = re.compile(r"\bT-[A-Z]+-[0-9]{3}\b")
THREAT_ROW = re.compile(r"^\|\s*(TM-[0-9]{2})\s*\|")

METHOD_CARD_SECTIONS = (
    "Purpose",
    "Method version",
    "Model",
    "Assumptions",
    "Inputs",
    "Outputs",
    "Uncertainty treatment",
    "Known failure modes",
    "Validation evidence",
    "Change history",
)

TIER_ORDER = {"A": 0, "B": 1, "C": 2}
USAGES = {"import", "subprocess", "test-only", "none", "build"}
#: SPDX exceptions that let a program built with the component be distributed on any terms.
DISTRIBUTION_EXCEPTIONS = {"Bootloader-exception", "GCC-exception-3.1"}
PERMISSIVE = {
    "MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "MPL-2.0", "Unlicense",
    "ISC", "PSF-2.0", "0BSD", "Zlib", "MIT-CMU", "HPND",
    "InnoSetup",        # zlib-style terms (SPDX InnoSetup); the Windows installer's builder and its setup program
}
COPYLEFT_PREFIXES = ("GPL-", "LGPL-")
COPYLEFT_EXACT = {"Artistic-1.0-Perl", "Artistic-1.0", "Artistic-2.0"}


@dataclass(frozen=True)
class Finding:
    level: str  # "error" or "warning"
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper():7} {self.code}: {self.message}"


class Report:
    def __init__(self) -> None:
        self.findings: list[Finding] = []

    def error(self, code: str, message: str) -> None:
        self.findings.append(Finding("error", code, message))

    def warn(self, code: str, message: str) -> None:
        self.findings.append(Finding("warning", code, message))

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "warning"]


def _read_csv(path: Path, required_columns: tuple[str, ...], report: Report) -> list[dict[str, str]]:
    if not path.is_file():
        report.error("missing-file", f"{path} does not exist")
        return []
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        header = tuple(reader.fieldnames or ())
        missing = [c for c in required_columns if c not in header]
        if missing:
            report.error("csv-columns", f"{path.name} is missing columns {missing}")
            return []
        rows = []
        for lineno, row in enumerate(reader, start=2):
            if None in row:
                report.error("csv-shape", f"{path.name} line {lineno} has more fields than the header")
                continue
            if any(v is None for v in row.values()):
                report.error("csv-shape", f"{path.name} line {lineno} has fewer fields than the header")
                continue
            rows.append({k: v.strip() for k, v in row.items()})
        return rows


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(";") if v.strip()]


def _unique(rows: list[dict[str, str]], key: str, pattern: re.Pattern[str], file: str, report: Report) -> dict[str, dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for row in rows:
        ident = row[key]
        if not pattern.match(ident):
            report.error("bad-id", f"{file}: malformed identifier {ident!r}")
            continue
        if ident in seen:
            report.error("duplicate-id", f"{file}: duplicate identifier {ident}")
            continue
        seen[ident] = row
    return seen


def covered_test_ids(tests_dir: Path) -> dict[str, list[str]]:
    """Test IDs declared on ``Covers:`` lines in the test suite, with their files."""
    found: dict[str, list[str]] = {}
    if not tests_dir.is_dir():
        return found
    for path in sorted(tests_dir.rglob("*.py")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if "Covers:" not in line:
                continue
            for tid in TEST_ID_ANYWHERE.findall(line.split("Covers:", 1)[1]):
                found.setdefault(tid, []).append(path.name)
    return found


def licence_tier(expression: str) -> str | None:
    """The least restrictive tier available under an SPDX expression.

    ``OR`` lets the licensee choose, so the most permissive alternative counts;
    ``AND`` binds all parts, so the most restrictive part counts. Returns None
    for an identifier the policy does not know.
    """
    alternatives = []
    for alt in re.split(r"\s+OR\s+", expression.strip()):
        parts = []
        for part in re.split(r"\s+AND\s+", alt.strip("() ")):
            part = part.strip("() ")
            base, _, exception = (x.strip() for x in part.partition(" WITH "))
            if exception and exception in DISTRIBUTION_EXCEPTIONS and base.startswith(COPYLEFT_PREFIXES):
                parts.append("A")
            elif part in PERMISSIVE:
                parts.append("A")
            elif part.startswith(COPYLEFT_PREFIXES) or part in COPYLEFT_EXACT:
                parts.append("B")
            elif part.startswith("AGPL-") or "-NC" in part or part.startswith("SSPL"):
                parts.append("C")
            else:
                return None
        alternatives.append(max(parts, key=TIER_ORDER.__getitem__))
    return min(alternatives, key=TIER_ORDER.__getitem__)


def _dependency_name(spec: str) -> str:
    return re.split(r"[<>=!~;\[\s]", spec.strip(), maxsplit=1)[0].lower()


def check_registry_against_pyproject(root: Path, rows: list[dict[str, str]], report: Report) -> None:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        report.error("missing-file", "pyproject.toml does not exist")
        return
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data.get("project", {})
    declared: dict[str, str] = {}
    for spec in project.get("dependencies", []):
        declared[_dependency_name(spec)] = "runtime"
    for extra, specs in project.get("optional-dependencies", {}).items():
        for spec in specs:
            name = _dependency_name(spec)
            declared.setdefault(name, "test" if extra == "test" else f"optional:{extra}")
    registered = {r["component"].lower(): r for r in rows}
    for name, scope in declared.items():
        row = registered.get(name)
        if row is None:
            report.error("licence-unregistered", f"dependency {name!r} ({scope}) is not in the licence register")
        elif row["scope"] != scope:
            report.error("licence-scope", f"{name}: register says scope {row['scope']!r} but pyproject declares {scope!r}")
    for name, row in registered.items():
        scope = row["scope"]
        if (scope == "runtime" or scope == "test" or scope.startswith("optional:")) and name not in declared:
            report.error("licence-stale", f"{name} is registered with scope {scope!r} but is not declared in pyproject.toml")


def check_licences(root: Path, report: Report) -> None:
    rows = _read_csv(
        root / "compliance" / "licence_register.csv",
        ("component", "licence_spdx", "tier", "usage", "bundled", "scope", "phase_introduced", "checked_on", "notes"),
        report,
    )
    seen: set[str] = set()
    for row in rows:
        name = row["component"]
        if name.lower() in seen:
            report.error("duplicate-id", f"licence register: duplicate component {name}")
        seen.add(name.lower())
        tier = row["tier"]
        if tier not in TIER_ORDER:
            report.error("licence-tier", f"{name}: unknown tier {tier!r}")
            continue
        computed = licence_tier(row["licence_spdx"])
        if computed is None:
            report.error("licence-unknown", f"{name}: licence {row['licence_spdx']!r} is not classified by the policy")
        elif TIER_ORDER[tier] < TIER_ORDER[computed]:
            report.error("licence-tier", f"{name}: declared tier {tier} is laxer than tier {computed} required by {row['licence_spdx']}")
        if row["usage"] not in USAGES:
            report.error("licence-usage", f"{name}: unknown usage {row['usage']!r}")
        if row["bundled"] not in {"Y", "N"}:
            report.error("licence-bundled", f"{name}: bundled must be Y or N")
        if tier == "B" and row["usage"] not in {"subprocess", "none"}:
            report.error("licence-policy", f"{name}: tier B components may only be run as a subprocess")
        if tier == "B" and row["bundled"] == "Y":
            report.error("licence-policy", f"{name}: tier B components must not be bundled")
        if tier == "C" and row["usage"] != "none":
            report.error("licence-policy", f"{name}: tier C components must not be used")
        if row["usage"] == "none" and row["scope"] not in {"rejected"}:
            report.error("licence-policy", f"{name}: unused components must have scope 'rejected'")
    check_registry_against_pyproject(root, rows, report)


def check_traceability(root: Path, report: Report, current_phase: int = CURRENT_PHASE) -> None:
    comp = root / "compliance"
    frameworks = _unique(
        _read_csv(comp / "frameworks.csv", ("framework_id", "title", "status_note", "checked_on"), report),
        "framework_id", FRAMEWORK_ID, "frameworks.csv", report,
    )
    features = _unique(
        _read_csv(comp / "features.csv", ("feature_id", "area", "phase", "status", "description"), report),
        "feature_id", FEATURE_ID, "features.csv", report,
    )
    reqs = _unique(
        _read_csv(comp / "rtm.csv", ("req_id", "framework_id", "source_ref", "requirement", "feature_ids", "test_ids", "status", "notes"), report),
        "req_id", REQ_ID, "rtm.csv", report,
    )

    phases: dict[str, int] = {}
    for fid, row in features.items():
        try:
            phases[fid] = int(row["phase"])
        except ValueError:
            report.error("feature-phase", f"{fid}: phase {row['phase']!r} is not an integer")
            continue
        if row["status"] not in FEATURE_STATUSES:
            report.error("feature-status", f"{fid}: unknown status {row['status']!r}")
        if row["status"] in DONE and phases[fid] > current_phase:
            report.error("feature-ahead", f"{fid} is marked {row['status']} but belongs to phase {phases[fid]} (current phase {current_phase})")
        if not row["description"]:
            report.error("feature-description", f"{fid} has no description")

    covered = covered_test_ids(root / "tests")
    rtm_tests: set[str] = set()
    referenced_features: set[str] = set()

    for rid, row in reqs.items():
        if row["framework_id"] not in frameworks:
            report.error("rtm-framework", f"{rid}: unknown framework {row['framework_id']!r}")
        if row["status"] not in REQ_STATUSES:
            report.error("rtm-status", f"{rid}: unknown status {row['status']!r}")
        if not row["requirement"]:
            report.error("rtm-text", f"{rid} has no requirement text")
        fids = _split(row["feature_ids"])
        tids = _split(row["test_ids"])
        if not fids:
            report.error("rtm-no-feature", f"{rid} names no feature")
        for fid in fids:
            if fid not in features:
                report.error("rtm-feature", f"{rid}: unknown feature {fid!r}")
            referenced_features.add(fid)
        for tid in tids:
            if not TEST_ID.match(tid):
                report.error("rtm-test-id", f"{rid}: malformed test ID {tid!r}")
            rtm_tests.add(tid)
        known = [f for f in fids if f in phases]
        if known and min(phases[f] for f in known) <= current_phase + 1 and not tids:
            report.error("rtm-no-test", f"{rid} has a feature due by phase {current_phase + 1} but names no test")
        if row["status"] in DONE:
            if not tids:
                report.error("rtm-no-test", f"{rid} is {row['status']} but names no test")
            for fid in fids:
                if fid in features and features[fid]["status"] not in DONE:
                    report.error("rtm-feature-pending", f"{rid} is {row['status']} but feature {fid} is {features[fid]['status']}")
            for tid in tids:
                if tid not in covered:
                    report.error("rtm-test-missing", f"{rid} is {row['status']} but test {tid} is not found on any 'Covers:' line")
        elif fids and all(features.get(f, {}).get("status") in DONE for f in fids):
            report.warn("rtm-stale", f"{rid} is Planned although all its features are implemented")

    for fid in features:
        if fid not in referenced_features:
            report.error("feature-unjustified", f"feature {fid} is not required by any requirement")
    for tid, files in covered.items():
        if tid not in rtm_tests:
            report.error("test-orphan", f"test ID {tid} (in {', '.join(sorted(set(files)))}) is not declared in rtm.csv")

    _check_threats(comp / "threat_model.md", features, report)
    _check_method_cards(comp / "method_cards", rtm_tests, report)
    _check_packaged_cards(comp / "method_cards", root / "src" / "geoworkosint" / "method_cards", report)


def _check_threats(path: Path, features: dict[str, dict[str, str]], report: Report) -> None:
    if not path.is_file():
        report.error("missing-file", f"{path} does not exist")
        return
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        m = THREAT_ROW.match(line)
        if not m:
            continue
        tid = m.group(1)
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 5:
            report.error("threat-shape", f"{tid}: expected 5 columns, found {len(cells)}")
            continue
        if tid in seen:
            report.error("duplicate-id", f"threat model: duplicate {tid}")
        seen.add(tid)
        mitigations = _split(cells[3])
        if not mitigations:
            report.error("threat-unmitigated", f"{tid} names no mitigating feature")
        for fid in mitigations:
            if fid not in features:
                report.error("threat-feature", f"{tid}: unknown feature {fid!r}")
    if not seen:
        report.error("threat-empty", "threat model contains no threats")


def _check_packaged_cards(source: Path, packaged: Path, report: Report) -> None:
    """The package's copy of the method cards (GOV-09) must equal the source of truth."""
    if not packaged.is_dir():
        return
    a = {p.name: p.read_bytes() for p in source.glob("*.md")}
    b = {p.name: p.read_bytes() for p in packaged.glob("*.md")}
    for name in sorted(set(a) | set(b)):
        if a.get(name) != b.get(name):
            report.error("method-card-copy", f"{name}: the package's copy differs from compliance/method_cards "
                                             "(run scripts/sync_method_cards.py)")


def _check_method_cards(directory: Path, rtm_tests: set[str], report: Report) -> None:
    if not (directory / "TEMPLATE.md").is_file():
        report.error("missing-file", "method_cards/TEMPLATE.md does not exist")
    cards = [p for p in sorted(directory.glob("*.md")) if p.name != "TEMPLATE.md"]
    if not cards:
        report.error("method-card-none", "no method cards found")
    for card in [directory / "TEMPLATE.md", *cards]:
        if not card.is_file():
            continue
        text = card.read_text(encoding="utf-8")
        headings = re.findall(r"^## (.+?)\s*$", text, flags=re.MULTILINE)
        for section in METHOD_CARD_SECTIONS:
            if section not in headings:
                report.error("method-card-section", f"{card.name} lacks the section '{section}'")
        if card.name == "TEMPLATE.md":
            continue
        if re.search(r"^# Method card: <", text, flags=re.MULTILINE):
            report.error("method-card-placeholder", f"{card.name} still has the template title")
        bodies = re.split(r"^## .+$", text, flags=re.MULTILINE)[1:]
        for heading, body in zip(headings, bodies):
            if not body.strip() or body.strip() == "TBD":
                report.error("method-card-empty", f"{card.name}: section '{heading}' is empty")
        for tid in TEST_ID_ANYWHERE.findall(text):
            if tid not in rtm_tests:
                report.error("method-card-test", f"{card.name} cites {tid}, which is not in rtm.csv")


def check_schemas(report: Report) -> None:
    examples = sorted(schema_mod.EXAMPLES_DIR.glob("*.valid.json"))
    with_examples: set[str] = set()
    for name in schema_mod.SCHEMA_NAMES:
        path = schema_mod.SCHEMA_DIR / f"{name}.schema.json"
        if not path.is_file():
            report.error("schema-missing", f"{path.name} does not exist")
            continue
        try:
            Draft202012Validator.check_schema(schema_mod.load_schema(name))
        except Exception as exc:  # jsonschema.SchemaError and JSON errors
            report.error("schema-invalid", f"{path.name}: {exc}")
    for path in examples:
        stem = path.name[: -len(".valid.json")]
        try:
            name = schema_mod.schema_for_example(stem)
        except KeyError:
            report.error("example-orphan", f"{path.name} matches no schema")
            continue
        with_examples.add(name)
        errs = schema_mod.errors(name, json.loads(path.read_text(encoding="utf-8")))
        if errs:
            report.error("example-invalid", f"{path.name}: {errs[0].message}")
    for name in schema_mod.SCHEMA_NAMES:
        if name not in with_examples:
            report.error("schema-no-example", f"schema {name} has no valid example")


def run_all(root: Path) -> Report:
    report = Report()
    check_traceability(root, report)
    check_licences(root, report)
    check_schemas(report)
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="geoworkosint-compliance",
                                 description="Check the compliance register (frameworks, features, RTM, threats, method cards).")
    ap.add_argument("repo", nargs="?", default=".", help="the repository root (default: the current folder)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    report = run_all(Path(args.repo))
    for finding in report.findings:
        print(finding)
    print(f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
