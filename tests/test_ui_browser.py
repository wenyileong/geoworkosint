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
PAGES = ("overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods")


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
        page.on("dialog", lambda d: d.accept("Checked in the browser test"))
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
    """Covers: T-UI-009"""
    root, url, page, errors = ui
    page.goto(url + "#/cases")
    page.wait_for_load_state("networkidle")
    page.get_by_label("Case folder").fill(str(root / "case"))
    page.locator('[data-i18n="cases.inspect"]').click()
    page.wait_for_load_state("networkidle")

    def open_as(user):
        page.locator('input[aria-label="Key file"]').fill(str(root / f"{user}.pem"))
        page.locator('input[aria-label="Your user id"]').fill(user)
        page.locator('input[aria-label="Key passphrase"]').fill(PASSES[user])
        page.get_by_role("button", name="Open for work").click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(800)
        assert page.get_by_role("button", name="Close", exact=True).is_visible()
        assert not page.locator('input[aria-label="Key passphrase"]').count()      # the form, and its passphrase, are gone

    def close():
        page.get_by_role("button", name="Close", exact=True).click()
        page.wait_for_timeout(500)

    open_as("u_lead")
    page.locator('textarea[aria-label="Statement"]').fill("The sound source lay within the stated 95 per cent region.")
    runs = page.locator('select[aria-label="Model runs it rests on"]')
    page.wait_for_function("s => s.options.length > 0", arg=runs.element_handle())
    runs.select_option(index=0)
    page.get_by_role("button", name="Draft the claim").click()
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Submit for review").click()
    page.wait_for_timeout(1000)
    assert not page.get_by_role("button", name="Make final").count()      # no approval yet, so not offered
    close()

    open_as("u_rev")
    assert not page.get_by_role("button", name="Draft the claim").count()   # a reviewer may not write claims
    page.get_by_role("button", name="Record the review").click()
    page.wait_for_timeout(1000)
    assert not page.get_by_role("button", name="Make final").count()      # nor finalise
    close()

    open_as("u_lead")
    page.get_by_role("button", name="Make final").click()
    page.wait_for_timeout(1000)
    page.locator('input[aria-label="New folder for the bundle"]').fill(str(root / "bundle"))
    page.get_by_role("button", name="Export", exact=True).click()
    page.wait_for_timeout(3000)
    close()

    assert errors == []
    assert verify_case(root / "case").outcome == PASS
    assert verify_bundle(root / "bundle").outcome == PASS
    from importlib import import_module
    claims = import_module("geoworkosint.reason.claims").claims(root / "case")
    assert [c["status"] for c in claims] == ["final"]
