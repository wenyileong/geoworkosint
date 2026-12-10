"""Single instance (UI-12, 0.13 programme): a second launch hands over to the running program.

Covers: T-UI-012
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from geoworkosint.ui import instance, server

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOWORK_SETTINGS_DIR", str(tmp_path / "settings"))
    return tmp_path / "settings"


@pytest.fixture
def live():
    srv = server.AppServer(server.find_port(19011))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def test_lock_claim_read_release(settings, live):
    """Covers: T-UI-012"""
    assert instance.claim(live, "browser")
    path = instance.lock_path()
    assert path.parent == settings
    info = instance.read(path)
    assert info["port"] == live.server_address[1] and info["instance"] == live.instance_id and info["pid"] == os.getpid()
    if os.name == "posix":
        assert (path.stat().st_mode & 0o777) == 0o600            # the token is readable by its owner only
    assert instance.running() == info
    other = server.AppServer(server.find_port(19031))
    try:
        assert not instance.claim(other, "browser")               # a live program holds it
        instance.release(other)                                   # not other's: left alone
        assert path.exists()
    finally:
        other.server_close()
    instance.release(live)
    assert not path.exists()


def test_stale_locks_are_replaced(settings, live):
    """Covers: T-UI-012"""
    path = instance.lock_path()
    path.parent.mkdir(parents=True)
    base = {"port": 1, "instance": "gone", "token": "t", "mode": "browser"}
    path.write_text(json.dumps({**base, "pid": 2 ** 22 + 12345, "since": time.time()}))   # no such process
    assert instance.running() is None
    assert instance.claim(live, "browser")
    path.unlink()
    # this process lives but nothing answers on the port: young lock kept (may be starting), old lock replaced
    path.write_text(json.dumps({**base, "pid": os.getpid(), "since": time.time()}))
    assert not instance.claim(live, "browser")
    path.write_text(json.dumps({**base, "pid": os.getpid(), "since": time.time() - instance.STARTUP_GRACE_S - 5}))
    assert instance.claim(live, "browser")
    path.write_text("not json")                                   # an unreadable lock counts as stale
    assert instance.read(path) is None
    assert instance.claim(live, "browser")


def test_a_server_on_the_port_that_is_not_ours_does_not_count(settings, live):
    """Covers: T-UI-012"""
    path = instance.lock_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"port": live.server_address[1], "instance": "someone-else", "token": live.token,
                                "pid": os.getpid(), "mode": "browser", "since": time.time() - 999}))
    assert instance.running() is None


def test_focus_needs_the_token_and_brings_the_window_forward(live):
    """Covers: T-UI-012"""
    port = live.server_address[1]
    def post(token):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/instance/focus", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-GeoWork-Token": token})
        try:
            with OPENER.open(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None
    assert post("wrong")[0] == 403
    assert post(live.token) == (200, {"focused": "browser", "url": live.url})
    calls = []
    class Window:
        on_top = False
        def restore(self): calls.append("restore")
        def show(self): calls.append("show")
    live.window = Window()
    assert post(live.token) == (200, {"focused": "window"})
    assert calls == ["restore", "show"]


def test_second_launch_hands_over_in_process(settings, live, monkeypatch):
    """Covers: T-UI-012"""
    assert instance.claim(live, "browser")
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", lambda url: opened.append(url))
    t0 = time.time()
    assert server.main([]) == 0                                    # returns at once instead of serving
    assert time.time() - t0 < 10
    assert opened == [live.url]
    instance.release(live)


def test_second_launch_hands_over_as_a_separate_program(tmp_path):
    """Covers: T-UI-012"""
    env = {**os.environ, "GEOWORK_SETTINGS_DIR": str(tmp_path / "s"), "PYTHONUTF8": "1"}
    first = subprocess.Popen([sys.executable, "-m", "geoworkosint.ui", "--no-browser"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            if instance.running(tmp_path / "s" / instance.LOCK_NAME):
                break
            time.sleep(0.2)
        info = instance.running(tmp_path / "s" / instance.LOCK_NAME)
        assert info and info["mode"] == "browser"
        second = subprocess.run([sys.executable, "-m", "geoworkosint.ui", "--no-browser"], env=env,
                                capture_output=True, text=True, timeout=60)
        assert second.returncode == 0 and "already running" in second.stdout
        third = subprocess.Popen([sys.executable, "-m", "geoworkosint.ui", "--no-browser", "--new-instance"], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            line = third.stdout.readline()
            assert "GeoWork OSINT interface:" in line                   # --new-instance starts its own server
        finally:
            third.terminate(); third.wait(10)
        assert instance.running(tmp_path / "s" / instance.LOCK_NAME)["instance"] == info["instance"]   # lock untouched
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/quit", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-GeoWork-Token": info["token"]})
        OPENER.open(req, timeout=5).read()
        first.wait(30)
        assert not (tmp_path / "s" / instance.LOCK_NAME).exists()       # released on the way out
    finally:
        if first.poll() is None:
            first.kill()
