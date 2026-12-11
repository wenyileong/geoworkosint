"""The interface in a real browser: every screen loads without script errors, and two people take a claim
from draft to final and export it, by clicking as a user would.

Covers: T-UI-009

Needs Playwright and an installed Chrome or Edge (GitHub's runners have Chrome); skipped otherwise. No browser
is downloaded: Playwright drives the one on the machine.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from geoworkosint.case import Case
from geoworkosint.infer.record import record_model_run
from geoworkosint.keys import Signer
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_any
from geoworkosint.ui import server
from geoworkosint_verifier.verify import PASS, verify_bundle, verify_case

from conftest import installed_browser, launch_chromium

BROWSER = installed_browser()
pytestmark = pytest.mark.skipif(BROWSER is None, reason="no installed Chrome or Edge to drive")
PASSES = {"u_lead": "lead pass phrase", "u_rev": "reviewer pass phrase"}
PAGES = ("overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods", "settings")


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    root = tmp_path_factory.mktemp("browser")
    keys = {u: Signer.generate(u) for u in PASSES}
    for u, k in keys.items():
        k.save(root / f"{u}.pem", PASSES[u])
    sc = generate("acoustic", 3)
    (root / "scenario.json").write_bytes(sc.to_bytes())
    with Case.create(root / "case", "Browser test (invented data)", keys["u_lead"], "Lead") as c:
        c.add_key(keys["u_rev"].public_key_hex, "u_rev", "Reviewer", "second analyst", roles=["reviewer"])
        s = c.ingest(root / "scenario.json")["outputs"][0]["sha256"]
        record_model_run(c, infer_any(sc), parents=[s])
    srv = server.AppServer(server.find_port(18951))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as pw:
        browser = launch_chromium(pw, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
        page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}") if "/api/" in r.url and r.status >= 500 else None)
        page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))   # the page uses its own dialogs
        yield root, f"http://127.0.0.1:{srv.server_address[1]}/", page, errors
        browser.close()
    srv.shutdown()
    srv.server_close()


def test_every_screen_loads_without_errors(ui):
    """Covers: T-UI-009"""
    root, url, page, errors = ui
    for name in PAGES:
        page.goto(url + "#/" + name)
        page.wait_for_load_state("networkidle")
        assert page.locator("main h1").first.is_visible(), name
    page.goto(url + "#/simulator")
    page.wait_for_load_state("networkidle")
    for kind in ("tracks", "acoustic"):
        page.get_by_label("Kind of scenario").select_option(kind)
        page.get_by_role("button", name="Generate").click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1500)
    # an M6 scenario counts tracks and sightings, not bearings
    page.get_by_label("Kind of scenario").select_option("tracks")
    page.get_by_role("button", name="Generate").click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    labels = page.locator(".kpi .label").all_inner_texts()
    assert "Sightings" in labels and "Bearings" not in labels
    assert errors == []


def test_two_people_take_a_claim_to_final_by_clicking(ui):
    """Covers: T-UI-009, T-UI-010"""
    root, url, page, errors = ui
    (root / "evidence.txt").write_text("evidence added from the browser", encoding="utf-8")
    page.goto(url + "#/cases")
    page.wait_for_load_state("networkidle")
    page.get_by_label("Case folder").fill(str(root / "case"))
    page.locator('[data-i18n="cases.inspect"]').click()
    page.wait_for_load_state("networkidle")
    assert page.locator(".case-title").inner_text() == "Browser test (invented data)"
    dlg = page.locator("dialog.modal")

    def confirm(text=None):
        """Fill the open dialog's reason (if any) and confirm it."""
        dlg.wait_for(state="visible")
        if text is not None:
            dlg.locator("textarea").last.fill(text)
        dlg.locator('button[type="submit"]').click()
        dlg.wait_for(state="detached")
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(400)

    def tab(name):
        page.get_by_role("tab", name=name).click()
        page.wait_for_timeout(300)

    def open_as(user):
        page.get_by_role("button", name="Open for work").click()
        dlg.wait_for(state="visible")
        dlg.locator('input[aria-label="Key file"]').fill(str(root / f"{user}.pem"))
        dlg.locator('input[aria-label="Your user id"]').fill(user)
        dlg.locator('input[aria-label="Key passphrase"]').fill(PASSES[user])
        dlg.locator('button[type="submit"]').click()
        dlg.wait_for(state="detached")
        page.wait_for_function("u => document.querySelector('#statusbar .sb-who').textContent.includes(u)", arg=user)
        assert page.locator(".case-who strong").inner_text() == user
        assert not page.locator('input[aria-label="Key passphrase"]').count()      # the passphrase is gone with the dialog

    def close():
        page.locator(".case-who").get_by_role("button", name="Close").click()
        page.wait_for_timeout(400)

    # a dialog requires what it says it requires, and Escape cancels it
    open_as("u_lead")
    tab("Evidence")
    page.locator('textarea[aria-label="Files or folders to add"]').fill(str(root / "evidence.txt"))
    page.get_by_role("button", name="Add to the case").click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)
    page.locator('.data-table input[type="search"]').fill("evidence.txt")
    assert page.locator(".data-table tbody tr").count() == 1                   # filtering works
    tab("Claims")
    page.locator('textarea[aria-label="Statement"]').fill("The sound source lay within the stated 95 per cent region.")
    runs = page.locator('select[aria-label="Model runs it rests on"]')
    page.wait_for_function("s => s.options.length > 0", arg=runs.element_handle())
    runs.select_option(index=0)
    page.get_by_role("button", name="Draft the claim").click()
    confirm("First draft from the browser test")
    page.get_by_role("button", name="Withdraw").click()
    dlg.locator('button[type="submit"]').click()                               # the reason is required here
    assert dlg.locator(".err-text").is_visible()
    page.keyboard.press("Escape")
    dlg.wait_for(state="detached")
    page.get_by_role("button", name="Submit for review").click()
    confirm()
    assert not page.get_by_role("button", name="Make final").count()          # no approval yet, so not offered
    tab("People")
    page.get_by_role("button", name="Add a member").click()
    dlg.wait_for(state="visible")
    from geoworkosint.keys import Signer
    dlg.locator('input[aria-label="User id"]').fill("u_aud")
    dlg.locator('input[aria-label="Name"]').fill("Auditor")
    dlg.locator('input[aria-label="Public key"]').fill(Signer.generate("u_aud").public_key_hex)
    confirm("External audit")
    assert page.locator(".data-table tbody tr").count() == 3
    close()

    open_as("u_rev")
    tab("Claims")
    assert not page.get_by_role("button", name="Draft the claim").count()   # a reviewer may not write claims
    page.get_by_role("button", name="Record the review").click()
    confirm("Checked against the scenario")
    assert not page.get_by_role("button", name="Make final").count()        # nor finalise
    assert not page.get_by_role("tab", name="Data protection").count()      # nor use the data-protection tools
    close()

    open_as("u_lead")
    tab("Claims")
    page.get_by_role("button", name="Make final").click()
    confirm()
    tab("Export and backup")
    page.locator('input[aria-label="New folder for the bundle"]').fill(str(root / "bundle"))
    page.get_by_role("button", name="Export", exact=True).click()
    confirm()
    page.wait_for_timeout(1500)
    tab("History")
    seqs = [int(x) for x in page.locator(".data-table tbody tr td:first-child").all_inner_texts()]
    assert seqs == sorted(seqs, reverse=True)                                  # newest first, as it says
    page.get_by_label("Type").select_option("object.export")
    assert page.locator(".data-table tbody tr").count() == 1
    close()

    assert errors == []
    assert verify_case(root / "case").outcome == PASS
    assert verify_bundle(root / "bundle").outcome == PASS
    from importlib import import_module
    claims = import_module("geoworkosint.reason.claims").claims(root / "case")
    assert [c["status"] for c in claims] == ["final"]


