"""Phase 3: the local interface (server protections, languages, charts, read-only case check).

Covers: T-UI-001, T-UI-002, T-UI-003, T-UI-004
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from geoworkosint.modules import m1_geometry
from geoworkosint.ui import api, i18n, server

WEB = i18n.web_dir()
NAMESPACES = ("app|top|mode|theme|a11y|nav|title|intro|guide|common|overview|col|launcher|sim|unit|map|axis|chart|cal|geo|"
              "cases|outcome|methods|level|issue|error|frame|issues|diag|flag|ref|bm|media|sound")
PAGES = ("overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods", "settings")


@pytest.fixture(scope="module")
def srv():
    s = server.AppServer(server.find_port(18767))
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def _req(s, method, path, body=None, *, token=True, host=None):
    port = s.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    data = None
    if method == "POST":
        data = json.dumps(body or {}).encode()
        headers["Content-Type"] = "application/json"
    if token:                              # the page sends it on every request (0.14); POSTs and settings need it
        headers[server.TOKEN_HEADER] = s.token
    conn.request(method, path, body=data, headers=headers)
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    return r.status, dict(r.getheaders()), raw


def _json(s, method, path, body=None, **kw):
    status, _, raw = _req(s, method, path, body, **kw)
    return status, json.loads(raw)


# --------------------------------------------------------------------------- T-UI-001: server protections
def test_server_listens_on_loopback_only(srv):
    """Covers: T-UI-001"""
    assert srv.server_address[0] == "127.0.0.1"


def test_wrong_host_is_refused(srv):
    """A DNS-rebinding page arrives with another Host header."""
    assert _req(srv, "GET", "/api/about", host="evil.example:80")[0] == 421
    assert _req(srv, "POST", "/api/quit", host="evil.example")[0] == 421


def test_posts_need_the_session_token(srv):
    """Covers: T-UI-001"""
    status, body = _json(srv, "POST", "/api/geodesic/inverse", {"lat1": 0, "lon1": 0, "lat2": 1, "lon2": 0}, token=False)
    assert status == 403 and body["error"] == "token"
    status, body = _json(srv, "POST", "/api/geodesic/inverse", {"lat1": 0, "lon1": 0, "lat2": 1, "lon2": 0})
    assert status == 200 and body["distance_m"] == "110574.389"


def test_settings_are_read_only_with_the_token(srv):
    """Covers: T-UI-001"""
    assert _json(srv, "GET", "/api/settings", token=False)[0] == 403
    status, body = _json(srv, "GET", "/api/settings")
    assert status == 200 and body["theme"] in ("system", "light", "dark")


def test_responses_carry_a_strict_content_security_policy(srv):
    """Covers: T-UI-001"""
    status, headers, page = _req(srv, "GET", "/")
    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "unsafe" not in csp
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert srv.token.encode() in page and b"__SESSION_TOKEN__" not in page
    assert b"style=" not in page   # the policy forbids inline styles


def test_static_files_cannot_leave_the_web_folder(srv):
    """Covers: T-UI-001"""
    for path in ("/../server.py", "/%2e%2e/server.py", "/locales/../../api.py", "/.hidden"):
        assert _req(srv, "GET", path)[0] == 404
    assert _req(srv, "GET", "/plot.js")[0] == 200


def test_body_size_and_json_are_checked(srv):
    """Covers: T-UI-001"""
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/api/geodesic/inverse", body=b"[1,2]",
                 headers={"Host": f"127.0.0.1:{port}", server.TOKEN_HEADER: srv.token, "Content-Type": "application/json"})
    r = conn.getresponse()
    assert r.status == 400 and json.loads(r.read())["error"] == "json"
    conn.close()


def test_every_documented_route_answers(srv, tmp_path):
    """Covers: T-UI-001"""
    bodies = {
        "/api/geodesic/inverse": {"lat1": 1, "lon1": 2, "lat2": 3, "lon2": 4},
        "/api/geodesic/direct": {"lat": 1, "lon": 2, "azimuth": 45, "distance": 1000},
        "/api/scenarios/generate": {"seed": 3, "params": {"points": 4}},
        "/api/calibration": {"params": {}, "runs": 10},
        "/api/cases/inspect": {"path": str(tmp_path)},
        "/api/cases/report": {"path": str(tmp_path)},
        "/api/geodata/preview": {"path": str(tmp_path / "missing.geojson"), "meta": {}},
        "/api/media/open": {"path": str(tmp_path / "missing.png")},
        "/api/media/measure": {"lens": None, "item": {"tool": "stated_time", "unix_s": "1780000000", "sigma_s": "60"}},
        "/api/media/file": {"id": "nope", "frame": 0, "items": []},
        "/api/audio/view": {"id": "nope"}, "/api/audio/file": {"id": "nope", "items": []},
        "/api/audio/sync": {"id_a": "nope", "id_b": "nope"},
        "/api/audio/event": {"item": {"tool": "onset", "event_id": "E1", "sensor_id": "V1", "time_s": "1", "sigma_s": "0.002"}},
    }
    job = _json(srv, "POST", "/api/calibration", bodies["/api/calibration"])[1]["job_id"]
    from geoworkosint.sim.basemap import synthetic_mbtiles
    bodies["/api/basemaps/open"] = {"path": str(synthetic_mbtiles(tmp_path / "relief.mbtiles", zooms=range(11, 12)))}
    for method, route, _ in server.ROUTES:
        if route == "/api/quit":
            continue
        if route == "/api/media/{id}/frames/{n}":           # checked with a real image in test_phase5_media_ui
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            conn.request("GET", "/api/media/nope/frames/0", headers={"Host": f"127.0.0.1:{srv.server_address[1]}"})
            r = conn.getresponse(); r.read(); conn.close()
            assert r.status == 404
            continue
        if route == "/api/print/{key}":           # HTML with its own policy: checked in full in test_ui_print
            key = srv.printables.put("<title>t</title>").rsplit("/", 1)[1]
            assert _req(srv, "GET", "/api/print/" + key)[0] == 200 and _req(srv, "GET", "/api/print/nope")[0] == 404
            continue
        if "/api/basemaps/{id}" in route:          # binary routes: checked in full in test_phase5_basemap
            bid = _json(srv, "POST", "/api/basemaps/open", bodies["/api/basemaps/open"])[1]["id"]
            path = route.replace("{id}", bid).replace("{z}/{x}/{y}", "11/1602/1006")
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            conn.request("GET", path, headers={"Host": f"127.0.0.1:{srv.server_address[1]}"})
            r = conn.getresponse(); r.read(); conn.close()
            assert r.status == (404 if route.endswith("/archive") else 200), (route, r.status)
            continue
        path = (route.replace("{tag}", "zh-Hans").replace("{name}", "m1-geometry"))
        if "{job_id}" in path:
            path = path.replace("{job_id}", job)
        if route == "/api/scenarios/open":
            gen = _json(srv, "POST", "/api/scenarios/generate", {"seed": 5})[1]
            status, body = _json(srv, "POST", path, {"file": gen["file"]})
            assert status == 200 and body["scenario_id"] == gen["scenario_id"]
            continue
        if route == "/api/updates/check":                   # never the network in tests: test_ui_updates
            from geoworkosint.ui import updates
            orig = updates.check
            updates.check = lambda current, **kw: {"state": "current", "current": current}
            try:
                assert _json(srv, "POST", path, {}) == (200, {"state": "current", "current": __import__("geoworkosint").__version__})
            finally:
                updates.check = orig
            continue
        if route == "/api/open_link":                       # only release pages, so nothing opens here
            assert _json(srv, "POST", path, {"url": "https://example.com/"})[1]["error"] == "link_refused"
            continue
        if route.startswith("/api/session/"):               # opening a case for work: test_phase9_ui_write
            path = path.replace("{action}", "note")
            status, body = _json(srv, method, path, {"path": str(tmp_path), "session": "none"})
            assert (status, body["error"]) in ((400, "key_missing"), (404, "session_unknown")), (route, status, body)
            continue
        status, body = _json(srv, method, path, bodies.get(route))
        if route in ("/api/cases/inspect", "/api/cases/report"):
            assert status == 400 and body["error"] == "not_a_case"
            continue
        if route == "/api/cases/restore":                    # restoring: test_phase12_workspace
            assert status == 400 and body["error"] == "field_missing"
            continue
        if route == "/api/native/pick":                      # no native window in a browser test
            assert status == 409 and body["error"] == "not_native"
            continue
        if route in ("/api/geodata/preview", "/api/media/open"):
            assert status == 400 and body["error"] == "path_not_file"
            continue
        if route in ("/api/media/file", "/api/audio/view", "/api/audio/file", "/api/audio/sync"):
            assert status == 404 and body["error"] == "media_unknown"
            continue
        if route == "/api/method_cards/{name}" and not api.method_cards():
            assert status == 404
            continue
        assert status in (200, 202), (route, body)
    for _ in range(600):
        st, j = _json(srv, "GET", f"/api/jobs/{job}")
        if j["state"] != "running":
            break
        time.sleep(0.1)
    assert j["state"] in ("finished", "cancelled") and (j["state"] == "cancelled" or j["result"]["runs"] == 10)


# --------------------------------------------------------------------------- the API
def test_scenario_view_has_cells_regions_diagnostics_and_a_record():
    view = api.scenario_generate({"seed": 7, "params": {"points": 5, "sigma_deg": "1", "force_tamper": "tampered"}, "prior": "demo_land"})
    f = view["fit"]
    c = f["cells"]
    assert len(c["x"]) == len(c["y"]) == len(c["size"]) == len(c["value"]) and max(c["value"]) == 1.0
    assert f["outline50"] and f["outline95"] and all(len(s) == 4 for s in f["outline95"])
    assert int(f["area_m2"]["0.5"]) < int(f["area_m2"]["0.95"])
    assert len(f["digest"]) == 64 and [x["module"] for x in f["constraints"]] == ["M1_geometry", "M0_metadata"]
    assert "suspected_forgery" in f["diagnostics"]["flags"] and view["truth"]["forged"] is True
    assert f["prior"]["name"] == "product" and f["layer"]["segments"]
    assert view["file"].startswith("{") and json.loads(view["file"])["scenario_id"] == view["scenario_id"]
    plain = api.scenario_generate({"seed": 7, "params": {"metadata": "no"}})
    assert plain["metadata"] == [] and plain["fit"]["prior"] == {"name": "uniform_region", "params": {}}


def test_geodata_preview_reads_and_refuses(tmp_path):
    import geodata_fixtures as F
    out = api.geodata_preview({"path": str(F.write_geojson(tmp_path / "lm.geojson", "landmarks")), "meta": F.META})
    assert out["layer"]["feature_count"] == 3 and len(out["points"]) == 3 and "features" not in out["layer"]
    ras = api.geodata_preview({"path": str(F.write_geotiff(tmp_path / "d.tif")), "meta": F.META})
    assert ras["layer"]["kind"] == "raster" and len(ras["segments"]) == 4
    with pytest.raises(api.ApiError) as exc:
        api.geodata_preview({"path": str(tmp_path / "lm.geojson"), "meta": {}})
    assert exc.value.code == "metadata_missing"


def test_api_refuses_bad_values_with_codes():
    for body, code in (({"seed": -1}, "seed_invalid"), ({"seed": 1, "params": {"sigma_deg": "45"}}, "out_of_range"),
                       ({"seed": 1, "params": {"points": "x"}}, "not_a_number"),
                       ({"seed": 1, "params": {"mode": "intersection", "frame": "image_axes"}}, "relative_needs_resection"),
                       ({"seed": 1, "params": {"min_distance_m": 900, "max_distance_m": 800}}, "distance_order")):
        with pytest.raises(api.ApiError) as exc:
            api.scenario_generate(body)
        assert exc.value.code == code
    with pytest.raises(api.ApiError) as exc:
        api.scenario_open({"file": '{"format": "geoworkosint/scenario/v1"}'})
    assert exc.value.code == "file_invalid"
    with pytest.raises(api.ApiError):
        api.calibration_job({"runs": 5}, api.Jobs())


def test_calibration_job_can_be_cancelled():
    jobs = api.Jobs()
    job = api.calibration_job({"params": {"frame": "image_axes"}, "runs": 200}, jobs)["job_id"]
    jobs.cancel(job)
    for _ in range(300):
        if jobs.get(job)["state"] != "running":
            break
        time.sleep(0.05)
    assert jobs.get(job)["state"] == "cancelled" and jobs.get(job)["result"] is None


def test_about_reports_tools_with_their_launchers():
    a = api.about()
    assert a["phase"] >= 3 and a["libraries"]["pyproj"] and a["libraries"]["proj"]
    assert {t["name"] for t in a["tools"]} == {"exiftool", "ffprobe", "mediainfo"}
    for t in a["tools"]:
        assert set(t) >= {"found", "version", "path", "sha256", "launcher"}


# --------------------------------------------------------------------------- T-UI-002: languages
def _strings(tag):
    return json.loads((WEB / "locales" / f"{tag}.json").read_text(encoding="utf-8"))


def _used_keys() -> set[str]:
    keys = set()
    for name in ("app.js", "plot.js"):
        keys |= set(re.findall(r'"((?:%s)\.[a-z0-9_.]+)"' % NAMESPACES, (WEB / name).read_text(encoding="utf-8")))
    keys |= set(re.findall(r'data-i18n(?:-title|-aria)?="([a-z_0-9.]+)"', (WEB / "index.html").read_text(encoding="utf-8")))
    keys = {k for k in keys if not k.endswith(".") and not k.endswith("_")}
    keys |= {f"{p}.{page}" for p in ("title", "intro") for page in PAGES}
    keys |= {f"guide.{g}" for g in ("map", "map_relative", "coverage", "errors", "diagnostics", "basemap", "media", "sound")}
    keys |= {f"flag.{f}" for f in ("conflict", "gross_bearing", "suspected_forgery")} | {"ref.kind_vector", "ref.kind_raster"}
    keys |= {f"chart.range_{k}" for k in ("x0", "x1", "y0", "y1")}
    keys |= {f"launcher.{k}" for k in ("chocolatey_shim", "scoop_shim")} | {f"frame.{k}" for k in m1_geometry.ANGLE_FRAMES}
    keys |= {f"outcome.{k}" for k in ("pass", "warn", "fail")} | {"level.error", "level.warning"}
    from geoworkosint.reason import scale as rs
    from geoworkosint.reason.review import OUTCOMES
    keys |= {f"band.{b}" for b, _, _ in rs.BANDS} | {f"review.{o}" for o in OUTCOMES}
    keys |= {f"claim.status.{s}" for s in ("draft", "under_review", "final", "withdrawn")}
    keys |= {f"cases.basis_{k}" for k in ("region", "within_layer", "none")}
    keys |= {f"kind.{k}" for k in ("evidence", "derivative", "measurement", "model_run", "claim", "review", "report")}
    from geoworkosint.modules import m0_metadata
    for mod in (m1_geometry, m0_metadata):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        keys |= {f"issue.{c}" for c in re.findall(r'Issue\("(?:error|warning)", "([a-z_]+)"', src)}
    from geoworkosint.media import audio as ma, frames as mf, measure as mm, sync as ms
    keys |= {"sound.tool_onset", "sound.tool_flash_to_bang"}
    keys |= {f"sim.gen_note_{g}" for g in ("combined", "solar", "terrain", "acoustic", "doppler")}
    tools = ("column_bearing", "skyline_point", "segment_azimuth", "length_ratio", "stated_time")
    keys |= {f"media.tool_{k}" for k in tools} | {f"media.tool_note_{k}" for k in tools}
    for mod in (mf, mm, ma, ms):
        keys |= {f"error.{c}" for c in re.findall(r'(?:Measure|Media)Error\("([a-z_]+)"', Path(mod.__file__).read_text(encoding="utf-8"))}
    from geoworkosint.geodata import fetch as gf, layers as gl, priors as gp, tiles as gt
    for mod in (gl, gp, gt, gf):
        keys |= {f"error.{c}" for c in re.findall(r'LayerError\("([a-z_]+)"', Path(mod.__file__).read_text(encoding="utf-8"))}
    for py in ("api.py", "server.py"):
        keys |= {f"error.{c}" for c in re.findall(r'ApiError\("([a-z_]+)"', (Path(api.__file__).parent / py).read_text(encoding="utf-8"))}
    return keys


def _resolve(strings: dict, key: str) -> bool:
    return key in strings or (f"{key}.plain" in strings and f"{key}.tech" in strings)


@pytest.mark.parametrize("tag", ["en-GB", "zh-Hans"])
def test_every_word_exists_in_every_language(tag):
    """Covers: T-UI-002"""
    strings = _strings(tag)["strings"]
    missing = sorted(k for k in _used_keys() if not _resolve(strings, k))
    assert not missing, missing


def test_languages_have_the_same_keys_and_placeholders():
    """Covers: T-UI-002"""
    en, zh = _strings("en-GB")["strings"], _strings("zh-Hans")["strings"]
    assert set(en) == set(zh)
    for k in en:
        assert set(re.findall(r"\{(\w+)\}", en[k])) == set(re.findall(r"\{(\w+)\}", zh[k])), k
    assert _strings("zh-Hans")["_meta"]["fallback"] == "en-GB" and _strings("zh-Hans")["_meta"]["complete"]


def test_interface_text_has_no_dashes_and_reading_modes_pair_up():
    """Covers: T-UI-002"""
    for tag in ("en-GB", "zh-Hans"):
        strings = _strings(tag)["strings"]
        for k, v in strings.items():
            assert "—" not in v and "–" not in v, (tag, k)
            if k.endswith(".plain"):
                assert k[:-6] + ".tech" in strings, k
    for name in ("app.js", "plot.js", "map.js", "index.html"):
        text = (WEB / name).read_text(encoding="utf-8")
        assert "—" not in text and "–" not in text, name


def test_locale_resolution_and_refusals():
    """Covers: T-UI-002"""
    tags = {l["tag"] for l in i18n.available_locales()}
    assert tags == {"en-GB", "zh-Hans"}
    assert i18n.resolved("zh-Hans")["strings"]["nav.overview"] == "概览"
    for bad in ("../en-GB", "xx", ""):
        with pytest.raises(KeyError):
            i18n.resolved(bad)


# --------------------------------------------------------------------------- T-UI-003: charts
def test_chart_runtime_offers_every_interaction():
    """Covers: T-UI-003"""
    js = (WEB / "plot.js").read_text(encoding="utf-8")
    for needle in ('"wheel"', "pinch", '"dblclick"', "shiftKey", "ArrowLeft", "logY", "chart.ranges", "requestFullscreen",
                   "toBlob", "image/svg+xml", "text/csv", "hidden.add", "ResizeObserver", "equal"):
        assert needle in js, needle
    css = (WEB / "app.css").read_text(encoding="utf-8")
    assert "resize: vertical" in css and "touch-action: none" in css
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert app.count("chart(") >= 3 and "Plotly" not in app   # every chart goes through the one runtime


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_chart_ticks_are_round_numbers():
    """Covers: T-UI-003"""
    script = ("global.window = {}; require(process.argv[1]); const P = window.GWPlot;"
              "console.log(JSON.stringify([P.ticks(0, 1, 5), P.ticks(-3.7, 12.2, 6), P.ticks(1, 3, 4, true), P.niceStep(97, 10)]));")
    out = subprocess.run(["node", "-e", script, str(WEB / "plot.js")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    a, b, logt, step = json.loads(out.stdout)
    assert a == [0, 0.2, 0.4, 0.6000000000000001, 0.8, 1] or [round(x, 9) for x in a] == [0, 0.2, 0.4, 0.6, 0.8, 1]
    assert b[0] >= -3.7 and b[-1] <= 12.2 and len({round(y - x, 9) for x, y in zip(b, b[1:])}) == 1
    assert logt == [1, 2, 3] and step == 10


def test_icon_matches_the_suite_style():
    """Covers: T-UI-003"""
    svg = (WEB / "icon.svg").read_text(encoding="utf-8")
    assert 'fill="#4338CA"' in svg and 'rx="220"' in svg and "#0EA5E9" in svg
    root = Path(__file__).resolve().parents[1]
    assert (root / "packaging" / "icon" / "geoworkosint.svg").read_text(encoding="utf-8") == svg
    assert (WEB / "icon_256.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------------- T-UI-004: read-only case check
def _tree_digest(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() + str(p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_case_check_reports_and_changes_nothing(populated):
    """Covers: T-UI-004"""
    folder = populated.case_dir
    populated.close()
    before = _tree_digest(folder)
    out = api.case_inspect({"path": str(folder)})
    assert _tree_digest(folder) == before
    assert out["outcome"] in ("PASS", "WARN") and not [f for f in out["findings"] if f["level"] == "FAIL"]
    assert {o["sha256"] for o in out["objects"]} >= set(populated.shas.values())


def test_case_check_reports_damage(populated):
    """Covers: T-UI-004"""
    folder = populated.case_dir
    populated.close()
    obj = next(p for p in (folder / "vault").rglob("*") if p.is_file() and p.name.startswith(populated.shas["b"]))
    obj.chmod(0o600)
    obj.write_bytes(b"tampered")
    out = api.case_inspect({"path": str(folder)})
    assert out["outcome"] == "FAIL"


def test_case_check_refuses_non_cases(tmp_path):
    """Covers: T-UI-004"""
    for body, code in (({"path": ""}, "path_missing"), ({"path": str(tmp_path / "nope")}, "path_not_folder"),
                       ({"path": str(tmp_path)}, "not_a_case")):
        with pytest.raises(api.ApiError) as exc:
            api.case_inspect(body)
        assert exc.value.code == code
