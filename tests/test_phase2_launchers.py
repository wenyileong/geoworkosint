"""Launchers in front of external tools (Chocolatey and Scoop shims) are followed to the real program.

Covers: T-EXTRACT-006
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from geoworkosint.extract import tools
from geoworkosint.extract.tools import Launcher, ToolInfo, parse_scoop_shim, parse_shimgen_help, resolve_launcher


def _sha(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _executable(path: Path, body: str) -> Path:
    """A small program that runs on this platform (a shell script, or a .bat file on Windows)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = path.with_suffix(".bat")
        path.write_text("@echo off\r\n" + body.replace("\n", "\r\n"), encoding="utf-8")
    else:
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def choco(tmp_path, monkeypatch):
    root = tmp_path / "chocolatey"
    (root / "lib").mkdir(parents=True)
    monkeypatch.setenv("ChocolateyInstall", str(root))
    return root


def test_shimgen_help_parsing(tmp_path):
    shim = tmp_path / "bin" / "tool.exe"
    target = tmp_path / "lib" / "t" / "tool.exe"
    assert parse_shimgen_help(f" Shim help\n  Target: '{target}'\n", shim) == target
    assert parse_shimgen_help('target = "../lib/t/tool.exe"', shim) == shim.parent / "../lib/t/tool.exe"
    assert parse_shimgen_help("no target here\nTargeted nothing", shim) is None
    assert parse_shimgen_help("Target: ''", shim) is None


def test_scoop_shim_parsing(tmp_path):
    shim = tmp_path / "shims" / "tool.exe"
    target = tmp_path / "apps" / "tool" / "current" / "tool.exe"
    assert parse_scoop_shim(f'path = "{target}"\nargs = -x\n', shim) == target
    assert parse_scoop_shim("args = -x\n", shim) is None


def test_chocolatey_shim_is_followed_to_the_program(choco):
    real = _executable(choco / "lib" / "faketool" / "tools" / "faketool", "echo faketool 1.0\n")
    shim = _executable(choco / "bin" / "faketool", f"echo  Target: '{real}'\n")
    path, launcher = resolve_launcher(str(shim))
    assert Path(path) == real.resolve()
    assert launcher == Launcher("chocolatey_shim", str(shim), _sha(shim), True)


def test_unresolvable_chocolatey_shim_is_recorded_as_unresolved(choco):
    shim = _executable(choco / "bin" / "faketool", "echo nothing useful\n")
    path, launcher = resolve_launcher(str(shim))
    assert path == str(shim)
    assert launcher is not None and launcher.resolved is False and launcher.sha256 == _sha(shim)


def test_shim_pointing_at_itself_or_a_missing_file_is_unresolved(choco):
    shim = _executable(choco / "bin" / "faketool", "echo Target: 'missing.exe'\n")
    assert resolve_launcher(str(shim))[1].resolved is False
    shim2 = choco / "bin" / ("selfie.bat" if sys.platform == "win32" else "selfie")
    _executable(choco / "bin" / "selfie", f"echo Target: '{shim2}'\n")
    assert resolve_launcher(str(shim2))[1].resolved is False


def test_scoop_shim_is_followed(tmp_path):
    real = _executable(tmp_path / "apps" / "faketool" / "current" / "faketool", "echo 1\n")
    shim = _executable(tmp_path / "shims" / "faketool", "echo shim\n")
    shim.with_suffix(".shim").write_text(f'path = "{real}"\n', encoding="utf-8")
    path, launcher = resolve_launcher(str(shim))
    assert Path(path) == real.resolve()
    assert launcher.kind == "scoop_shim" and launcher.resolved and launcher.sha256 == _sha(shim)


def test_an_ordinary_program_has_no_launcher(tmp_path):
    prog = _executable(tmp_path / "plain" / "faketool", "echo 1\n")
    assert resolve_launcher(str(prog)) == (str(prog), None)


def test_discover_runs_and_hashes_the_target_not_the_shim(choco, monkeypatch):
    real = _executable(choco / "lib" / "faketool" / "tools" / "faketool", "echo faketool 7.25\n")
    shim = _executable(choco / "bin" / "faketool", f"echo  Target: '{real}'\n")
    monkeypatch.setenv("GWO_FAKETOOL", str(shim))
    tools.discover.cache_clear()
    try:
        info = tools.discover("faketool", "faketool", ("-ver",))
    finally:
        tools.discover.cache_clear()
    assert info is not None and info.version == "faketool 7.25"
    assert Path(info.path) == real.resolve() and info.binary_sha256 == _sha(real)
    rec = info.record(["-j"])
    assert rec["launcher"] == {"kind": "chocolatey_shim", "sha256": _sha(shim), "resolved": True}


def test_tool_record_with_launcher_is_schema_valid():
    from jsonschema import Draft202012Validator
    from geoworkosint.schemas import registry
    v = Draft202012Validator({"$ref": "https://wenyileong.github.io/geoworkosint/schemas/common.schema.json#/$defs/tool"},
                             registry=registry())
    rec = ToolInfo("x", "/p", "1", "a" * 64, Launcher("chocolatey_shim", "/s", "b" * 64, True)).record(["-j"])
    assert rec["launcher"] == {"kind": "chocolatey_shim", "sha256": "b" * 64, "resolved": True}
    assert not list(v.iter_errors(rec))
    assert not list(v.iter_errors(ToolInfo("x", "/p", "1", "a" * 64).record([])))
    assert list(v.iter_errors(dict(rec, launcher={"kind": "other", "sha256": "b" * 64, "resolved": True})))


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("choco"), reason="needs Chocolatey on Windows")
def test_real_chocolatey_tools_resolve_to_their_programs():
    """On the Windows CI runner the extractors come from Chocolatey: none may be recorded by its shim."""
    tools.discover.cache_clear()
    checked = 0
    for name, exe, args in (("exiftool", "exiftool", ("-ver",)), ("ffprobe", "ffprobe", ("-version",)),
                            ("mediainfo", "mediainfo", ("--Version",))):
        info = tools.discover(name, exe, args)
        if info is None or info.launcher is None:
            continue
        checked += 1
        assert info.launcher.resolved, f"{name}: shim at {info.launcher.path} was not followed"
        assert info.binary_sha256 != info.launcher.sha256
        assert "\\bin\\" not in info.path.lower() or "\\lib\\" in info.path.lower()
        print(name, info.launcher.path, "->", info.path)
    assert checked or os.environ.get("CI") is None
