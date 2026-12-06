"""The packaged program: launcher dispatch, bundled workers, the self-test and the optional native window."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _launcher():
    spec = importlib.util.spec_from_file_location("gwo_launcher", ROOT / "packaging" / "launcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_launcher_commands(capsys):
    """Covers: T-PKG-001"""
    launcher = _launcher()
    assert launcher.main(["GeoWorkOSINT", "version"]) == 0
    assert "GeoWork OSINT" in capsys.readouterr().out
    assert launcher.main(["GeoWorkOSINT", "nonsense"]) == 2
    with pytest.raises(SystemExit):
        launcher.main(["GeoWorkOSINT", "verify", "--help"])


def test_launcher_runs_only_its_own_workers(tmp_path):
    """Covers: T-PKG-001"""
    launcher = _launcher()
    evil = tmp_path / "worker.py"
    evil.write_text("raise SystemExit(0)", encoding="utf-8")
    assert launcher._run_worker(["exe", "-I", str(evil), "vector", "x"]) == 2
    assert launcher._run_worker(["exe", "--port", "1"]) is None
    # the real geodata worker, run the way the packaged program runs it, in a fresh process
    gj = tmp_path / "a.geojson"
    gj.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {
        "type": "Point", "coordinates": [101.6, 3.1]}}]}), encoding="utf-8")
    code = ("import importlib.util,sys;s=importlib.util.spec_from_file_location('l',sys.argv[1]);m=importlib.util.module_from_spec(s);"
            "s.loader.exec_module(m);sys.exit(m.main(['exe','-I',sys.argv[2],'vector',sys.argv[3]]))")
    worker = ROOT / "src" / "geoworkosint" / "geodata" / "worker.py"
    out = subprocess.run([sys.executable, "-c", code, str(ROOT / "packaging" / "launcher.py"), str(worker), str(gj)],
                         capture_output=True, timeout=120)
    assert out.returncode == 0, out.stderr.decode(errors="replace")[-500:]
    assert json.loads(out.stdout)["features"]


def test_selftest_passes_from_source(capsys):
    """Covers: T-PKG-002"""
    from geoworkosint.ui.selftest import run
    assert run([]) == 0
    out = capsys.readouterr().out
    assert "Self-test passed." in out and "FAIL" not in out


def test_spec_ships_what_the_program_reads():
    """Covers: T-PKG-002"""
    spec = (ROOT / "packaging" / "geoworkosint.spec").read_text(encoding="utf-8")
    for needed in ('"pyworker.py"', '"worker.py"', '"ui" / "web"', '"schemas"', '"method_cards"', '"geoworkosint_verifier"'):
        assert needed in spec, needed
    assert "COLLECT(" in spec          # a folder build: workers start without unpacking the program again
    # Packages in the locked build environment that read their own data files when imported must have
    # them collected: jsonschema imports rfc3987_syntax, which reads a Lark grammar (0.11.0 build failure).
    import re
    locked = set(re.findall(r"^([a-z0-9_.\-]+)==", (ROOT / "requirements" / "build-windows.txt").read_text(encoding="utf-8"), re.M))
    for dist, module in (("rfc3987-syntax", "rfc3987_syntax"), ("lark", "lark")):
        if dist in locked:
            assert f'"{module}"' in spec, f"{module} is in the build environment but its data files are not collected"


class FakeWebview:
    def __init__(self):
        self.settings = {"ALLOW_DOWNLOADS": False}
        self.created = None
        self.destroyed = False

    def create_window(self, title, url, **kw):
        self.created = (title, url, kw)
        fake = self

        class Window:
            def destroy(self):
                fake.destroyed = True
        return Window()

    def start(self, **kw):
        self.started = kw


def test_native_window_wraps_the_same_server():
    """Covers: T-PKG-003"""
    import time
    import urllib.request

    from geoworkosint.ui.server import serve
    from geoworkosint.ui.window import open_window
    srv = serve(None)
    wv = FakeWebview()
    open_window(srv, wv, start=False)
    try:
        title, url, kw = wv.created
        assert title == "GeoWork OSINT" and url == srv.url and kw["min_size"] == (960, 640)
        assert wv.settings["ALLOW_DOWNLOADS"] is True
        assert b"geowork-token" in urllib.request.urlopen(url, timeout=10).read()
    finally:
        srv.shutdown()                  # as the interface's Quit button does
    for _ in range(50):
        if wv.destroyed:
            break
        time.sleep(0.05)
    assert wv.destroyed                 # the window closes with the server
    srv.server_close()


def test_window_falls_back_to_the_browser(monkeypatch):
    """Covers: T-PKG-003"""
    from geoworkosint.ui import window
    called = {}
    monkeypatch.setattr(window, "available", lambda: False)
    monkeypatch.setattr(window, "browser_main", lambda argv: called.setdefault("argv", argv) and 0 or 0)
    assert window.main(["--port", "8123"]) == 0
    assert called["argv"] == ["--port", "8123"]


def test_licence_policy_knows_distribution_exceptions():
    """Covers: T-PKG-002"""
    from geoworkosint.compliance import licence_tier
    assert licence_tier("GPL-2.0-or-later WITH Bootloader-exception") == "A"     # PyInstaller's bootloader
    assert licence_tier("GPL-2.0-or-later WITH Classpath-exception-2.0") == "B"  # not a recognised exception
    assert licence_tier("GPL-3.0-only") == "B"


def test_method_cards_travel_with_the_package(tmp_path, monkeypatch):
    """Covers: T-GOV-009"""
    src = sorted(p.name for p in (ROOT / "compliance" / "method_cards").glob("*.md"))
    pkg = ROOT / "src" / "geoworkosint" / "method_cards"
    assert sorted(p.name for p in pkg.glob("*.md")) == src
    for name in src:
        assert (pkg / name).read_bytes() == (ROOT / "compliance" / "method_cards" / name).read_bytes(), name
    # an installed copy (no checkout around it) finds the package's own cards
    import importlib
    cr = importlib.import_module("geoworkosint.report.case_report")
    fake = tmp_path / "site" / "geoworkosint" / "report" / "case_report.py"
    fake.parent.mkdir(parents=True)
    (tmp_path / "site" / "geoworkosint" / "method_cards").mkdir()
    (tmp_path / "site" / "geoworkosint" / "method_cards" / "m6-tracks.md").write_text("# card", encoding="utf-8")
    monkeypatch.setattr(cr, "__file__", str(fake))
    assert cr.method_card_dir() == tmp_path / "site" / "geoworkosint" / "method_cards"
