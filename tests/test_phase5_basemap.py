"""Phase 5: offline basemaps (MBTiles and PMTiles) and the map view.

Covers: T-GEODATA-005, T-UI-005
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from geoworkosint.geodata.layers import LayerError
from geoworkosint.geodata.tiles import TileArchive, open_archive, style, style_urls
from geoworkosint.sim.basemap import synthetic_mbtiles
from geoworkosint.ui import server

WEB = Path(server.__file__).parent / "web"


@pytest.fixture(scope="module")
def archives(tmp_path_factory):
    d = tmp_path_factory.mktemp("bm")
    mb = synthetic_mbtiles(d / "relief.mbtiles", seed=1, zooms=range(11, 14))
    from pmtiles.convert import mbtiles_to_pmtiles
    mbtiles_to_pmtiles(str(mb), str(d / "relief.pmtiles"), 13)
    return mb, d / "relief.pmtiles"


@pytest.fixture()
def srv():
    s = server.serve(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def _req(s, method, path, body=None, headers=None):
    port = s.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.update({"Content-Type": "application/json", server.TOKEN_HEADER: s.token})
    conn.request(method, path, body=data, headers=h)
    r = conn.getresponse()
    out = (r.status, dict(r.getheaders()), r.read())
    conn.close()
    return out


# --------------------------------------------------------------------------- T-GEODATA-005: archives
def test_synthetic_basemaps_are_reproducible_and_described(archives, tmp_path):
    """Covers: T-GEODATA-005"""
    mb, pm = archives
    again = synthetic_mbtiles(tmp_path / "again.mbtiles", seed=1, zooms=range(11, 14))
    assert hashlib.sha256(mb.read_bytes()).hexdigest() == hashlib.sha256(again.read_bytes()).hexdigest()
    a, b = open_archive(mb), open_archive(pm)
    for x in (a, b):
        d = x.describe()
        assert d["format"] == "png" and (d["minzoom"], d["maxzoom"]) == (11, 13)
        assert d["bounds"][0] < 101.6869 < d["bounds"][2] and d["bounds"][1] < 3.139 < d["bounds"][3]
        assert d["sha256"] == hashlib.sha256(x.path.read_bytes()).hexdigest()
    assert a.kind == "mbtiles" and b.kind == "pmtiles"


def test_mbtiles_rows_are_flipped_and_gzip_is_declared(archives, tmp_path):
    """Covers: T-GEODATA-005"""
    mb, _ = archives
    a = open_archive(mb)
    row = sqlite3.connect(mb).execute("SELECT tile_column, tile_row, tile_data FROM tiles WHERE zoom_level=12 LIMIT 1").fetchone()
    data, headers = a.tile(12, row[0], (1 << 12) - 1 - row[1])
    assert data == row[2] and headers["Content-Type"] == "image/png" and "Content-Encoding" not in headers
    assert a.tile(12, 0, 0) is None and a.tile(40, 0, 0) is None and a.tile(3, 9, 0) is None
    # a vector archive whose tiles are gzipped says so
    v = tmp_path / "v.mbtiles"
    db = sqlite3.connect(v)
    db.executescript("CREATE TABLE metadata (name, value); CREATE TABLE tiles (zoom_level, tile_column, tile_row, tile_data);")
    db.executemany("INSERT INTO metadata VALUES (?, ?)", [("format", "pbf"), ("json", json.dumps({"vector_layers": [{"id": "roads"}, {"id": "water"}]}))])
    db.execute("INSERT INTO tiles VALUES (0, 0, 0, ?)", (gzip.compress(b"\x1a\x00"),))
    db.commit(); db.close()
    va = open_archive(v)
    assert va.is_vector and va.tile(0, 0, 0)[1] == {"Content-Type": "application/x-protobuf", "Content-Encoding": "gzip"}
    st = style(va, "http://127.0.0.1:8767", "abc")
    kinds = {(l.get("source-layer"), l["type"]) for l in st["layers"] if "source-layer" in l}
    assert kinds == {(n, k) for n in ("roads", "water") for k in ("fill", "line", "circle")}


def test_styles_point_only_at_this_computer(archives):
    """Covers: T-GEODATA-005"""
    for path in archives:
        arch = open_archive(path)
        st = style(arch, "http://127.0.0.1:9999", "xyz")
        urls = style_urls(st)
        assert urls and all(u.split("://", 1)[-1].startswith("127.0.0.1:9999/") or u.startswith("pmtiles://http://127.0.0.1:9999/") for u in urls)
        assert "glyphs" not in st and "sprite" not in st
        assert st["metadata"]["geoworkosint:sha256"] == arch.sha256
        with pytest.raises(LayerError):
            style(arch, "http://example.org", "xyz")


def test_bad_files_are_refused(tmp_path):
    """Covers: T-GEODATA-005"""
    (tmp_path / "x.mbtiles").write_bytes(b"not a database")
    sqlite3.connect(tmp_path / "empty.mbtiles").execute("CREATE TABLE other (a)").connection.commit()
    (tmp_path / "old.pmtiles").write_bytes(b"PMTiles\x02" + b"\x00" * 200)
    for name, code in (("x.mbtiles", "tiles_format"), ("empty.mbtiles", "tiles_format"), ("old.pmtiles", "tiles_format"),
                       ("missing.pmtiles", "tiles_missing")):
        with pytest.raises(LayerError) as exc:
            open_archive(tmp_path / name)
        assert exc.value.code == code, name


def test_vendored_map_code_matches_its_manifest():
    """Covers: T-GEODATA-005"""
    man = json.loads((WEB / "vendor" / "MANIFEST.json").read_text(encoding="utf-8"))
    on_disk = {p.name for p in (WEB / "vendor").iterdir()} - {"MANIFEST.json"}
    assert on_disk == set(man["files"])
    for name, rec in man["files"].items():
        assert hashlib.sha256((WEB / "vendor" / name).read_bytes()).hexdigest() == rec["sha256"], name
    assert {p["licence"] for p in man["packages"].values()} == {"BSD-3-Clause"}
    # the browser bundles make no requests of their own to fixed internet addresses
    for name in ("maplibre-gl-csp.js", "pmtiles.js"):
        text = (WEB / "vendor" / name).read_text(encoding="utf-8")
        assert "api.mapbox.com" not in text or "mapbox:" in text   # only the mapbox:// URL scheme handler, never used


# --------------------------------------------------------------------------- the server
def test_server_serves_tiles_and_ranges(srv, archives):
    """Covers: T-GEODATA-005"""
    mb, pm = archives
    st, _, body = _req(srv, "POST", "/api/basemaps/open", {"path": str(mb)})
    mid = json.loads(body)["id"]
    st, _, body = _req(srv, "POST", "/api/basemaps/open", {"path": str(pm)})
    pid = json.loads(body)["id"]
    assert _req(srv, "POST", "/api/basemaps/open", {"path": str(mb)})[2] and json.loads(_req(srv, "POST", "/api/basemaps/open", {"path": str(mb)})[2])["id"] == mid
    assert {b["id"] for b in json.loads(_req(srv, "GET", "/api/basemaps")[2])} == {mid, pid}
    st, h, body = _req(srv, "GET", f"/api/basemaps/{mid}/style.json")
    assert st == 200 and all("127.0.0.1" in u for u in style_urls(json.loads(body)))
    assert "connect-src 'self'" in h["Content-Security-Policy"] and "worker-src 'self'" in h["Content-Security-Policy"]
    st, h, png = _req(srv, "GET", f"/api/basemaps/{mid}/tiles/12/3204/2012")
    assert st == 200 and h["Content-Type"] == "image/png" and png.startswith(b"\x89PNG")
    assert _req(srv, "GET", f"/api/basemaps/{mid}/tiles/12/0/0")[0] == 204
    assert _req(srv, "GET", f"/api/basemaps/{mid}/archive")[0] == 404
    assert _req(srv, "GET", "/api/basemaps/nope/style.json")[0] == 404
    # range requests, read with the reference PMTiles reader
    size = pm.stat().st_size
    st, h, part = _req(srv, "GET", f"/api/basemaps/{pid}/archive", headers={"Range": "bytes=0-126"})
    assert st == 206 and h["Content-Range"] == f"bytes 0-126/{size}" and part == pm.read_bytes()[:127]
    assert _req(srv, "GET", f"/api/basemaps/{pid}/archive", headers={"Range": f"bytes={size + 5}-{size + 9}"})[0] == 416
    assert _req(srv, "GET", f"/api/basemaps/{pid}/archive", headers={"Range": "bytes=-10"})[2] == pm.read_bytes()[-10:]
    from pmtiles.reader import Reader

    def get_bytes(offset, length):
        return _req(srv, "GET", f"/api/basemaps/{pid}/archive", headers={"Range": f"bytes={offset}-{offset + length - 1}"})[2]
    assert Reader(get_bytes).get(12, 3204, 2012) == png
    # the wrong Host is refused for basemap routes too
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", f"/api/basemaps/{mid}/tiles/12/3204/2012", headers={"Host": "evil.example:80"})
    assert conn.getresponse().status == 421


# --------------------------------------------------------------------------- T-UI-005: the map in a browser
def _browser():
    try:
        from playwright.sync_api import sync_playwright
        from conftest import launch_chromium
        p = sync_playwright().start()
        b = launch_chromium(p, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        return p, b
    except Exception as exc:                        # noqa: BLE001 - no browser on this machine
        pytest.skip(f"no browser available: {exc}")


def test_map_view_draws_offline_with_overlays(srv, archives, tmp_path):
    """Covers: T-UI-005"""
    import geodata_fixtures as F
    mb, pm = archives
    p, browser = _browser()
    try:
        page = browser.new_page()
        requests, problems = [], []
        page.on("request", lambda r: requests.append(r.url))
        page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: problems.append(str(e)))
        base = srv.url
        layer = F.write_geojson(tmp_path / "land.geojson")
        for archive in (mb, pm):
            page.goto(base + "#/reference")
            page.wait_for_selector("text=Offline basemap")
            page.get_by_label("Basemap file").fill(str(archive))
            page.get_by_role("button", name="Open basemap").click()
            page.wait_for_selector("canvas.maplibregl-canvas", timeout=30_000)
            page.wait_for_function("document.querySelector('.geomap') !== null", timeout=10_000)
            page.wait_for_timeout(2500)
            tiles = [u for u in requests if "/tiles/" in u or u.endswith("/archive")]
            assert tiles, requests[-10:]
        # a reference layer drawn over the basemap
        for label, value in (("Map file", str(layer)), ("Title", "Synthetic land"), ("Source", "synthetic"),
                             ("Licence", "CC0-1.0"), ("Retrieved on (YYYY-MM-DD)", "2026-12-01"), ("Positional accuracy (m)", "5")):
            page.get_by_label(label, exact=True).fill(value)
        page.get_by_role("button", name="Read the file").click()
        page.wait_for_selector("text=Map over the basemap", timeout=30_000)
        page.wait_for_timeout(1500)
        assert page.evaluate("document.querySelectorAll('.geomap canvas').length") >= 1
        # the workbench result over a basemap of the scenario's own (invented) landscape
        from geoworkosint.geo import GeoPoint
        from geoworkosint.ui.api import scenario_generate
        o = scenario_generate({"seed": 1})["origin"]
        local = synthetic_mbtiles(tmp_path / "scenario.mbtiles", seed=2, centre=GeoPoint(float(o["lat_deg"]), float(o["lon_deg"])),
                                  half_width_m=9000, zooms=range(12, 15))
        page.goto(base + "#/reference")
        page.get_by_label("Basemap file").fill(str(local))
        page.get_by_role("button", name="Open basemap").click()
        page.wait_for_selector("canvas.maplibregl-canvas", timeout=30_000)
        page.goto(base + "#/simulator")
        page.get_by_role("button", name="Generate").first.click()
        page.wait_for_selector("text=Result over the basemap", timeout=60_000)
        page.wait_for_timeout(2500)
        n = page.evaluate("window.GeoMap && document.querySelectorAll('.geomap canvas').length")
        assert n >= 1
        png = page.locator(".geomap").last.screenshot()
        assert len(png) > 5000
        (tmp_path / "map.png").write_bytes(png)
        import os
        if os.environ.get("GWO_KEEP_SHOTS"):
            Path(os.environ["GWO_KEEP_SHOTS"]).write_bytes(png)
        foreign = [u for u in requests if not u.startswith(base[:-1]) and not u.startswith(("data:", "blob:"))]
        assert not foreign, foreign
        assert not [m for m in problems if "Content Security Policy" in m or "Refused" in m], problems
    finally:
        browser.close()
        p.stop()
