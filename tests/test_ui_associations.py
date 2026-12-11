"""Opening paths given at start or by launching again; .gwbackup; the installer's optional associations
(UI-19, 0.14 programme). The registry itself is checked on Windows by the build-windows workflow.

Covers: T-UI-019
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.backup import MAGIC
from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint.ui import instance, server
from geoworkosint.ui.opening import Pending, classify

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture()
def things(tmp_path):
    k = Signer.generate("u_lead")
    k.save(tmp_path / "k.pem", "lead pass phrase")
    Case.create(tmp_path / "case", "Opened from outside (invented data)", k, "Lead").close()
    (tmp_path / "plain").mkdir()
    (tmp_path / "copy.gwbackup").write_bytes(MAGIC + b"{}\n")
    (tmp_path / "notes.txt").write_text("not a backup")
    return tmp_path


def test_what_a_path_is(things):
    """Covers: T-UI-019"""
    assert classify(str(things / "case"))["kind"] == "case"
    assert classify(str(things / "plain"))["kind"] == "folder"
    assert classify(str(things / "copy.gwbackup"))["kind"] == "backup"
    assert classify(str(things / "notes.txt"))["kind"] == "unknown"
    assert classify(str(things / "nowhere"))["kind"] == "missing"
    p = Pending()
    assert p.take() is None
    p.put(str(things / "case"))
    assert p.take()["kind"] == "case" and p.take() is None               # taken once


def _get(port, path, token=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{path}", headers={"X-GeoWork-Token": token} if token else {})
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


def test_a_second_launch_hands_its_path_to_the_running_program(things, tmp_path, monkeypatch):
    """Covers: T-UI-019"""
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path / "s"))
    srv = server.AppServer(server.find_port(19291))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        assert instance.claim(srv, "browser")
        opened = []
        monkeypatch.setattr(server.webbrowser, "open", lambda url: opened.append(url))
        assert server.main(["--open", str(things / "copy.gwbackup")]) == 0          # handed over, not started
        assert opened == [srv.url]
        assert _get(port, "pending")[0] == 403                                       # names a path: token needed
        code, got = _get(port, "pending", srv.token)
        assert code == 200 and got["open"] == {"path": str(things / "copy.gwbackup"), "kind": "backup"}
        assert _get(port, "pending", srv.token)[1] == {"open": None}                 # once
        calls = []

        class Window:                                                                # in the program's own window
            on_top = False
            def restore(self): pass
            def show(self): pass
            def evaluate_js(self, js): calls.append(js)
        srv.window = Window()
        assert instance.hand_over(instance.running(), str(things / "case")) == {"focused": "window"}
        assert calls == ['window.GeoWork && window.GeoWork.command("pending")']
        assert _get(port, "pending", srv.token)[1]["open"]["kind"] == "case"
        instance.release(srv)
    finally:
        srv.shutdown()
        srv.server_close()


def test_open_on_start_and_backups_get_their_extension(things, tmp_path, monkeypatch):
    """Covers: T-UI-019"""
    pytest.importorskip("pyrage")
    from geoworkosint.ui import api
    cs = api.CaseSessions()
    sid = cs.open({"path": str(things / "case"), "key": {"file": str(things / "k.pem"), "user_id": "u_lead", "passphrase": "lead pass phrase"}})["session"]
    r = cs.act("backup", {"session": sid, "out": str(tmp_path / "nightly"), "passphrase": "a long backup passphrase"})
    assert r["result"]["path"].endswith("nightly.gwbackup") and classify(r["result"]["path"])["kind"] == "backup"
    r = cs.act("backup", {"session": sid, "out": str(tmp_path / "named.bak"), "passphrase": "a long backup passphrase"})
    assert r["result"]["path"].endswith("named.bak")                                 # a chosen extension is kept
    cs.close_all()


@pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
def test_the_page_opens_what_it_is_given(things, tmp_path, monkeypatch):
    """Covers: T-UI-019"""
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path / "s"))
    srv = server.AppServer(server.find_port(19311))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors: list[str] = []
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            srv.pending.put(str(things / "copy.gwbackup"))                           # as with --open at start
            page.goto(url + "#/overview")
            dlg = page.get_by_role("dialog", name="Restore a backup")
            dlg.wait_for()
            assert page.evaluate("location.hash") == "#/cases"
            assert dlg.get_by_label("Backup file").input_value() == str(things / "copy.gwbackup")
            page.keyboard.press("Escape")
            srv.pending.put(str(things / "case"))                                    # as from the folder menu
            page.evaluate("window.GeoWork.command('pending')")
            page.get_by_role("button", name="Open for work").wait_for()
            assert page.get_by_label("Case folder").input_value() == str(things / "case")
            srv.pending.put(str(things / "notes.txt"))
            page.evaluate("window.GeoWork.command('pending')")
            page.wait_for_function("() => /not a case folder or a GeoWork backup/.test(document.getElementById('toast').textContent)")
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
