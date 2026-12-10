"""Command palette (UI-14, 0.13 programme), and notes and checkpoints in the workspace (restored in 0.13).

Covers: T-UI-014
"""

from __future__ import annotations

import threading

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.case import Case
from geoworkosint.inventory import load_events
from geoworkosint.keys import Signer
from geoworkosint.ui import server

pytestmark = pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
playwright = pytest.importorskip("playwright.sync_api")
P = {"u_lead": "lead pass phrase", "u_aud": "auditor pass phrase"}


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    root = tmp_path_factory.mktemp("palette")
    keys = {u: Signer.generate(u) for u in P}
    for u, k in keys.items():
        k.save(root / f"{u}.pem", P[u])
    with Case.create(root / "case", "Palette (invented data)", keys["u_lead"], "Lead") as c:
        c.add_key(keys["u_aud"].public_key_hex, "u_aud", "Auditor", "auditor", roles=["auditor"])
    srv = server.AppServer(server.find_port(19071))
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


def _palette(page):
    page.keyboard.press("Control+k")
    box = page.get_by_role("combobox", name="Command palette")
    box.wait_for()
    return box


def _labels(page):
    return page.locator(".palette-label").all_inner_texts()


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
    page.wait_for_function("u => document.querySelector('#statusbar .sb-who').textContent.includes(u)", arg=user)   # signed in


def test_pages_keys_and_closing(ui):
    """Covers: T-UI-014"""
    root, url, page, errors = ui
    page.goto(url + "#/overview")
    page.wait_for_load_state("networkidle")
    box = _palette(page)
    assert box.get_attribute("aria-expanded") == "true"
    labels = _labels(page)
    assert "Geodesy" in labels and "Switch light and dark" in labels and "Quit" in labels
    assert "Make a backup" not in labels                                     # no case open: no case actions
    box.fill("geod")
    assert _labels(page) == ["Geodesy"]
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.hash === '#/geodesy'")
    assert page.locator("dialog.palette").count() == 0
    box = _palette(page)
    box.fill("zzzz nothing")
    assert page.locator(".palette-empty").inner_text() == "Nothing matches."
    box.fill("")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    sel = page.locator('.palette-item[aria-selected="true"]')
    assert sel.count() == 1 and box.get_attribute("aria-activedescendant") == sel.get_attribute("id") == "palette-2"
    page.keyboard.press("ArrowUp")
    assert box.get_attribute("aria-activedescendant") == "palette-1"
    page.keyboard.press("Escape")
    assert page.locator("dialog.palette").count() == 0
    page.locator("#palette-btn").click()                                     # the top-bar button opens it too
    page.get_by_role("combobox", name="Command palette").wait_for()
    page.locator(".palette-label", has_text="Switch light and dark").click()
    page.wait_for_function("() => document.getElementById('theme-select').value !== 'system'")
    assert errors == []


def test_case_actions_follow_roles_and_run(ui):
    """Covers: T-UI-014"""
    root, url, page, errors = ui
    _sign_in(page, url, root, "u_lead")
    box = _palette(page)
    labels = _labels(page)
    for want in ("Show History", "Add a note", "Make a checkpoint", "Add evidence", "Add a member", "Make a backup…",
                 "Hand over or copy the whole case", "Close the case"):
        assert want in labels, want
    box.fill("note")
    page.keyboard.press("Enter")                                             # focuses the note box on Summary
    page.wait_for_function("() => document.activeElement && document.activeElement.getAttribute('aria-label') === 'Note'")
    page.keyboard.type("Palette note (invented).")
    page.get_by_role("button", name="Add a note").click()
    page.wait_for_function("() => /Note recorded/.test(document.getElementById('toast').textContent)")
    box = _palette(page)
    box.fill("checkpoint")
    page.keyboard.press("Enter")                                             # presses the button
    page.wait_for_function("() => /Checkpoint made/.test(document.getElementById('toast').textContent)")
    types = [e["type"] for e in load_events(root / "case")]
    assert "note" in types and "checkpoint" in types
    box = _palette(page)
    box.fill("member")
    page.keyboard.press("Enter")                                             # opens the add-member dialog
    page.locator("dialog.modal").get_by_text("Add a member").first.wait_for()
    page.keyboard.press("Escape")
    box = _palette(page)
    box.fill("close the case")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Open for work").wait_for()
    _sign_in(page, url, root, "u_aud")                                       # an auditor sees fewer actions
    _palette(page)
    labels = _labels(page)
    assert "Add a note" in labels and "Show History" in labels
    assert not {"Make a backup…", "Add a member", "Add evidence", "Hand over or copy the whole case"} & set(labels)
    page.keyboard.press("Escape")
    page.locator('[data-i18n="work.close"]').click()
    assert errors == []


def test_recent_cases_open_from_the_palette(ui):
    """Covers: T-UI-014"""
    root, url, page, errors = ui
    page.goto(url + "#/geodesy")
    page.wait_for_load_state("networkidle")
    box = _palette(page)
    box.fill("palette invented")                                             # the recent case's title
    assert page.locator(".palette-hint").first.inner_text() == str(root / "case")
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.hash === '#/cases'")
    page.get_by_role("button", name="Open for work").wait_for()             # checked without another click
    assert page.get_by_label("Case folder").input_value() == str(root / "case")
    assert errors == []