def test_in_the_program_window_files_come_from_dialogs_and_drops(ui, tmp_path):
    """Covers: T-UI-011"""
    _, _, page, errors = ui                         # the module's browser, pointed at a server with a window
    k = Signer.generate("u_lead")
    k.save(tmp_path / "lead.pem", PASSES["u_lead"])
    Case.create(tmp_path / "case", "Native window (invented data)", k, "Lead").close()
    for n in ("one.txt", "two.txt", "three.txt"):
        (tmp_path / n).write_text(n, encoding="utf-8")

    class Window:                                  # stands in for the program's window: answers file dialogs
        answers = [[str(tmp_path / "one.txt"), str(tmp_path / "two.txt")]]

        def create_file_dialog(self, dtype, **kw):
            return tuple(self.answers.pop(0)) if self.answers else None
    srv = server.AppServer(server.find_port(18971))
    srv.window = Window()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        page.goto(url + "#/cases")
        page.wait_for_load_state("networkidle")
        assert page.get_by_role("button", name="Browse…").count() == 1          # only in the program's window
        page.get_by_label("Case folder").fill(str(tmp_path / "case"))
        page.locator('[data-i18n="cases.inspect"]').click()
        page.wait_for_load_state("networkidle")
        page.get_by_role("button", name="Open for work").click()
        dlg = page.locator("dialog.modal")
        dlg.locator('input[aria-label="Key file"]').fill(str(tmp_path / "lead.pem"))
        dlg.locator('input[aria-label="Your user id"]').fill("u_lead")
        dlg.locator('input[aria-label="Key passphrase"]').fill(PASSES["u_lead"])
        dlg.locator('button[type="submit"]').click()
        page.wait_for_function("() => document.querySelector('#statusbar .sb-who').textContent.includes('u_lead')")   # signed in
        page.get_by_role("tab", name="Evidence").click()
        page.get_by_role("button", name="Add files…").click()                    # the stand-in dialog returns two files
        page.wait_for_function("() => document.querySelectorAll('.data-table tbody tr').length === 2")
        # a file dropped on the window arrives as a geowork-drop event with full paths (ui.window)
        page.evaluate("p => window.dispatchEvent(new CustomEvent('geowork-drop', {detail: [p]}))", str(tmp_path / "three.txt"))
        page.wait_for_function("() => document.querySelectorAll('.data-table tbody tr').length === 3")
        names = page.locator(".data-table tbody tr td.break").all_inner_texts()        # the names column
        assert sorted(names) == ["one.txt", "three.txt", "two.txt"]
        page.goto(url + "#/media")
        page.wait_for_load_state("networkidle")
        assert page.get_by_role("button", name="Browse…").count() == 1
        assert errors == []
    finally:
        srv.shutdown()
        srv.server_close()
    assert verify_case(tmp_path / "case").outcome == PASS
