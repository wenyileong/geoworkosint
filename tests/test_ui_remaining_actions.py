"""Transfers of custody and measurements on video frames from the interface (UI-13, 0.13 programme).

Covers: T-UI-013
"""

from __future__ import annotations

from pathlib import Path

import pytest

from geoworkosint.case import Case
from geoworkosint.inventory import load_events
from geoworkosint.keys import Signer
from geoworkosint.ui import api
from geoworkosint_verifier.verify import FAIL, verify_case

P = {"u_lead": "lead pass phrase", "u_inv": "investigator pass phrase", "u_aud": "auditor pass phrase"}


@pytest.fixture()
def two(tmp_path):
    keys = {u: Signer.generate(u) for u in P}
    for u, k in keys.items():
        k.save(tmp_path / f"{u}.pem", P[u])
    for name in ("a", "b"):
        with Case.create(tmp_path / name, f"Case {name} (invented data)", keys["u_lead"], "Lead") as c:
            c.add_key(keys["u_inv"].public_key_hex, "u_inv", "Investigator", "investigator", roles=["investigator"])
            c.add_key(keys["u_aud"].public_key_hex, "u_aud", "Auditor", "auditor", roles=["auditor"])
    for n in ("one.txt", "two.txt"):
        (tmp_path / n).write_text(n, encoding="utf-8")
    cs = api.CaseSessions()

    def key(user):
        return {"file": str(tmp_path / f"{user}.pem"), "user_id": user, "passphrase": P[user]}

    def open_as(user, name="a"):
        return cs.open({"path": str(tmp_path / name), "key": key(user)})
    yield tmp_path, cs, open_as, key
    cs.close_all()


def _act(cs, sid, action, **body):
    return cs.act(action, {"session": sid, **body})


def test_send_objects_to_another_case_copy_and_move(two):
    """Covers: T-UI-013"""
    root, cs, open_as, key = two
    lead = open_as("u_lead")
    assert "transfer" in lead["allowed"]
    sid = lead["session"]
    added = _act(cs, sid, "ingest", paths=[str(root / "one.txt"), str(root / "two.txt")])["result"]["added"]
    shas = [x["sha256"] for x in added]
    dest = {"path": str(root / "b"), "key": key("u_lead")}
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "transfer.objects", objects=shas[:1], destination=dest)
    assert e.value.code == "field_missing"                                 # a justification is required
    r = _act(cs, sid, "transfer.objects", objects=shas[:1], destination=dest, justification="shared with case b")
    assert r["result"]["count"] == 1 and r["result"]["moved"] is False
    b_ingests = [e for e in load_events(root / "b") if e["type"] == "ingest"]
    assert b_ingests[-1]["params"]["method"] == "received" and b_ingests[-1]["params"]["original_name"] == "one.txt"
    status = {o["sha256"]: o["status"] for o in r["state"]["objects"]}
    assert status[shas[0]] == "live"                                       # a copy leaves the original
    r = _act(cs, sid, "transfer.objects", objects=shas[1:], destination=dest, justification="moved", move=True)
    assert {o["sha256"]: o["status"] for o in r["state"]["objects"]}[shas[1]] != "live"
    with pytest.raises(api.ApiError) as e:                                 # the destination must not be this case
        _act(cs, sid, "transfer.objects", objects=shas[:1], destination={"path": str(root / "a"), "key": key("u_lead")},
             justification="x")
    assert e.value.code == "case_open_already"
    for name in ("a", "b"):
        assert verify_case(root / name).outcome != FAIL


