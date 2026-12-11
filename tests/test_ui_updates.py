"""The opt-in update check (UI-20, 0.14 programme). Never the real network: a local stand-in answers.

Covers: T-UI-020
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request

import pytest

from conftest import installed_browser, launch_chromium
from geoworkosint.ui import server, updates

NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _GitHub:
    """A stand-in for the releases API: answers with whatever the test sets, and counts requests."""

    def __init__(self):
        self.status, self.body, self.requests = 200, {}, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):                                   # noqa: N802
                outer.requests.append({"path": self.path, "ua": self.headers.get("User-Agent")})
                raw = outer.body if isinstance(outer.body, bytes) else json.dumps(outer.body).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/repos/x/releases/latest"


@pytest.fixture()
def gh():
    g = _GitHub()
    yield g
    g.httpd.shutdown()


def test_versions_are_compared_and_links_kept_to_release_pages(gh):
    """Covers: T-UI-020"""
    assert updates.parse_version("v0.14.0") == (0, 14, 0) and updates.parse_version("1.2") is None
    page = updates.RELEASE_PAGES + "tag/v0.15.0"
    gh.body = {"tag_name": "v0.15.0", "html_url": page, "published_at": "2027-01-05T10:00:00Z"}
    r = updates.check("0.14.0", url=gh.url, opener=NO_PROXY)
    assert r == {"state": "newer", "current": "0.14.0", "latest": "0.15.0", "url": page, "published": "2027-01-05"}
    assert gh.requests[0]["ua"].startswith("GeoWork-OSINT/")
    assert updates.check("0.15.0", url=gh.url, opener=NO_PROXY)["state"] == "current"
    assert updates.check("0.16.1", url=gh.url, opener=NO_PROXY)["state"] == "current"          # a local build ahead
    gh.body = {"tag_name": "v9.0.0", "html_url": "https://evil.example/download.exe"}
    r = updates.check("0.14.0", url=gh.url, opener=NO_PROXY)
    assert r["state"] == "newer" and r["url"] == ""                       # a link elsewhere is never offered
    gh.body = {"tag_name": "nightly"}
    assert updates.check("0.14.0", url=gh.url, opener=NO_PROXY)["state"] == "failed"
    gh.body = b"not json"
    assert updates.check("0.14.0", url=gh.url, opener=NO_PROXY)["state"] == "failed"
    gh.status, gh.body = 404, {"message": "Not Found"}
    assert updates.check("0.14.0", url=gh.url, opener=NO_PROXY)["state"] == "none"           # nothing published yet
    assert updates.check("0.14.0", url="http://127.0.0.1:9/", opener=NO_PROXY)["state"] == "failed"   # unreachable
    assert updates.RELEASES_API == "https://api.github.com/repos/wenyileong/geoworkosint/releases/latest"


@pytest.mark.skipif(installed_browser() is None, reason="no installed Chrome or Edge to drive")
def test_off_by_default_on_when_switched_on(gh, tmp_path, monkeypatch):
    """Covers: T-UI-020"""
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path / "s"))
    real = updates.check
    monkeypatch.setattr(updates, "check", lambda current, **kw: real(current, url=gh.url, opener=NO_PROXY))
    opened: list[str] = []
    monkeypatch.setattr(server.webbrowser, "open", lambda u: opened.append(u))
    page_url = updates.RELEASE_PAGES + "tag/v99.0.0"
    gh.body = {"tag_name": "v99.0.0", "html_url": page_url}
    srv = server.AppServer(server.find_port(19331))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors: list[str] = []
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            page.goto(url + "#/overview")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(500)
            assert gh.requests == []                                          # off by default: nothing is sent
            page.goto(url + "#/settings")
            box = page.get_by_label("Check for a newer version when the program starts")
            assert not box.is_checked()
            page.get_by_role("button", name="Check now").click()             # asked for: one request
            page.get_by_text("Version 99.0.0 is available").first.wait_for()
            assert len(gh.requests) == 1
            page.locator("main").get_by_role("button", name="Show the release").click()
            page.wait_for_timeout(300)
            assert opened == [page_url]                                       # in the system browser
            box.check()
            page.wait_for_function("() => /Saved/.test(document.getElementById('toast').textContent)")
            page.reload()                                                     # the next start checks by itself
            page.wait_for_function("() => /99.0.0 is available/.test(document.getElementById('toast').textContent)")
            assert len(gh.requests) == 2
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
