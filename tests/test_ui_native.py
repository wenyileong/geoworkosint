"""The program in its own window behaving like a desktop application (0.12): menus, native file dialogs, files
dropped onto the window, and the window's size and place remembered. Tested with a stand-in for pywebview,
so it runs on any machine.

Covers: T-UI-011
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from geoworkosint.ui import window as W


class Events:
    def __init__(self):
        self.loaded, self.closing = Hook(), Hook()


class Hook(list):
    def __iadd__(self, fn):
        self.append(fn)
        return self


class Window:
    def __init__(self):
        self.js, self.events, self.width, self.height, self.x, self.y = [], Events(), 1500, 950, 40, 30
        self.destroyed = False

    def evaluate_js(self, code):
        self.js.append(code)

    def destroy(self):
        self.destroyed = True


class Menu:
    def __init__(self, title, items):
        self.title, self.items = title, items


class Action:
    def __init__(self, title, fn):
        self.title, self.fn = title, fn


class Separator:
    pass


class Webview:
    class menu:                                       # noqa: N801 - mirrors pywebview's module layout
        Menu, MenuAction, MenuSeparator = Menu, Action, Separator

    def __init__(self):
        self.settings = {"ALLOW_DOWNLOADS": False}
        self.window = Window()

    def create_window(self, title, url, **kw):
        self.created = kw
        return self.window

    def start(self, **kw):
        self.started = kw


def test_window_geometry_is_remembered_within_bounds(tmp_path):
    """Covers: T-UI-011"""
    p = tmp_path / "window.json"
    assert W.load_geometry(p) == {"width": 1440, "height": 920}            # nothing saved yet
    win = Window()
    W.save_geometry(win, p)
    assert W.load_geometry(p) == {"width": 1500, "height": 950, "x": 40, "y": 30}
    p.write_text(json.dumps({"width": 10, "height": 99999, "x": -9999, "y": 5}), encoding="utf-8")
    assert W.load_geometry(p) == {"width": 960, "height": 4320}             # clamped, and an off-screen place dropped
    p.write_text("not json", encoding="utf-8")
    assert W.load_geometry(p)["width"] == 1440


def test_dropped_files_reach_the_page_with_full_paths():
    """Covers: T-UI-011"""
    win = Window()
    event = {"dataTransfer": {"files": [{"name": "a.jpg", "pywebviewFullPath": "C:\\Evidence\\a.jpg"},
                                        {"name": "b", "pywebviewFullPath": "/home/x/it's \"b\""}, {"name": "no path"}]}}
    assert W.forward_drop(win, event) == ["C:\\Evidence\\a.jpg", "/home/x/it's \"b\""]
    js = win.js[-1]
    assert js.startswith("window.dispatchEvent(new CustomEvent('geowork-drop'")
    detail = json.loads(js[js.index("detail: ") + 8: js.rindex("}))")])
    assert detail == ["C:\\Evidence\\a.jpg", "/home/x/it's \"b\""]             # quoted as JSON, so no injection
    assert W.forward_drop(win, {}) == [] and len(win.js) == 1


def test_menu_runs_fixed_commands_in_the_page():
    """Covers: T-UI-011"""
    wv = Webview()
    menu = W.build_menu(wv, wv.window, None)
    assert [m.title for m in menu] == ["File", "View", "Help"]
    actions = {a.title: a for m in menu for a in m.items if isinstance(a, Action)}
    actions["Case check"].fn()
    actions["Open a case…"].fn()
    actions["Command palette…  (Ctrl+K)"].fn()
    actions["Keyboard shortcuts  (?)"].fn()
    assert wv.window.js == ['window.GeoWork && window.GeoWork.command("cases")', 'window.GeoWork && window.GeoWork.command("open_case")',
                            'window.GeoWork && window.GeoWork.command("palette")',
                            'window.GeoWork && window.GeoWork.command("shortcuts")']
    actions["Quit"].fn()
    assert wv.window.destroyed


def test_window_tells_the_page_and_offers_dialogs(tmp_path):
    """Covers: T-UI-011"""
    import threading

    from geoworkosint.ui.server import serve
    tab = serve(None)
    threading.Thread(target=tab.serve_forever, daemon=True).start()
    try:
        page = urllib.request.urlopen(tab.url, timeout=10).read()
        assert b'name="geowork-native" content="0"' in page               # a browser tab: no native dialogs
    finally:
        tab.shutdown()
        tab.server_close()
    srv = serve(None)
    wv = Webview()
    W.open_window(srv, wv, start=False, geometry_path=tmp_path / "window.json")
    try:
        assert srv.window is wv.window and wv.created["min_size"] == (960, 640)
        assert b'name="geowork-native" content="1"' in urllib.request.urlopen(srv.url, timeout=10).read()
        assert len(wv.window.events.loaded) == 1 and len(wv.window.events.closing) == 1
        wv.window.events.closing[0]()                                    # closing saves the size and place
        assert W.load_geometry(tmp_path / "window.json")["width"] == 1500
    finally:
        srv.shutdown()
        srv.server_close()


def test_windowed_launcher_probe_and_installer_script(tmp_path):
    """Covers: T-UI-011"""
    import importlib.util

    import geoworkosint
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("launcher_window", root / "packaging" / "launcher_window.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "probe.txt"
    assert mod.main(["--probe", str(out)]) == 0
    assert out.read_text(encoding="utf-8").splitlines()[0] == geoworkosint.__version__
    iss = (root / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss and "GeoWork OSINT.exe" in iss
    assert "HKLM" not in iss and "HKA;" not in iss                       # never for other users
    regs = [ln for ln in iss.splitlines() if ln.startswith("Root:")]
    assert regs and all(ln.startswith("Root: HKCU;") and "Tasks: " in ln for ln in regs)   # each one only if ticked
    tasks = [ln for ln in iss.splitlines() if ln.startswith("Name: ") and "Flags: unchecked" in ln]
    assert len(tasks) == 2                                                  # both choices off unless ticked
    assert iss.count('--open ""%1"""') == 2
    specfile = (root / "packaging" / "geoworkosint.spec").read_text(encoding="utf-8")
    assert 'name="GeoWork OSINT"' in specfile and "console=False" in specfile


def test_file_dialogs_work_without_pywebview_importable(monkeypatch):
    """Covers: T-UI-011"""
    import sys

    from geoworkosint.ui import api
    monkeypatch.setitem(sys.modules, "webview", None)          # import fails, as on a machine without pywebview
    seen = []

    class Window:
        def create_file_dialog(self, dtype, **kw):
            seen.append(int(dtype))
            return ("/x/a.txt",)
    assert api.native_pick({"kind": "open"}, Window()) == {"paths": ["/x/a.txt"]}
    api.native_pick({"kind": "folder"}, Window())
    api.native_pick({"kind": "save", "filename": "r.html"}, Window())
    assert seen == [10, 20, 30]

    class Broken:
        def create_file_dialog(self, dtype, **kw):
            raise RuntimeError("closing")
    import pytest
    with pytest.raises(api.ApiError) as err:
        api.native_pick({"kind": "open"}, Broken())
    assert err.value.code == "dialog_failed"
