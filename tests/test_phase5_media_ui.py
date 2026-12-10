"""Phase 5: the measuring page (read-only) and the measurement file round trip into a case.

Covers: T-UI-006, T-MEDIA-003
"""

from __future__ import annotations

import http.client
import io
import json
import shutil
import threading

import numpy as np
import pytest

from geoworkosint.media.measure import MeasureError, record_measurement_file
from geoworkosint.ui import server

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg and ffprobe are needed to read frames")

W, H, POST_X = 800, 500, 600


@pytest.fixture()
def picture(tmp_path):
    from PIL import Image
    img = np.zeros((H, W, 3), dtype="uint8")
    img[:] = (200, 220, 240)
    img[300:, :] = (112, 128, 96)
    img[250:330, POST_X - 1:POST_X + 2] = (255, 0, 0)
    path = tmp_path / "synthetic_photo.png"
    Image.fromarray(img).save(path)
    return path


@pytest.fixture()
def srv():
    s = server.serve(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def _req(s, method, path, body=None):
    port = s.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"Host": f"127.0.0.1:{port}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.update({"Content-Type": "application/json", server.TOKEN_HEADER: s.token})
    conn.request(method, path, body=data, headers=h)
    r = conn.getresponse()
    out = r.status, r.read()
    conn.close()
    return out


def test_frames_measures_and_files_through_the_api(srv, picture, case):
    """Covers: T-MEDIA-003"""
    st, body = _req(srv, "POST", "/api/media/open", {"path": str(picture)})
    info = json.loads(body)
    assert st == 200 and (info["width"], info["height"], info["frames"]) == (W, H, 1)
    st, png = _req(srv, "GET", f"/api/media/{info['id']}/frames/0")
    assert st == 200 and png.startswith(b"\x89PNG")
    assert _req(srv, "GET", f"/api/media/{info['id']}/frames/1")[0] == 404
    lens = {"width": W, "height": H, "fov_deg": "60"}
    item = {"tool": "column_bearing", "x": str(POST_X + 0.5), "y": "290", "sigma_px": "1", "point_id": "L1"}
    st, body = _req(srv, "POST", "/api/media/measure", {"lens": lens, "item": item})
    obs = json.loads(body)["observation"]
    f = W / 2 / np.tan(np.radians(30))
    assert float(obs["value"]["azimuth_deg"]) == pytest.approx(np.degrees(np.arctan2(POST_X + 0.5 - W / 2, f)), abs=1e-5)
    assert json.loads(_req(srv, "POST", "/api/media/measure", {"lens": None, "item": item})[1])["error"] == "lens_missing"
    st, body = _req(srv, "POST", "/api/media/file", {"id": info["id"], "frame": 0, "lens": lens, "items": [item]})
    doc = json.loads(body)
    assert st == 200 and doc["source"]["sha256"] == info["sha256"] and doc["observations"] == [obs]
    # recorded in a case against the stored frame, with the observations recomputed
    from geoworkosint.media.frames import record_frame
    media_sha = case.ingest(picture)["outputs"][0]["sha256"]
    assert media_sha == info["sha256"]
    frame = record_frame(case, media_sha, 0)["frame_sha256"]
    rec = record_measurement_file(case, frame, doc)
    stored = json.loads(case.read_for_analysis(rec["measurement_set_sha256"], "test"))
    assert stored["observations"] == [obs] and stored["frame_sha256"] == frame
    edited = json.loads(json.dumps(doc))
    edited["observations"][0]["value"]["azimuth_deg"] = "1.0"
    with pytest.raises(MeasureError) as exc:
        record_measurement_file(case, frame, edited)
    assert exc.value.code == "set_mismatch"


def test_the_measuring_page_blurs_measures_and_downloads(srv, picture, tmp_path):
    """Covers: T-UI-006"""
    try:
        from playwright.sync_api import sync_playwright
        from conftest import launch_chromium
        p = sync_playwright().start()
        browser = launch_chromium(p)
    except Exception as exc:                        # noqa: BLE001 - no browser on this machine
        pytest.skip(f"no browser available: {exc}")
    try:
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        problems, requests = [], []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
        page.on("request", lambda r: requests.append(r.url))
        page.goto(srv.url + "#/media")
        page.get_by_label("Image or video file").fill(str(picture))
        page.get_by_role("button", name="Open", exact=True).click()
        page.wait_for_selector("text=Points picked: 0 of 1", timeout=30_000)
        page.get_by_label("Horizontal field of view (degrees)").fill("60")
        page.get_by_label("Horizontal field of view (degrees)").dispatch_event("change")
        canvas = page.locator(".card canvas").last
        page.wait_for_timeout(500)
        blurred = canvas.screenshot()
        box = canvas.bounding_box()
        canvas.click(position={"x": box["width"] / 2, "y": box["height"] / 2})       # the middle of the picture
        page.wait_for_selector("text=Measurements", timeout=10_000)
        page.wait_for_selector("td:has-text('bearing')", timeout=10_000)
        row = page.locator("table tbody tr").first.inner_text()
        assert "azimuth_deg" in row
        page.get_by_role("button", name="Show the picture").click()
        page.locator('dialog.modal button[type="submit"]').click()      # the page's own confirmation (0.12)
        page.wait_for_selector("text=Blur the picture")
        page.wait_for_timeout(500)
        shown = page.locator(".card canvas").last.screenshot()
        assert blurred != shown
        with page.expect_download() as dl:
            page.get_by_role("button", name="Download the measurement file").click()
        doc = json.loads(open(dl.value.path(), encoding="utf-8").read())
        assert doc["items"][0]["tool"] == "column_bearing" and doc["observations"][0]["kind"] == "bearing"
        x = float(doc["items"][0]["x"])
        assert abs(x - W / 2) < 60                    # near the middle (the axes take some room on the left)
        f = W / 2 / np.tan(np.radians(30))
        az = float(doc["observations"][0]["value"]["azimuth_deg"])
        assert ((az + 180) % 360 - 180) == pytest.approx(np.degrees(np.arctan2(x - W / 2, f)), abs=1e-5)
        assert not [u for u in requests if not u.startswith(srv.url[:-1]) and not u.startswith(("data:", "blob:"))]
        assert not problems, problems
    finally:
        browser.close()
        p.stop()
