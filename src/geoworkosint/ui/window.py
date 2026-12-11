"""The interface in its own window instead of a browser tab (optional; needs ``pywebview``).

The interface is unchanged: the same local server on 127.0.0.1 with its session token and content security
policy, shown in a native window by the operating system's web view (Microsoft Edge WebView2 on Windows,
WebKit on macOS, WebKitGTK or Qt on Linux). Without ``pywebview`` the interface opens in the browser as
before.

In its own window the program also behaves like a desktop application (0.12): an application menu with
keyboard shortcuts; the operating system's own file and folder dialogs (``/api/native/pick``); files dropped
onto the window arriving with their full paths, to be added to an open case; and the window's size and
place remembered between sessions.

    python -m geoworkosint.ui.window        or        GeoWorkOSINT.exe --window
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from .paths import settings_dir  # noqa: F401  (kept importable from here)
from .server import main as browser_main
from .server import serve

TITLE = "GeoWork OSINT"
DEFAULT_SIZE = (1440, 920)
MIN_SIZE = (960, 640)


def available() -> bool:
    try:
        import webview  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------- remembered window size and place
def load_geometry(path: Path | None = None) -> dict:
    """The saved size and place, kept within sensible bounds; the default when nothing usable was saved."""
    path = path or settings_dir() / "window.json"
    try:
        g = json.loads(path.read_text(encoding="utf-8"))
        w, h = int(g["width"]), int(g["height"])
        x, y = g.get("x"), g.get("y")
        out = {"width": min(max(w, MIN_SIZE[0]), 7680), "height": min(max(h, MIN_SIZE[1]), 4320)}
        if isinstance(x, int) and isinstance(y, int) and -200 <= x <= 7680 and -200 <= y <= 4320:
            out.update(x=x, y=y)
        return out
    except (OSError, ValueError, KeyError, TypeError):
        return {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1]}


def save_geometry(window, path: Path | None = None) -> None:
    path = path or settings_dir() / "window.json"
    try:
        g = {"width": int(window.width), "height": int(window.height)}
        if getattr(window, "x", None) is not None and getattr(window, "y", None) is not None:
            g.update(x=int(window.x), y=int(window.y))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(g), encoding="utf-8")
    except (OSError, ValueError, TypeError, AttributeError):
        pass                                           # remembering the size is a convenience, never an error


# --------------------------------------------------------------------------- menus and dropped files
def run_command(window, name: str) -> None:
    """Ask the page to do something (``window.GeoWork.command``); names are fixed here, never from input."""
    window.evaluate_js("window.GeoWork && window.GeoWork.command(%s)" % json.dumps(name))


def build_menu(webview, window, server) -> list:
    """The application menu. Every item runs a fixed command in the page or stops the program."""
    menu = getattr(webview, "menu", None)
    if menu is None:
        return []
    M, A, Sep = menu.Menu, menu.MenuAction, menu.MenuSeparator

    def go(name):
        return lambda: run_command(window, name)

    return [
        M("File", [A("Open a case…", go("open_case")), A("Command palette…  (Ctrl+K)", go("palette")), Sep(),
                   A("Quit", lambda: window.destroy())]),
        M("View", [A("Overview", go("overview")), A("Scenario workbench", go("simulator")), A("Calibration", go("calibration")),
                   A("Geodesy", go("geodesy")), A("Reference data", go("reference")), A("Measuring", go("media")),
                   A("Sound", go("sound")), A("Case check", go("cases")), Sep(),
                   A("Switch light and dark", go("theme")), A("Plain or technical wording", go("technical"))]),
        M("Help", [A("Methods", go("methods")), A("Keyboard shortcuts  (?)", go("shortcuts"))]),
    ]


def dropped_paths(event: dict) -> list[str]:
    """Full paths of the files in a pywebview drop event (``pywebviewFullPath``, pywebview 5 and later)."""
    files = ((event or {}).get("dataTransfer") or (event or {}).get("domTransfer") or {}).get("files") or []
    return [f["pywebviewFullPath"] for f in files if isinstance(f, dict) and isinstance(f.get("pywebviewFullPath"), str)]


def forward_drop(window, event: dict) -> list[str]:
    """Hand dropped files' paths to the page as a ``geowork-drop`` event; the page decides what to do."""
    paths = dropped_paths(event)
    if paths:
        window.evaluate_js("window.dispatchEvent(new CustomEvent('geowork-drop', {detail: %s}))" % json.dumps(paths))
    return paths


def _subscribe_drop(window) -> None:
    try:
        from webview.dom import DOMEventHandler
        window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
        window.dom.document.events.drop += DOMEventHandler(lambda e: forward_drop(window, e), True, True)
    except Exception:  # an older pywebview or a platform without the DOM bridge: drop simply does nothing
        pass


# --------------------------------------------------------------------------- the window
def open_window(server, webview_module=None, *, start: bool = True, geometry_path: Path | None = None):
    """Serve in a background thread and show ``server.url`` in a native window. The window closes when the
    interface's Quit button stops the server, and closing the window stops the server."""
    webview = webview_module
    if webview is None:
        import webview
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    g = load_geometry(geometry_path)
    window = webview.create_window(TITLE, server.url, width=g["width"], height=g["height"], x=g.get("x"), y=g.get("y"),
                                   min_size=MIN_SIZE, text_select=True)
    server.window = window                             # the server can now show native dialogs (/api/native/pick)
    settings = getattr(webview, "settings", None)    # pywebview's settings mapping (not a dict subclass)
    if settings is not None and "ALLOW_DOWNLOADS" in settings:
        settings["ALLOW_DOWNLOADS"] = True             # report, scenario and chart downloads
    events = getattr(window, "events", None)
    if events is not None:
        try:
            events.loaded += lambda: _subscribe_drop(window)
            events.closing += lambda: save_geometry(window, geometry_path)
        except Exception:  # noqa: BLE001 - events are a convenience
            pass

    def watch() -> None:                               # Quit in the interface stops the server: close the window too
        thread.join()
        try:
            window.destroy()
        except Exception:  # the window may already be closed
            pass
    threading.Thread(target=watch, daemon=True).start()
    if start:
        menu = build_menu(webview, window, server)
        webview.start(private_mode=False, **({"menu": menu} if menu else {}))   # keep language, wording and theme
        server.window = None
        server.shutdown()
        server.server_close()
    return window


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m geoworkosint.ui.window", description="GeoWork OSINT in its own window")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--new-instance", action="store_true", help="start even if the program is already running")
    ap.add_argument("--open", metavar="PATH", help="a case folder or a .gwbackup file to open")
    args = ap.parse_args(argv)
    if not available():
        print("pywebview is not installed, so the interface opens in the browser instead "
              "(python -m pip install pywebview).", flush=True)
        return browser_main((["--port", str(args.port)] if args.port else []) + (["--new-instance"] if args.new_instance else [])
                            + (["--open", args.open] if args.open else []))
    from . import instance
    from .server import handed_over
    if not args.new_instance and handed_over(instance, open_path=args.open):
        return 0
    server = serve(args.port)
    if args.open:
        server.pending.put(args.open)
    held = False if args.new_instance else instance.claim(server, "window")
    print(f"GeoWork OSINT interface in its own window ({server.url}, 127.0.0.1 only)", flush=True)
    try:
        open_window(server)
    finally:
        if held:
            instance.release(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
