"""Phase 6: the Sound page (read-only) and the round trip of its files into a case.

Covers: T-UI-007, T-SYNC-002
"""

from __future__ import annotations

import http.client
import json
import shutil
import threading

import pytest

from geoworkosint.media.audio import record_event_file
from geoworkosint.media.frames import MediaError
from geoworkosint.media.sync import record_sync_file
from geoworkosint.ui import server

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg and ffprobe are needed")


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    from geoworkosint.sim.acoustic_e2e import plan, render
    d = tmp_path_factory.mktemp("rec")
    truth = plan(3)
    paths = []
    for name, data in render(truth, 3).items():
        (d / name).write_bytes(data)
        paths.append(d / name)
    return truth, sorted(paths)


@pytest.fixture()
def srv():
    s = server.serve(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def _post(s, path, body):
    port = s.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    conn.request("POST", path, body=json.dumps(body).encode(),
                 headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", server.TOKEN_HEADER: s.token})
    r = conn.getresponse()
    out = r.status, json.loads(r.read())
    conn.close()
    return out


def test_views_events_and_offsets_through_the_api(srv, recordings, case):
    """Covers: T-SYNC-002"""
    truth, paths = recordings
    ids = [_post(srv, "/api/media/open", {"path": str(p)})[1] for p in paths[:2]]
    assert all(i["audio"] and i["frames"] > 0 for i in ids)
    st, view = _post(srv, "/api/audio/view", {"id": ids[0]["id"], "start_s": "27"})
    assert st == 200 and view["spectrogram"]["rows"] * view["spectrogram"]["cols"] == len(view["spectrogram"]["values"])
    assert len(view["onsets"]) >= len(truth.emissions)
    on = sorted(view["onsets"], key=lambda o: -o["strength"])[:2]
    items = [{"tool": "onset", "event_id": f"E{k + 1}", "sensor_id": "V1", "time_s": str(o["time_s"]), "sigma_s": "0.002"}
             for k, o in enumerate(sorted(on, key=lambda o: o["time_s"]))]
    st, doc = _post(srv, "/api/audio/file", {"id": ids[0]["id"], "items": items})
    sha = case.ingest(paths[0])["outputs"][0]["sha256"]
    assert doc["source"]["sha256"] == sha
    rec = record_event_file(case, sha, doc)
    assert [o["value"]["event_id"] for o in rec["observations"]] == ["E1", "E2"]
    # synchronisation over the announcement, recorded after being run again on the case's copies
    st, res = _post(srv, "/api/audio/sync", {"id_a": ids[0]["id"], "id_b": ids[1]["id"], "max_lag_s": "8", "start_s": "0", "end_s": "26",
                                             "clock_a": "V1", "clock_b": "V2"})
    assert st == 200 and not res["ambiguous"] and res["observation"]["kind"] == "clock_offset"
    case.ingest(paths[1])
    rs = record_sync_file(case, res["file"])
    stored = json.loads(case.read_for_analysis(rs["measurement_set_sha256"], "test"))
    assert stored["observations"] == [res["observation"]]
    bad = json.loads(json.dumps(res["file"]))
    bad["observations"][0]["value"]["offset_s"] = str(float(res["offset_s"]) + 0.01)
    with pytest.raises(MediaError) as exc:
        record_sync_file(case, bad)
    assert exc.value.code == "set_mismatch"


def test_the_sound_page_marks_and_synchronises(srv, recordings, tmp_path):
    """Covers: T-UI-007"""
    try:
        from playwright.sync_api import sync_playwright
        from conftest import launch_chromium
        p = sync_playwright().start()
        browser = launch_chromium(p)
    except Exception as exc:                        # noqa: BLE001 - no browser on this machine
        pytest.skip(f"no browser available: {exc}")
    truth, paths = recordings
    try:
        page = browser.new_page(viewport={"width": 1400, "height": 1200})
        problems = []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
        page.goto(srv.url + "#/sound")
        for pth in paths[:2]:
            page.get_by_label("Recording", exact=True).fill(str(pth))
            page.get_by_role("button", name="Open", exact=True).click()
            page.wait_for_selector(f"text={pth.name}", timeout=30_000)
        page.get_by_role("button", name=paths[0].name).click()
        page.get_by_label("From (s)").fill("27")
        page.get_by_role("button", name="Show the sound").first.click()
        page.wait_for_selector("text=Proposed onsets", timeout=60_000)
        page.get_by_role("button", name="Use as this event").first.click()
        page.wait_for_selector("text=Arrival of a sound", timeout=10_000)
        with page.expect_download() as dl:
            page.get_by_role("button", name="Download the event file").click()
        doc = json.loads(open(dl.value.path(), encoding="utf-8").read())
        assert doc["observations"][0]["kind"] == "acoustic_onset" and doc["items"][0]["event_id"] == "E1"
        page.get_by_label("Span from (s, on a's clock)").fill("0")
        page.get_by_label("Span to (s)").fill("26")
        page.get_by_role("button", name="Find the offset").click()
        page.wait_for_selector("text=Offset (b minus a)", timeout=60_000)
        with page.expect_download() as dl:
            page.get_by_role("button", name="Download the synchronisation file").click()
        sync = json.loads(open(dl.value.path(), encoding="utf-8").read())
        assert sync["observations"][0]["kind"] == "clock_offset"
        assert not problems, problems
    finally:
        browser.close()
        p.stop()