def test_transfer_roles_and_destination_membership(two):
    """Covers: T-UI-013"""
    root, cs, open_as, key = two
    lead = open_as("u_lead")["session"]
    sha = _act(cs, lead, "ingest", paths=[str(root / "one.txt")])["result"]["added"][0]["sha256"]
    cs.close({"session": lead})
    aud = open_as("u_aud")
    assert "transfer" not in aud["allowed"]
    with pytest.raises(api.ApiError) as e:
        _act(cs, aud["session"], "transfer.objects", objects=[sha], destination={"path": str(root / "b"), "key": key("u_aud")},
             justification="x")
    assert e.value.code == "role_denied"
    with pytest.raises(api.ApiError) as e:
        _act(cs, aud["session"], "transfer.case", dest=str(root / "elsewhere"), justification="x")
    assert e.value.code == "role_denied"
    cs.close({"session": aud["session"]})
    inv = open_as("u_inv")["session"]
    with pytest.raises(api.ApiError) as e:                                 # only a case lead may move (tombstone)
        _act(cs, inv, "transfer.objects", objects=[sha], destination={"path": str(root / "b"), "key": key("u_inv")},
             justification="x", move=True)
    assert e.value.code == "role_denied"
    assert not [e for e in load_events(root / "b") if e["type"] == "ingest"]          # nothing arrived


def test_whole_case_copy_and_handover(two):
    """Covers: T-UI-013"""
    root, cs, open_as, key = two
    sid = open_as("u_lead")["session"]
    _act(cs, sid, "ingest", paths=[str(root / "one.txt")])
    r = _act(cs, sid, "transfer.case", dest=str(root / "copy"), mode="copy", justification="working copy")
    assert r["result"]["mode"] == "copy" and verify_case(root / "copy").outcome != FAIL
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "transfer.case", dest=str(root / "copy"), mode="copy", justification="again")
    assert e.value.code == "dest_exists"
    r = _act(cs, sid, "transfer.case", dest=str(root / "handed"), mode="handoff", justification="to the next investigator")
    assert r["closed"] is True and Path(r["result"]["dest"]) == root / "handed"
    with pytest.raises(api.ApiError) as e:                                 # the session ended with the handover
        cs.state({"session": sid})
    assert e.value.code == "session_unknown"
    assert verify_case(root / "handed").outcome != FAIL
    again = cs.open({"path": str(root / "handed"), "key": key("u_lead")})  # the case can be opened where it now is
    assert again["user_id"] == "u_lead"


def test_measurements_on_a_video_frame(two):
    """Covers: T-UI-013"""
    from media_fixtures import tagged_mp4
    root, cs, open_as, key = two
    clip = tagged_mp4(root)
    media = api.Media()
    m = media.open({"path": str(clip)})
    assert m["frames"] > 1
    sid = open_as("u_lead")["session"]
    item = {"tool": "stated_time", "unix_s": "1780000000", "sigma_s": "60", "source": "stated"}
    with pytest.raises(api.ApiError) as e:
        cs.record_measurements({"session": sid, "id": m["id"], "frame": 3, "lens": None, "items": [item]}, media)
    assert e.value.code == "not_in_case"
    _act(cs, sid, "ingest", paths=[str(clip)])
    with pytest.raises(api.ApiError) as e:
        cs.record_measurements({"session": sid, "id": m["id"], "frame": m["frames"], "lens": None, "items": [item]}, media)
    assert e.value.code == "frame_invalid"
    r = cs.record_measurements({"session": sid, "id": m["id"], "frame": 3, "lens": None, "items": [item],
                                "justification": "time on frame 3"}, media)
    assert r["count"] == 1 and r["frame"] == 3 and r["frame_recorded"] is True and r["frame_sha256"] != m["sha256"]
    again = cs.record_measurements({"session": sid, "id": m["id"], "frame": 3, "lens": None, "items": [item]}, media)
    assert again["frame_recorded"] is False and again["frame_sha256"] == r["frame_sha256"]      # the frame is reused
    other = cs.record_measurements({"session": sid, "id": m["id"], "frame": 5, "lens": None, "items": [item]}, media)
    assert other["frame_sha256"] != r["frame_sha256"]
    derives = [e for e in load_events(root / "a") if e["type"] == "derive" and (e.get("params") or {}).get("frame") is not None]
    assert sorted(e["params"]["frame"] for e in derives) == [3, 5]
    assert verify_case(root / "a").outcome != FAIL


