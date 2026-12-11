"""Accessibility: every screen of the interface, in both themes, and the case workspace with its sign-in
dialog pass the WCAG 2.2 level A and AA rules that axe-core checks automatically.

Covers: T-UI-010

Needs a browser (see conftest.launch_chromium) and axe-core: set GEOWORK_AXE to the path of axe.min.js
(CI installs it with npm). Automated rules find only part of what an accessibility review would; they guard
against regressions in what they do find.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from conftest import installed_browser, launch_chromium
from geoworkosint.case import Case
from geoworkosint.infer.record import record_model_run
from geoworkosint.keys import Signer
from geoworkosint.sim import generate
from geoworkosint.sim.calibration import infer_any
from geoworkosint.ui import server

AXE = os.environ.get("GEOWORK_AXE")
pytestmark = pytest.mark.skipif(not (AXE and Path(AXE).is_file() and installed_browser()),
                                reason="set GEOWORK_AXE to axe-core's axe.min.js, with Chrome or Edge installed")
PAGES = ("overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods", "settings")
TABS = ("Summary", "Evidence", "Analyses", "Claims", "People", "History", "Export and backup", "Data protection")
RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]


def test_screens_and_case_workspace_pass_wcag_rules(tmp_path):
    """Covers: T-UI-010"""
    lead = Signer.generate("u_lead")
    lead.save(tmp_path / "lead.pem", "lead pass phrase")
    sc = generate("acoustic", 3)
    (tmp_path / "s.json").write_bytes(sc.to_bytes())
    with Case.create(tmp_path / "case", "Accessibility (invented data)", lead, "Lead") as c:
        s = c.ingest(tmp_path / "s.json")["outputs"][0]["sha256"]
        record_model_run(c, infer_any(sc), parents=[s])
    script = Path(AXE).read_text(encoding="utf-8")
    srv = server.AppServer(server.find_port(19031))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    problems: list[str] = []

    def audit(page, where):
        page.add_script_tag(content=script)
        for v in page.evaluate("async (tags) => (await axe.run(document, { runOnly: { type: 'tag', values: tags } })).violations"
                               ".map(v => v.impact + ' ' + v.id + ' at ' + v.nodes.slice(0, 2).map(n => n.target.join(' ')).join(', '))", RULES):
            problems.append(f"{where}: {v}")
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            # the page's content security policy rightly refuses injected scripts; it is lifted only for the checker
            page = browser.new_page(viewport={"width": 1440, "height": 900}, bypass_csp=True)
            for theme in ("light", "dark"):
                page.goto(url + "#/overview")
                page.wait_for_load_state("networkidle")
                page.locator("#theme-select").select_option(theme)
                for name in PAGES:
                    page.goto(url + "#/" + name)
                    page.wait_for_load_state("networkidle")
                    if name == "simulator":
                        page.get_by_role("button", name="Generate").click()
                        page.wait_for_load_state("networkidle")
                        page.wait_for_timeout(1500)
                    audit(page, f"{name} ({theme})")
            page.goto(url + "#/cases")
            page.wait_for_load_state("networkidle")
            page.get_by_label("Case folder").fill(str(tmp_path / "case"))
            page.locator('[data-i18n="cases.inspect"]').click()
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="Open for work").click()
            audit(page, "sign-in dialog")
            dlg = page.locator("dialog.modal")
            dlg.locator('input[aria-label="Key file"]').fill(str(tmp_path / "lead.pem"))
            dlg.locator('input[aria-label="Your user id"]').fill("u_lead")
            dlg.locator('input[aria-label="Key passphrase"]').fill("lead pass phrase")
            dlg.locator('button[type="submit"]').click()
            page.wait_for_function("() => document.querySelector('#statusbar .sb-who').textContent.includes('u_lead')")
            for tab in TABS:
                page.get_by_role("tab", name=tab).click()
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(300)
                audit(page, f"case workspace: {tab}")
            page.get_by_role("tab", name="Evidence").click()                       # 0.13: transfer dialogs
            page.locator(".data-table tbody tr input[type=checkbox]").first.check()
            page.get_by_role("button", name="Send chosen to another case…").click()
            audit(page, "send-objects dialog")
            page.keyboard.press("Escape")
            page.get_by_role("tab", name="Export and backup").click()
            page.get_by_role("button", name="Hand over or copy…").click()
            audit(page, "hand-over dialog")
            page.keyboard.press("Escape")
            for theme in ("light", "dark"):                                        # 0.14: shortcuts overlay
                page.locator("#theme-select").select_option(theme)
                page.locator("body").click(position={"x": 5, "y": 300})
                page.keyboard.press("?")
                page.get_by_role("dialog", name="Keyboard shortcuts").wait_for()
                audit(page, f"keyboard shortcuts ({theme})")
                page.keyboard.press("Escape")
            for theme in ("light", "dark"):                                        # 0.13: command palette
                page.locator("#theme-select").select_option(theme)
                page.keyboard.press("Control+k")
                page.get_by_role("combobox", name="Command palette").wait_for()
                page.keyboard.press("ArrowDown")
                audit(page, f"command palette ({theme})")
                page.keyboard.press("Escape")
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert problems == []
