"""Phase 9 (work package 9.7): the software's own supply chain.

Covers: T-GOV-007

The Windows program is built only from packages pinned with hashes; the lock agrees with what pyproject.toml
asks for; the build writes a CycloneDX bill of materials and has GitHub sign a provenance statement.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements" / "build-windows.txt"


def _lock() -> dict[str, tuple[Version, list[str]]]:
    pins: dict[str, tuple[Version, list[str]]] = {}
    name = None
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)", line)
        if m:
            name = canonicalize_name(m.group(1))
            pins[name] = (Version(m.group(2)), [])
        elif name and line.strip().startswith("--hash=sha256:"):
            pins[name][1].append(line.strip().split(":", 1)[1].rstrip(" \\"))
        elif line.strip() and not line.lstrip().startswith("#"):
            name = None if not line.startswith(" ") else name
    return pins


def test_lockfile_is_hashed_and_agrees_with_pyproject():
    """Covers: T-GOV-007"""
    pins = _lock()
    assert len(pins) > 40
    for name, (_, hashes) in pins.items():
        assert hashes and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes), f"{name} is not pinned by hash"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    spec = (ROOT / "scripts" / "lock_build.py").read_text(encoding="utf-8")
    extras = json.loads(re.search(r"EXTRAS = (\[.*?\])", spec).group(1))
    wanted = list(project["dependencies"]) + [d for e in extras for d in project["optional-dependencies"][e]]
    for raw in wanted:
        req = Requirement(raw)
        if req.marker and not req.marker.evaluate({"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt",
                                                     "python_version": "3.12", "python_full_version": "3.12.0"}):
            continue
        name = canonicalize_name(req.name)
        assert name in pins, f"{req.name} is asked for by pyproject.toml but missing from the lock; run scripts/lock_build.py"
        assert req.specifier.contains(pins[name][0], prereleases=True), f"{req.name} {pins[name][0]} does not satisfy {req.specifier}"
    for tool in ("pyinstaller", "setuptools", "cyclonedx-bom"):
        assert tool in pins
    # the build installs from the lock alone, writes a bill of materials and signs its provenance
    wf = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "--require-hashes --no-deps -r requirements/build-windows.txt" in wf
    assert "--no-deps --no-build-isolation ." in wf
    assert "cyclonedx_py environment" in wf and "sbom.cdx.json" in wf
    assert "actions/attest-build-provenance" in wf and "id-token: write" in wf
    assert "--require-hashes" in (ROOT / "scripts" / "build_windows.bat").read_text(encoding="utf-8")


def test_bill_of_materials_lists_the_environment(tmp_path):
    """Covers: T-GOV-007"""
    pytest.importorskip("cyclonedx_py")
    out = tmp_path / "sbom.cdx.json"
    r = subprocess.run([sys.executable, "-m", "cyclonedx_py", "environment", "--pyproject", str(ROOT / "pyproject.toml"),
                        "--output-format", "JSON", "--output-file", str(out)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    bom = json.loads(out.read_text(encoding="utf-8"))
    assert bom["bomFormat"] == "CycloneDX"
    assert bom["metadata"]["component"]["name"] == "geoworkosint"
    names = {c["name"].lower() for c in bom["components"]}
    assert {"cryptography", "jsonschema", "numpy"} <= names
    with_licence = [c for c in bom["components"] if c.get("licenses")]
    assert len(with_licence) > len(bom["components"]) // 2


def test_nightly_fuzzing_is_scheduled():
    """Covers: T-GOV-008"""
    wf = (ROOT / ".github" / "workflows" / "fuzz.yml").read_text(encoding="utf-8")
    assert "schedule:" in wf and "cron:" in wf and "HYPOTHESIS_PROFILE: nightly" in wf and "tests/fuzz" in wf
    # the nightly job must install what CI installs, or targets fail on imports rather than on findings
    import re
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    extras = lambda text: set(re.search(r'pip install -e "\.\[([a-z,]+)\]"', text).group(1).split(","))
    assert extras(ci) <= extras(wf)
    conf = (ROOT / "tests" / "fuzz" / "conftest.py").read_text(encoding="utf-8")
    assert 'register_profile("nightly"' in conf