def test_moving_part_of_the_reasoning_record_is_refused_before_anything_moves(two):
    """Covers: T-UI-013"""
    from geoworkosint.case import KEPT_ROLES
    root, cs, open_as, key = two
    sid = open_as("u_lead")["session"]
    sha = _act(cs, sid, "ingest", paths=[str(root / "one.txt")])["result"]["added"][0]["sha256"]
    case = cs._open[sid]["case"]
    role = sorted(KEPT_ROLES)[0]
    kept = case.derive([sha], b'{"invented": "reasoning record"}', {"name": "test", "version": "0", "binary_sha256": None, "args": []}, role)["outputs"][0]["sha256"]
    with pytest.raises(api.ApiError) as e:
        _act(cs, sid, "transfer.objects", objects=[kept], destination={"path": str(root / "b"), "key": key("u_lead")},
             justification="x", move=True)
    assert e.value.code == "action_failed" and "reasoning record" in e.value.message
    assert not [e for e in load_events(root / "b") if e["type"] == "ingest"]          # nothing arrived


def test_transfers_by_clicking_in_a_browser(two):
    """Covers: T-UI-013"""
    import threading

    from conftest import installed_browser, launch_chromium
    if installed_browser() is None:
        pytest.skip("no installed Chrome or Edge to drive")
    playwright = pytest.importorskip("playwright.sync_api")
    from geoworkosint.ui import server
    root, cs, open_as, key = two
    srv = server.AppServer(server.find_port(19051))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors: list[str] = []
    try:
        with playwright.sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
            page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
            dlg = page.locator("dialog.modal")
            toast = page.locator("#toast")

            def sign_in(case):
                page.goto(url + "#/cases")
                page.wait_for_load_state("networkidle")
                page.get_by_label("Case folder").fill(str(root / case))
                page.locator('[data-i18n="cases.inspect"]').click()
                page.wait_for_load_state("networkidle")
                page.get_by_role("button", name="Open for work").click()
                dlg.locator('input[aria-label="Key file"]').fill(str(root / "u_lead.pem"))
                dlg.locator('input[aria-label="Your user id"]').fill("u_lead")
                dlg.locator('input[aria-label="Key passphrase"]').fill(P["u_lead"])
                dlg.locator('button[type="submit"]').click()
                page.wait_for_function("() => document.querySelector('#statusbar .sb-who').textContent.includes('u_lead')")   # signed in

            sign_in("a")
            page.get_by_role("tab", name="Evidence").click()
            page.get_by_label("Files or folders to add").fill(f"{root / 'one.txt'}\n{root / 'two.txt'}")
            page.get_by_role("button", name="Add to the case").click()
            page.wait_for_function("() => document.querySelectorAll('.data-table tbody tr').length === 2")
            page.get_by_role("button", name="Send chosen to another case…").click()
            assert "Tick the objects" in toast.inner_text()
            page.locator(".data-table tbody tr input[type=checkbox]").first.check()
            page.get_by_role("button", name="Send chosen to another case…").click()
            dlg.locator('input[aria-label="Case to send to"]').fill(str(root / "b"))
            dlg.locator('input[aria-label="Key passphrase"]').fill(P["u_lead"])
            dlg.locator("textarea").fill("shared with case b")
            dlg.locator('button[type="submit"]').click()
            page.wait_for_function("() => /copied to/.test(document.getElementById('toast').textContent)")
            assert len([e for e in load_events(root / "b") if e["type"] == "ingest"]) == 1

            page.get_by_role("tab", name="Export").click()
            page.get_by_role("button", name="Hand over or copy…").click()
            dlg.locator('input[aria-label="New folder"]').fill(str(root / "handed"))
            dlg.locator("textarea").fill("to the next investigator")
            dlg.locator('button[type="submit"]').click()
            page.wait_for_function("() => /Handed over/.test(document.getElementById('toast').textContent)")
            assert page.get_by_label("Case folder").input_value() == str(root / "handed")
            assert verify_case(root / "handed").outcome != FAIL
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert errors == []
