"""Notices and the status bar (UI-15, 0.13 programme), and closing idle cases on time.

Covers: T-UI-015
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint.ui import api, server

P = {"u_lead": "lead pass phrase"}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture()
def case_dir(tmp_path):
    k = Signer.generate("u_lead")
    k.save(tmp_path / "u_lead.pem", P["u_lead"])
    Case.create(tmp_path / "case", "Status (invented data)", k, "Lead").close()
    return tmp_path


def _key(root):
    return {"file": str(root / "u_lead.pem"), "user_id": "u_lead", "passphrase": P["u_lead"]}


def test_idle_cases_are_reaped_and_the_limit_is_reported(case_dir):
    """Covers: T-UI-015"""
    cs = api.CaseSessions(idle_s=0.3)
    o = cs.open({"path": str(case_dir / "case"), "key": _key(case_dir)})
    assert o["idle_limit_s"] == 0.3
    assert cs.state({"session": o["session"]})["idle_limit_s"] == 0.3
    assert cs.reap() == 0
    time.sleep(0.5)
    assert cs.reap() == 1 and cs._open == {}
    with pytest.raises(api.ApiError) as e:
        cs.state({"session": o["session"]})
    assert e.value.code == "session_unknown"
    assert api.CaseSessions().idle_s == api.SESSION_IDLE_S == 3600


def test_the_server_closes_idle_cases_without_waiting_for_a_request(case_dir, monkeypatch):
    """Covers: T-UI-015"""
    monkeypatch.setattr(server, "REAP_EVERY_S", 0.1)
    srv = server.AppServer(server.find_port(19091))
    srv.cases.idle_s = 0.3
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/session/open", method="POST",
                                     data=json.dumps({"path": str(case_dir / "case"), "key": _key(case_dir)}).encode(),
                                     headers={"Content-Type": "application/json", "X-GeoWork-Token": srv.token})
        with OPENER.open(req, timeout=10) as r:
            assert json.loads(r.read())["idle_limit_s"] == 0.3
        assert len(srv.cases._open) == 1
        for _ in range(40):
            if not srv.cases._open:
                break
            time.sleep(0.05)
        assert srv.cases._open == {}                                         # closed with no request in between
    finally:
        srv.shutdown()
        srv.server_close()


browser_only = pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")


@browser_only
def test_status_bar_notices_and_the_idle_clock(case_dir):
    """Covers: T-UI-015"""
    playwright = pytest.importorskip("playwright.sync_api")
    srv = server.AppServer(server.find_port(19111))
    srv.cases.idle_s = 600                                                  # warns at 120 s left
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors: list[str] = []
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            page.clock.install()
            page.goto(url + "#/cases")
            page.wait_for_load_state("networkidle")
            bar = page.locator("#statusbar")
            assert bar.get_attribute("aria-label") == "Status"
            assert "No case open for work" in bar.inner_text()

            # an error stays until dismissed; ordinary notices go
            page.get_by_label("Case folder").fill(str(case_dir / "nowhere"))
            page.locator('[data-i18n="cases.inspect"]').click()
            toast = page.locator("#toast")
            toast.wait_for()
            assert "toast-error" in toast.get_attribute("class") and toast.get_attribute("aria-live") == "assertive"
            page.clock.run_for(20_000)
            assert toast.is_visible()
            toast.get_by_role("button", name="Dismiss").click()
            assert toast.is_hidden()

            page.get_by_label("Case folder").fill(str(case_dir / "case"))
            page.locator('[data-i18n="cases.inspect"]').click()
            page.get_by_role("button", name="Open for work").click()
            dlg = page.locator("dialog.modal")
            dlg.locator('input[aria-label="Key file"]').fill(str(case_dir / "u_lead.pem"))
            dlg.locator('input[aria-label="Your user id"]').fill("u_lead")
            dlg.locator('input[aria-label="Key passphrase"]').fill(P["u_lead"])
            dlg.locator('button[type="submit"]').click()
            page.wait_for_function("() => document.querySelector('#statusbar .sb-who').textContent.includes('u_lead')")
            page.clock.run_for(1_500)
            text = bar.inner_text()
            assert "Status (invented data)" in text and "u_lead" in text and "case lead" in text
            assert "Closes in 10 min if unused" in text
            assert bar.get_by_role("button", name="Keep open").is_hidden()

            page.get_by_role("tab", name="Summary").click()
            page.get_by_label("Note", exact=True).fill("Status note (invented).")
            page.get_by_role("button", name="Add a note").click()
            page.wait_for_function("() => /Note recorded/.test(document.getElementById('toast').textContent)")
            page.clock.run_for(7_000)
            assert toast.is_hidden()                                        # ordinary notices go after six seconds

            # the clock: a warning with Keep open before the limit
            page.clock.run_for(485_000)
            page.wait_for_function("() => /will close in/.test(document.getElementById('toast').textContent)")
            assert "toast-warn" in toast.get_attribute("class")
            assert bar.get_by_role("button", name="Keep open").is_visible()
            toast.get_by_role("button", name="Keep open").click()
            page.wait_for_function("() => /stays open/.test(document.getElementById('toast').textContent)")
            page.clock.run_for(1_500)
            assert "Closes in 10 min if unused" in bar.inner_text()
            assert len(srv.cases._open) == 1

            # and the end of it: the page says so, and the server closes the case too
            page.clock.run_for(605_000)
            page.wait_for_function("() => /closed after a period without use/.test(document.getElementById('toast').textContent)")
            page.get_by_role("button", name="Open for work").wait_for()
            assert "No case open for work" in bar.inner_text()
            for _ in range(40):
                if not srv.cases._open:
                    break
                time.sleep(0.05)
            assert srv.cases._open == {}

            # every notice can be read again
            bar.get_by_role("button", name="Notices").click()
            log = page.locator("dialog.modal").last
            items = log.locator(".notice-list li").all_inner_texts()
            assert any("Error" in x for x in items) and any("Note recorded" in x for x in items)
            assert any("closed after a period" in x for x in items)
            log.get_by_role("button", name="Close").click()
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
