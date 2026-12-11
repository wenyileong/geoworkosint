"""Settings page and settings kept in the user's settings folder (UI-17, 0.14 programme).

Covers: T-UI-017
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.ui import server
from geoworkosint.ui.settings import DEFAULTS, Settings, SettingsError

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def test_settings_file_checks_every_value(tmp_path):
    """Covers: T-UI-017"""
    st = Settings(tmp_path / "s" / "settings.json")
    assert st.get() == DEFAULTS                                             # no file yet: the defaults
    cur = st.update({"theme": "dark", "idle_minutes": 30, "recent": [{"path": "/c/a", "title": "A", "user": "u"},
                                                                     {"path": "/c/a", "title": "duplicate"}]})
    assert cur["theme"] == "dark" and cur["idle_minutes"] == 30 and cur["recent"] == [{"path": "/c/a", "title": "A", "user": "u"}]
    assert Settings(st.path).get()["theme"] == "dark"                       # written
    if os.name == "posix":
        assert (st.path.stat().st_mode & 0o777) == 0o600
    for bad, field in (({"colour": "red"}, "colour"), ({"idle_minutes": 45}, "idle_minutes"), ({"theme": "pink"}, "theme"),
                       ({"update_check": "yes"}, "update_check"), ({"start_folder": "a\nb"}, "start_folder"),
                       ({"recent": [{"path": "/x", "passphrase": "secret"}]}, "recent"),
                       ({"recent": [{"title": "no path"}]}, "recent"), ({"recent": [{"path": str(i)} for i in range(9)]}, "recent")):
        with pytest.raises(SettingsError) as e:
            st.update(bad)
        assert e.value.field == field
    assert "secret" not in st.path.read_text()
    data = json.loads(st.path.read_text())
    data["theme"] = "pink"                                                  # edited by hand: that value is ignored
    st.path.write_text(json.dumps(data))
    assert st.get()["theme"] == "system" and st.get()["idle_minutes"] == 30
    st.path.write_text("{not json")
    assert st.get() == DEFAULTS


def _req(port, method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-GeoWork-Token"] = token
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{path}", method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_settings_routes(tmp_path, monkeypatch):
    """Covers: T-UI-017"""
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path))
    (tmp_path / "settings.json").write_text(json.dumps({"idle_minutes": 15}))
    srv = server.AppServer(server.find_port(19171))
    assert srv.cases.idle_s == 900                                          # the setting applies from the start
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        assert _req(port, "GET", "settings")[0] == 403                      # names folders and users: token needed
        code, got = _req(port, "GET", "settings", srv.token)
        assert code == 200 and got["idle_minutes"] == 15 and got["file"] == str(tmp_path / "settings.json")
        code, got = _req(port, "POST", "settings", srv.token, {"idle_minutes": 120})
        assert code == 200 and srv.cases.idle_s == 7200
        code, got = _req(port, "POST", "settings", srv.token, {"recent": [{"path": "/x", "passphrase": "p"}]})
        assert code == 400 and got["error"] == "field_invalid" and got["params"]["field"] == "recent"
        assert _req(port, "POST", "settings", None, {"theme": "dark"})[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
def test_settings_page_moves_old_storage_and_survives_a_new_port(tmp_path, monkeypatch):
    """Covers: T-UI-017"""
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path / "s"))
    old = {"theme": "dark", "mode": "technical",
           "recent": json.dumps([{"path": str(tmp_path / "c1"), "title": "Old case one", "user": "u_x", "passphrase": "leaked?"},
                                 {"path": str(tmp_path / "c2"), "title": "Old case two"}])}
    errors: list[str] = []

    def serve(p):
        srv = server.AppServer(server.find_port(p))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_address[1]}/"
    srv, url = serve(19191)
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            # an earlier version's storage at this address, there before the program's own script first runs
            ctx.add_init_script("""(o => { try { if (location.port === '%s') for (const [k, v] of Object.entries(o))
                localStorage.setItem('geowork.' + k, v); } catch (e) {} })(%s)""" % (url.split(":")[2].rstrip("/"), json.dumps(old)))
            page.goto(url + "#/overview")
            page.wait_for_load_state("networkidle")
            page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
            stored = json.loads((tmp_path / "s" / "settings.json").read_text())
            assert stored["migrated"] and stored["theme"] == "dark" and stored["mode"] == "technical"
            assert [x["title"] for x in stored["recent"]] == ["Old case one", "Old case two"]
            assert "leaked" not in (tmp_path / "s" / "settings.json").read_text()     # the passphrase was not carried over

            page.keyboard.press("g")
            page.keyboard.press("p")                                        # Settings by keyboard
            page.wait_for_function("() => location.hash === '#/settings'")
            assert "Old case two" in page.locator("main").inner_text()
            page.get_by_label("Theme", exact=True).select_option("light")
            page.wait_for_function("() => document.getElementById('theme-select').value === 'light'")
            page.get_by_label("Close an unused case after").select_option("30")
            page.wait_for_function("() => /Saved/.test(document.getElementById('toast').textContent)")
            assert srv.cases.idle_s == 1800
            page.get_by_label("Folder that file dialogs open in").fill(str(tmp_path))
            page.get_by_label("Folder that file dialogs open in").press("Tab")
            page.get_by_role("button", name=f"Remove from the recent list: {tmp_path / 'c1'}").click()
            page.wait_for_function("() => !document.querySelector('main').textContent.includes('Old case one')")
            page.wait_for_timeout(300)
            stored = json.loads((tmp_path / "s" / "settings.json").read_text())
            assert stored["theme"] == "light" and stored["idle_minutes"] == 30 and stored["start_folder"] == str(tmp_path)
            assert [x["title"] for x in stored["recent"]] == ["Old case two"]
            ctx.close()
            srv.shutdown(); srv.server_close()

            srv, url = serve(19211)                                         # a new run on another port, a fresh browser
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.goto(url + "#/cases")
            page.wait_for_load_state("networkidle")
            assert page.evaluate("document.documentElement.dataset.theme") == "light"
            assert srv.cases.idle_s == 1800
            assert "Old case two" in page.locator("main").inner_text()      # the recent list is still there
            page.goto(url + "#/settings")
            page.get_by_role("button", name="Forget all recent cases").click()
            page.locator("dialog.modal button[type=submit]").click()
            page.get_by_text("No recent cases.").wait_for()
            assert json.loads((tmp_path / "s" / "settings.json").read_text())["recent"] == []
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
