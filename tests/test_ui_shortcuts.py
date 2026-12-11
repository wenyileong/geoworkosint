"""Keyboard shortcuts and their help overlay (UI-16, 0.14 programme).

Covers: T-UI-016
"""

from __future__ import annotations

import threading

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint.ui import server

pytestmark = pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
playwright = pytest.importorskip("playwright.sync_api")
P = {"u_lead": "lead pass phrase", "u_aud": "auditor pass phrase"}


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    root = tmp_path_factory.mktemp("keys")
    keys = {u: Signer.generate(u) for u in P}
    for u, k in keys.items():
        k.save(root / f"{u}.pem", P[u])
    with Case.create(root / "case", "Keys (invented data)", keys["u_lead"], "Lead") as c:
        c.add_key(keys["u_aud"].public_key_hex, "u_aud", "Auditor", "auditor", roles=["auditor"])
    srv = server.AppServer(server.find_port(19151))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as pw:
        browser = launch_chromium(pw, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
        page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
        yield root, f"http://127.0.0.1:{srv.server_address[1]}/", page, errors
        browser.close()
    srv.shutdown()
    srv.server_close()


def _hash(page):
    return page.evaluate("location.hash")


def _sign_in(page, url, root, user):
    page.goto(url + "#/cases")
    page.wait_for_load_state("networkidle")
    page.get_by_label("Case folder").fill(str(root / "case"))
    page.locator('[data-i18n="cases.inspect"]').click()
    page.get_by_role("button", name="Open for work").click()
    dlg = page.locator("dialog.modal")
    dlg.locator('input[aria-label="Key file"]').fill(str(root / f"{user}.pem"))
    dlg.locator('input[aria-label="Your user id"]').fill(user)
    dlg.locator('input[aria-label="Key passphrase"]').fill(P[user])
    dlg.locator('button[type="submit"]').click()
    page.wait_for_function("u => document.querySelector('#statusbar .sb-who').textContent.includes(u)", arg=user)
    page.locator("body").click(position={"x": 5, "y": 300})                 # focus out of any field


def test_help_overlay_and_page_keys(ui):
    """Covers: T-UI-016"""
    root, url, page, errors = ui
    page.goto(url + "#/overview")
    page.wait_for_load_state("networkidle")
    page.keyboard.press("?")
    d = page.get_by_role("dialog", name="Keyboard shortcuts")
    d.wait_for()
    text = d.inner_text()
    for want in ("Everywhere", "Go to a page", "In an open case", "Command palette", "Geodesy", "Show a section of the case"):
        assert want in text, want
    page.keyboard.press("g")
    page.keyboard.press("c")
    assert _hash(page) == "#/overview"                                       # nothing happens behind a dialog
    page.keyboard.press("Escape")
    assert page.locator("dialog.shortcuts").count() == 0
    for letter, page_hash in (("c", "#/cases"), ("g", "#/geodesy"), ("m", "#/media"), ("o", "#/overview")):
        page.keyboard.press("g")
        page.keyboard.press(letter)
        page.wait_for_function("h => location.hash === h", arg=page_hash)
    page.keyboard.press("g")
    page.keyboard.press("x")                                                 # no such page: nothing happens
    assert _hash(page) == "#/overview"
    before = page.evaluate("document.documentElement.dataset.theme || ''")
    page.keyboard.press("t")
    assert page.evaluate("document.documentElement.dataset.theme || ''") != before
    page.keyboard.press("t")
    assert errors == []


def test_keys_are_not_taken_from_text_fields(ui):
    """Covers: T-UI-016"""
    root, url, page, errors = ui
    page.goto(url + "#/cases")
    page.wait_for_load_state("networkidle")
    box = page.get_by_label("Case folder")
    box.click()
    page.keyboard.type("g g t ?")
    assert box.input_value() == "g g t ?" and _hash(page) == "#/cases" and page.locator("dialog").count() == 0
    box.fill("")
    assert errors == []


def test_case_keys_follow_roles(ui):
    """Covers: T-UI-016"""
    root, url, page, errors = ui
    _sign_in(page, url, root, "u_lead")
    assert page.get_by_role("tab", name="Analyses").get_attribute("aria-keyshortcuts") == "3"
    page.keyboard.press("3")
    tab = page.get_by_role("tab", name="Analyses")
    page.wait_for_function("() => document.activeElement && document.activeElement.dataset.tab === 'analyses'")
    assert tab.get_attribute("aria-selected") == "true"
    page.keyboard.press("6")
    page.wait_for_function("() => document.activeElement && document.activeElement.dataset.tab === 'history'")
    page.locator("body").click(position={"x": 5, "y": 300})
    page.keyboard.press("/")                                                 # the history table's filter
    page.wait_for_function("() => document.activeElement && document.activeElement.classList.contains('table-filter')")
    page.locator("body").click(position={"x": 5, "y": 300})
    page.keyboard.press("n")
    page.wait_for_function("() => document.activeElement && document.activeElement.getAttribute('aria-label') === 'Note'")
    page.locator("body").click(position={"x": 5, "y": 300})
    page.keyboard.press("a")
    page.wait_for_function("() => document.activeElement && document.activeElement.getAttribute('aria-label') === 'Files or folders to add'")
    page.locator('[data-i18n="work.close"]').click()
    _sign_in(page, url, root, "u_aud")
    page.keyboard.press("1")
    page.keyboard.press("a")                                                 # an auditor cannot add evidence
    page.wait_for_timeout(300)
    assert page.get_by_role("tab", name="Summary").get_attribute("aria-selected") == "true"
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") != "Files or folders to add"
    page.locator('[data-i18n="work.close"]').click()
    assert errors == []
