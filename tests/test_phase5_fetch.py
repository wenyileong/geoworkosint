"""Phase 5: online acquisition of reference geodata (through a local server; nothing leaves the computer).

Covers: T-GEODATA-004
"""

from __future__ import annotations

import http.server
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

import geodata_fixtures as F
from geoworkosint.geodata.fetch import FetchPolicy, fetch_layer, overpass_to_geojson, overpass_url
from geoworkosint.geodata.layers import LayerError
from geoworkosint_verifier.verify import verify_case

LOCAL_ENV = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
META = {"title": "Fetched test layer", "licence": "CC0-1.0", "positional_accuracy_m": "5"}


def _overpass_doc():
    pts = [F._ll(e, n) for e, n in ((-500, -500), (500, -500), (500, 500), (-500, 500), (-500, -500))]
    road = [F._ll(e, 2000) for e in (-3000, 0, 3000)]
    return {"version": 0.6, "generator": "synthetic", "elements": [
        {"type": "node", "id": 1, "lat": F.CENTRE.lat_deg, "lon": F.CENTRE.lon_deg, "tags": {"man_made": "tower", "name": "tower"}},
        {"type": "way", "id": 2, "tags": {"natural": "water"}, "geometry": [{"lon": x, "lat": y} for x, y in pts]},
        {"type": "way", "id": 3, "tags": {"highway": "primary"}, "geometry": [{"lon": x, "lat": y} for x, y in road]},
        {"type": "relation", "id": 4, "tags": {"type": "multipolygon"}, "members": []}]}


@pytest.fixture()
def server(tmp_path, monkeypatch):
    for k, v in LOCAL_ENV.items():
        monkeypatch.setenv(k, v)
    F.write_geojson(tmp_path / "land.geojson")
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            if self.path.startswith("/land.geojson"):
                body, ctype = (tmp_path / "land.geojson").read_bytes(), "application/geo+json"
            elif self.path.startswith("/api/interpreter"):
                q = parse_qs(urlsplit(self.path).query).get("data", [""])[0]
                body, ctype = json.dumps(_overpass_doc() if "out geom" in q else {"remark": "bad"}).encode(), "application/json"
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    httpd.shutdown()


POLICY = FetchPolicy({"127.0.0.1": "local test server"})


def test_nothing_is_fetched_without_a_policy_naming_the_host(case, server):
    """Covers: T-GEODATA-004"""
    base, seen = server
    with pytest.raises(LayerError) as exc:
        fetch_layer(case, base + "/land.geojson", META, policy=FetchPolicy())
    assert exc.value.code == "fetch_host" and seen == []
    for url in ("http://example.org/x.geojson", "ftp://127.0.0.1/x", "https://user:pw@127.0.0.1/x"):
        with pytest.raises(LayerError):
            FetchPolicy({"example.org": "x", "127.0.0.1": "y"}).check(url)
    assert FetchPolicy({"tiles.example.org": "CC BY"}).check("https://tiles.example.org/a.geojson") == "tiles.example.org"


def test_a_fetched_geojson_layer_is_captured_and_traceable(case, server):
    """Covers: T-GEODATA-004"""
    base, seen = server
    out = fetch_layer(case, base + "/land.geojson", META, policy=POLICY)
    assert out["layer"]["feature_count"] == 1 and out["layer"]["source"] == base + "/land.geojson"
    from geoworkosint.inventory import load_events
    case.close()
    evs = load_events(case.case_dir)
    ingest = [e for e in evs if e["type"] == "ingest"][0]
    assert ingest["params"]["method"] == "web_capture" and ingest["params"]["source_url"] == base + "/land.geojson"
    layer_ev = [e for e in evs if any(o["role"] == "reference_layer" for o in e.get("outputs") or [])][0]
    assert layer_ev["params"]["request_url"] == base + "/land.geojson" and layer_ev["params"]["warc_sha256"] == out["warc_sha256"]
    assert verify_case(case.case_dir).outcome == "PASS"


def test_overpass_responses_are_converted_and_recorded(case, server):
    """Covers: T-GEODATA-004"""
    base, seen = server
    url = overpass_url(base + "/api/interpreter", '[out:json];way(around:3000,3.139,101.6869);out geom;')
    out = fetch_layer(case, url, META, policy=POLICY, kind="overpass")
    kinds = sorted(f["geometry"]["type"] for f in out["layer"]["features"])
    assert kinds == ["LineString", "Point", "Polygon"] and out["conversion"]["relations"] == 1
    assert "out+geom" in seen[-1] or "out%20geom" in seen[-1]
    with pytest.raises(LayerError):
        overpass_url(base + "/api/interpreter", "[out:json];way(1);out;")


def test_overpass_conversion_rules():
    """Covers: T-GEODATA-004"""
    gj, rep = overpass_to_geojson(_overpass_doc())
    by_id = {f["properties"]["osm_id"]: f["geometry"]["type"] for f in gj["features"]}
    assert by_id == {1: "Point", 2: "Polygon", 3: "LineString"} and rep["relations"] == 1
    for bad in ({}, {"elements": "x"}, {"elements": [{"type": "relation", "id": 1}]}):
        with pytest.raises(LayerError):
            overpass_to_geojson(bad)
