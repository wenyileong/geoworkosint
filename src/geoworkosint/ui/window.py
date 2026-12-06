"""The interface in its own window instead of a browser tab (optional; needs ``pywebview``).

The interface is unchanged: the same local server on 127.0.0.1 with its session token and content security
policy, shown in a native window by the operating system's web view (Microsoft Edge WebView2 on Windows,
WebKit on macOS, WebKitGTK or Qt on Linux). Without ``pywebview`` the interface opens in the browser as
before.

    python -m geoworkosint.ui.window        or        GeoWorkOSINT.exe --window
"""

from __future__ import annotations

import threading

from .server import main as browser_main
from .server import serve

TITLE = "GeoWork OSINT"


def available() -> bool:
    try:
        import webview  # noqa: F401
    except ImportError:
        return False
    return True


def open_window(server, webview_module=None, *, start: bool = True):
    """Serve in a background thread and show ``server.url`` in a native window. The window closes when the
    interface's Quit button stops the server, and closing the window stops the server."""
    webview = webview_module
    if webview is None:
        import webview
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    window = webview.create_window(TITLE, server.url, width=1440, height=920, min_size=(960, 640), text_select=True)
    settings = getattr(webview, "settings", None)    # pywebview's settings mapping (not a dict subclass)
    if settings is not None and "ALLOW_DOWNLOADS" in settings:
        settings["ALLOW_DOWNLOADS"] = True             # report, scenario and chart downloads

    def watch() -> None:                               # Quit in the interface stops the server: close the window too
        thread.join()
        try:
            window.destroy()
        except Exception:  # the window may already be closed
            pass
    threading.Thread(target=watch, daemon=True).start()
    if start:
        webview.start(private_mode=False)              # keep the language, reading mode and theme between sessions
        server.shutdown()
        server.server_close()
    return window


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m geoworkosint.ui.window", description="GeoWork OSINT in its own window")
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args(argv)
    if not available():
        print("pywebview is not installed, so the interface opens in the browser instead "
              "(python -m pip install pywebview).", flush=True)
        return browser_main((["--port", str(args.port)] if args.port else []))
    server = serve(args.port)
    print(f"GeoWork OSINT interface in its own window ({server.url}, 127.0.0.1 only)", flush=True)
    open_window(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
