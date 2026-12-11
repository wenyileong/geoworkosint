"""Printable case reports and print styles (UI-18, 0.14 programme).

Covers: T-UI-018
"""

from __future__ import annotations

import io
import threading
import urllib.error
import urllib.request

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.case import Case
from geoworkosint.keys import Signer
from geoworkosint.report.case_report import _html
from geoworkosint.ui import server

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
TITLE = 'Harbour "west" </style><script>alert(1)</script> (invented data)'


def test_report_html_prints_as_a_document():
    """Covers: T-UI-018"""
    page = _html([("h1", "Report"), ("table", ["a", "b"], [[1, 2]]), ("p", "text")], TITLE)
    style = page.split("<style>", 1)[1].split("</style>", 1)[0]
    assert "@page{size:A4" in style and 'counter(page) " of " counter(pages)' in style
    assert "break-inside:avoid" in style and "thead{display:table-header-group}" in style
    assert "</style" not in style.lower() and "<script" not in style.lower()  # the title cannot end the style element
    assert "\\3c /style\\3e " in style
    assert page.count("<script") == 0


def test_printables_expire_and_are_served_with_their_own_policy(monkeypatch):
    """Covers: T-UI-018"""
    pr = server.Printables(ttl_s=0.2, limit=2)
    a, b, c = (pr.put(f"<title>{i}</title>") for i in "abc")
    assert pr.get(a.rsplit("/", 1)[1]) is None and pr.get(c.rsplit("/", 1)[1]) == b"<title>c</title>"   # the oldest went
    import time
    time.sleep(0.3)
    assert pr.get(c.rsplit("/", 1)[1]) is None                              # and they expire
    srv = server.AppServer(server.find_port(19231))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        url = srv.printables.put(_html([("h1", "R")], "Printable"))
        with OPENER.open(base + url, timeout=10) as r:
            csp = r.headers["Content-Security-Policy"]
            assert r.status == 200 and b"<title>Printable</title>" in r.read()
        assert "script-src" not in csp and "default-src 'none'" in csp and "frame-ancestors 'self'" in csp
        with OPENER.open(base, timeout=10) as r:                            # the interface keeps its strict policy
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        with pytest.raises(urllib.error.HTTPError) as e:
            OPENER.open(base + "api/print/not-a-key", timeout=10)
        assert e.value.code == 404
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
def test_printing_from_the_interface_and_the_printed_pages(tmp_path):
    """Covers: T-UI-018"""
    playwright = pytest.importorskip("playwright.sync_api")
    pypdf = pytest.importorskip("pypdf")
    k = Signer.generate("u_lead")
    k.save(tmp_path / "k.pem", "lead pass phrase")
    Case.create(tmp_path / "case", TITLE, k, "Lead").close()
    srv = server.AppServer(server.find_port(19251))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors: list[str] = []
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            page.add_init_script("window.print = () => { window.top.__printed = (window.top.__printed || 0) + 1; };")
            page.goto(url + "#/cases")
            page.wait_for_load_state("networkidle")
            page.get_by_label("Case folder").fill(str(tmp_path / "case"))
            page.locator('[data-i18n="cases.inspect"]').click()
            page.get_by_role("tab", name="Export and backup").click()
            page.get_by_role("button", name="Write the report").click()
            page.get_by_role("button", name="Print or save as PDF").click()
            page.wait_for_function("() => window.__printed === 1")
            frame_src = page.locator("#print-frame").get_attribute("src")
            assert frame_src.startswith("api/print/")

            # the printed report: A4 pages, the title at the top and the page numbers at the bottom
            pdf_page = browser.new_page()
            pdf_page.goto(url + frame_src)
            pdf = pypdf.PdfReader(io.BytesIO(pdf_page.pdf(prefer_css_page_size=True)))
            first = pdf.pages[0]
            assert abs(float(first.mediabox.width) - 595.3) < 2 and abs(float(first.mediabox.height) - 841.9) < 2
            text = "\n".join(p.extract_text() for p in pdf.pages)
            assert f"Page 1 of {len(pdf.pages)}" in text and "GeoWork OSINT case report" in text and "Harbour" in text
            pdf_page.close()

            # the interface's own pages print without menus, buttons or the status bar
            page.emulate_media(media="print")
            for sel in (".topbar", ".sidenav", "#statusbar", '[data-i18n="cases.inspect"]'):
                assert page.locator(sel).first.evaluate("n => getComputedStyle(n).display") == "none", sel
            assert page.locator("main").evaluate("n => getComputedStyle(n).display") != "none"
            page.emulate_media(media="screen")
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
