"""The local interface server.

Binds to 127.0.0.1 only and serves the offline interface (``web/``) and a JSON API over ``ui.api``.
Protections for a local server that a browser can reach, as in the International Tax Network Lab:

* the ``Host`` header must name the loopback address and the bound port (blocks DNS rebinding);
* every POST needs the per-session token in the ``X-GeoWork-Token`` header. A custom header cannot be
  sent cross-origin without a CORS preflight, which this server never approves, so other websites
  cannot drive it;
* request bodies are capped; static paths cannot leave the ``web`` folder; responses carry a strict
  Content Security Policy (no remote scripts, styles, fonts or connections).

Run with ``python -m geoworkosint.ui`` (``--port``, ``--no-browser``).
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import socket
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from . import api, i18n

DEFAULT_PORT = 8767   # JAF Rule Bench uses 8765 and the Lab 8766, so the three can run side by side
PORT_ATTEMPTS = 20
MAX_BODY = 8 * 1024 * 1024
TOKEN_HEADER = "X-GeoWork-Token"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "connect-src 'self'; font-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'none'")

# A printable case report (0.14) is its own document: its styles are inline, no script runs in it, and only
# the interface itself may show it in a frame (to print it).
PRINT_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; "
             "frame-ancestors 'self'")
PRINT_TTL_S = 600
REAP_EVERY_S = 10.0                  # how often idle cases are looked for


class Printables:
    """Reports kept briefly, each at an unguessable address, so the interface can print them (UI-18)."""

    def __init__(self, ttl_s: float = PRINT_TTL_S, limit: int = 20):
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, bytes]] = {}
        self.ttl_s, self.limit = ttl_s, limit

    def put(self, html: str) -> str:
        import time
        key = secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            self._items = {k: v for k, v in self._items.items() if now - v[0] < self.ttl_s}
            while len(self._items) >= self.limit:
                self._items.pop(next(iter(self._items)))
            self._items[key] = (now, html.encode("utf-8"))
        return "api/print/" + key

    def get(self, key: str) -> bytes | None:
        import time
        with self._lock:
            item = self._items.get(key)
            if item is None or time.monotonic() - item[0] >= self.ttl_s:
                self._items.pop(key, None)
                return None
            return item[1]

#: Documented routes; a test calls every one. POST routes need the token header and a JSON body.
ROUTES: tuple[tuple[str, str, str], ...] = (
    ("GET", "/api/about", "version, phase, libraries, extraction tools found (with launchers)"),
    ("GET", "/api/locales", "available interface languages"),
    ("GET", "/api/locales/{tag}", "interface strings for a language, with fallback resolved"),
    ("GET", "/api/method_cards", "method cards in this checkout"),
    ("GET", "/api/method_cards/{name}", "one method card (Markdown)"),
    ("GET", "/api/jobs/{job_id}", "a background job: state, progress, result"),
    ("GET", "/api/basemaps", "offline basemaps opened in this session"),
    ("GET", "/api/basemaps/{id}/style.json", "a MapLibre style whose sources are on this computer only"),
    ("GET", "/api/basemaps/{id}/tiles/{z}/{x}/{y}", "one MBTiles tile (204 when absent)"),
    ("GET", "/api/basemaps/{id}/archive", "a PMTiles archive, by HTTP range"),
    ("GET", "/api/media/{id}/frames/{n}", "one frame of an open image or video as PNG (the page blurs it until revealed)"),
    ("POST", "/api/geodesic/inverse", "distance and azimuths between two points {lat1, lon1, lat2, lon2}"),
    ("POST", "/api/geodesic/direct", "the point reached along an azimuth {lat, lon, azimuth, distance}"),
    ("POST", "/api/scenarios/generate", "a synthetic geometry scenario and its fitted likelihood {seed, params}"),
    ("POST", "/api/scenarios/open", "re-open a downloaded scenario file {file}"),
    ("POST", "/api/calibration", "calibrate M1 over many scenarios in the background {params, runs, first_seed}; 202"),
    ("POST", "/api/jobs/{job_id}/cancel", "cancel a background job"),
    ("POST", "/api/cases/inspect", "verify a case folder and list its objects, claims and claims map, read-only {path}"),
    ("POST", "/api/cases/report", "write the case report (Markdown and HTML) for preview, read-only {path}"),
    ("POST", "/api/geodata/preview", "read a reference layer file and show what an import would record {path, meta}"),
    ("POST", "/api/basemaps/open", "open an MBTiles or PMTiles file on this computer as a basemap {path}"),
    ("POST", "/api/media/open", "open an image or video on this computer for measuring, read-only {path}"),
    ("POST", "/api/media/measure", "the observation one measured item gives {lens, item}"),
    ("POST", "/api/media/file", "the measurement file of a frame, for download {id, frame, lens, items}"),
    ("POST", "/api/audio/view", "waveform, spectrogram and proposed onsets of an open file {id, start_s, end_s}"),
    ("POST", "/api/audio/event", "the observation one marked sound event gives {item}"),
    ("POST", "/api/audio/file", "the event file of a recording, for download {id, items}"),
    ("POST", "/api/audio/sync", "the clock offset between two open recordings by cross-correlation {id_a, id_b, max_lag_s, start_s, end_s}"),
    ("POST", "/api/session/open", "open a case for work with the user's own key {path, key: {file, user_id, passphrase} | {keyring_id}, vault_passphrase}"),
    ("POST", "/api/session/close", "close a case opened for work {session}"),
    ("POST", "/api/session/state", "the open case: who is working, their roles, objects and claims {session}"),
    ("POST", "/api/session/{action}", "record in the open case, checked against the user's roles: note, checkpoint, runs, claim.create, "
                                      "claim.submit, claim.withdraw, review, review.respond, finalise, export {session, ...}"),
    ("POST", "/api/cases/restore", "restore a backup into a new folder and verify it {backup, dest, passphrase, vault_passphrase}"),
    ("POST", "/api/native/pick", "show the operating system's file or folder dialog, in the program's own window only {kind: open|open_many|folder|save}"),
    ("POST", "/api/session/measurements", "record the items measured on an open picture, or on a frame of an open video (the frame is stored in the case first), in the open case {session, id, frame, lens, items}"),
    ("GET", "/api/print/{key}", "a case report written in the last ten minutes, as a printable page (its own policy: styles only)"),
    ("GET", "/api/pending", "a path given when the program was started or launched again, taken once (needs the token)"),
    ("GET", "/api/settings", "the interface's settings and recent cases (no secrets)"),
    ("POST", "/api/settings", "change settings {theme, locale, mode, start_folder, idle_minutes, update_check, recent}"),
    ("POST", "/api/updates/check", "ask GitHub for the latest published release (opt-in; never downloads)"),
    ("POST", "/api/open_link", "open one of this project's release pages in the system browser"),
    ("POST", "/api/instance/focus", "bring this program forward for a second launch (single instance)"),
    ("POST", "/api/quit", "stop the server"),
)


def find_port(start: int = DEFAULT_PORT, attempts: int = PORT_ATTEMPTS) -> int:
    for port in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port: int):
        super().__init__(("127.0.0.1", port), Handler)
        self.token = secrets.token_urlsafe(32)
        self.instance_id = secrets.token_hex(8)    # names this running program in the single-instance lock
        self.jobs = api.Jobs()
        self.web = i18n.web_dir()
        self.basemaps = api.Basemaps()
        self.media = api.Media()
        from .settings import Settings
        self.settings = Settings()
        self.cases = api.CaseSessions(idle_s=self.settings.get()["idle_minutes"] * 60)
        self.printables = Printables()
        from .opening import Pending
        self.pending = Pending()                   # a path given at start, or by a second launch (UI-19)
        self.window = None                 # set by ui.window when the interface runs in its own window
        self._stop_reaper = threading.Event()
        threading.Thread(target=self._reaper, name="case-reaper", daemon=True).start()

    def _reaper(self) -> None:
        """Close cases left unused past their limit, without waiting for the next request (0.13)."""
        while not self._stop_reaper.wait(REAP_EVERY_S):
            try:
                self.cases.reap()
            except Exception:              # never let the sweep stop the program
                pass

    def server_close(self) -> None:
        self._stop_reaper.set()
        self.cases.close_all()            # releases each open case's ledger and drops the keys from memory
        super().server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/"

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A browser that closes the connection early is ordinary; anything else is still printed."""
        import sys
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    protocol_version = "HTTP/1.1"
    server_version = "geoworkosint"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet: the console shows only the address
        pass

    # ------------------------------------------------------------------ helpers
    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None, csp: str = CSP) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, exc: api.ApiError) -> None:
        self._json(exc.status, exc.as_dict())

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(421, b"wrong host", "text/plain")
        path = urlparse(self.path).path
        try:
            if path.startswith("/api/basemaps/") and path.count("/") >= 4:
                return self._basemap(path)
            parts = [unquote(p) for p in path.split("/") if p]
            if len(parts) == 3 and parts[:2] == ["api", "print"]:
                page = self.server.printables.get(parts[2])
                if page is None:
                    raise api.ApiError("not_found", "this printable report has expired; write the report again", status=404)
                return self._send(200, page, "text/html; charset=utf-8", csp=PRINT_CSP)
            if len(parts) == 5 and parts[:2] == ["api", "media"] and parts[3] == "frames" and parts[4].isdigit():
                return self._send(200, self.server.media.frame(parts[2], int(parts[4])), "image/png")
            if path.startswith("/api/"):
                return self._json(200, self._get_api(path[5:]))
            return self._static(path)
        except api.ApiError as exc:
            return self._error(exc)
        except Exception:
            traceback.print_exc()
            return self._json(500, {"error": "internal", "message": "internal error"})

    do_HEAD = do_GET

    def _printable(self, report: dict) -> dict:
        report["print_url"] = self.server.printables.put(report["html"])
        return report

    def _get_api(self, route: str) -> Any:
        parts = [unquote(p) for p in route.split("/") if p]
        if parts == ["settings"]:                # names case folders and users: the page's token is needed
            if not secrets.compare_digest(self.headers.get(TOKEN_HEADER, ""), self.server.token):
                raise api.ApiError("token", "missing or wrong session token", status=403)
            return {**self.server.settings.get(), "file": str(self.server.settings.path)}
        if parts == ["pending"]:                 # taken once; names a path: the page's token is needed
            if not secrets.compare_digest(self.headers.get(TOKEN_HEADER, ""), self.server.token):
                raise api.ApiError("token", "missing or wrong session token", status=403)
            return {"open": self.server.pending.take()}
        if parts == ["about"]:
            return {**api.about(), "instance": self.server.instance_id}
        if parts == ["locales"]:
            return api.locales()
        if len(parts) == 2 and parts[0] == "locales":
            return api.locale(parts[1])
        if parts == ["method_cards"]:
            return api.method_cards()
        if len(parts) == 2 and parts[0] == "method_cards":
            return api.method_card(parts[1])
        if len(parts) == 2 and parts[0] == "jobs":
            return self.server.jobs.get(parts[1])
        if parts == ["basemaps"]:
            return self.server.basemaps.list()
        raise api.ApiError("not_found", "no such route", 404)

    def _basemap(self, path: str) -> None:
        parts = [unquote(p) for p in path.split("/") if p][2:]
        arch = self.server.basemaps.get(parts[0])
        rest = parts[1:]
        if rest == ["style.json"]:
            return self._json(200, self.server.basemaps.style(parts[0], "http://" + self.headers.get("Host", "")))
        if len(rest) == 4 and rest[0] == "tiles" and all(p.isdigit() for p in rest[1:]):
            got = arch.tile(*(int(p) for p in rest[1:]))
            if got is None:
                return self._send(204, b"", "application/octet-stream")
            return self._send(200, got[0], got[1].pop("Content-Type"), got[1])
        if rest == ["archive"] and arch.kind == "pmtiles":
            size, rng = arch.size, self.headers.get("Range", "")
            extra = {"Accept-Ranges": "bytes"}
            if not rng:
                return self._send(200, arch.read_range(0, size - 1), "application/octet-stream", extra)
            try:
                unit, spec = rng.split("=", 1)
                a, b = spec.split(",")[0].strip().split("-")
                start, end = (int(a), min(int(b), size - 1)) if a else (max(0, size - int(b)), size - 1)
                if unit.strip() != "bytes" or start > end or start >= size:
                    raise ValueError
            except ValueError:
                return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
            return self._send(206, arch.read_range(start, end), "application/octet-stream", extra)
        raise api.ApiError("not_found", "no such route", 404)

    def _static(self, path: str) -> None:
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        root = self.server.web.resolve()
        target = (root / unquote(name)).resolve()
        if root not in target.parents or not target.is_file() or target.name.startswith("."):
            return self._send(404, b"not found", "text/plain")
        data = target.read_bytes()
        if target.name == "index.html":
            data = data.replace(b"__SESSION_TOKEN__", self.server.token.encode())
            data = data.replace(b"__NATIVE_WINDOW__", b"1" if self.server.window is not None else b"0")
        ctype = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json",
                 ".html": "text/html", ".png": "image/png"}.get(target.suffix, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        if ctype.startswith("text/") or ctype in ("application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    # ------------------------------------------------------------------ POST
    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(421, b"wrong host", "text/plain")
        if not secrets.compare_digest(self.headers.get(TOKEN_HEADER, ""), self.server.token):
            return self._json(403, {"error": "token", "message": "missing or wrong session token"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self._json(413, {"error": "too_large", "message": "request body too large"})
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "json", "message": "body must be a JSON object"})
        parts = [unquote(p) for p in urlparse(self.path).path.split("/") if p]
        try:
            status, value = self._post_api(parts[1:] if parts[:1] == ["api"] else ["?"], body)
            return self._json(status, value)
        except api.ApiError as exc:
            return self._error(exc)
        except Exception:
            traceback.print_exc()
            return self._json(500, {"error": "internal", "message": "internal error"})

    def _post_api(self, parts: list[str], body: dict) -> tuple[int, Any]:
        jobs = self.server.jobs
        table = {
            ("geodesic", "inverse"): lambda: api.geodesic_inverse(body),
            ("geodesic", "direct"): lambda: api.geodesic_direct(body),
            ("scenarios", "generate"): lambda: api.scenario_generate(body),
            ("scenarios", "open"): lambda: api.scenario_open(body),
            ("cases", "inspect"): lambda: api.case_inspect(body),
            ("cases", "restore"): lambda: api.case_restore(body),
            ("native", "pick"): lambda: api.native_pick({"directory": self.server.settings.get()["start_folder"], **body}, self.server.window),
            ("cases", "report"): lambda: self._printable(api.case_report(body)),
            ("geodata", "preview"): lambda: api.geodata_preview(body),
            ("basemaps", "open"): lambda: self.server.basemaps.open(body),
            ("media", "open"): lambda: self.server.media.open(body),
            ("media", "measure"): lambda: api.media_measure(body),
            ("media", "file"): lambda: api.media_file(body, self.server.media),
            ("audio", "view"): lambda: api.audio_view(body, self.server.media),
            ("audio", "event"): lambda: api.audio_event(body),
            ("audio", "file"): lambda: api.audio_file(body, self.server.media),
            ("audio", "sync"): lambda: api.audio_sync(body, self.server.media),
            ("session", "open"): lambda: self.server.cases.open(body),
            ("session", "close"): lambda: self.server.cases.close(body),
            ("session", "state"): lambda: self.server.cases.state(body),
            ("session", "measurements"): lambda: self.server.cases.record_measurements(body, self.server.media),
        }
        key = tuple(parts)
        if key in table:
            return 200, table[key]()
        if len(parts) == 2 and parts[0] == "session":
            out = self.server.cases.act(parts[1], body)
            if parts[1] == "report" and isinstance(out.get("result"), dict):
                self._printable(out["result"])
            return 200, out
        if parts == ["calibration"]:
            return 202, api.calibration_job(body, jobs)
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "cancel":
            return 200, jobs.cancel(parts[1])
        if parts == ["settings"]:
            from .settings import SettingsError
            try:
                cur = self.server.settings.update(body)
            except SettingsError as exc:
                raise api.ApiError("field_invalid", str(exc), field=exc.field) from None
            if "idle_minutes" in body:          # only a change to it moves the limit
                self.server.cases.idle_s = cur["idle_minutes"] * 60
            return 200, {**cur, "file": str(self.server.settings.path)}
        if parts == ["updates", "check"]:        # only on request, or at start when the setting is on (UI-20)
            from .. import __version__
            from . import updates
            return 200, updates.check(__version__)
        if parts == ["open_link"]:               # the system browser, for a release page only
            from . import updates
            link = str(body.get("url") or "")
            if not link.startswith(updates.RELEASE_PAGES) or any(c in link for c in " \"'<>"):
                raise api.ApiError("link_refused", "only this project's release pages are opened")
            webbrowser.open(link)
            return 200, {"opened": True}
        if parts == ["instance", "focus"]:
            from . import instance
            if isinstance(body.get("open"), str) and body["open"]:
                self.server.pending.put(body["open"])
                if self.server.window is not None:      # the window's page picks it up now
                    from .window import run_command
                    run_command(self.server.window, "pending")
            if instance.focus_window(self.server.window):
                return 200, {"focused": "window"}
            return 200, {"focused": "browser", "url": self.server.url}
        if parts == ["quit"]:
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return 200, {"stopping": True}
        raise api.ApiError("not_found", "no such route", 404)


def serve(port: int | None = None) -> AppServer:
    """A server on ``port`` (or the first free port from ``DEFAULT_PORT``), not yet serving."""
    return AppServer(port if port is not None else find_port())


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m geoworkosint.ui", description="GeoWork OSINT local interface")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--new-instance", action="store_true", help="start even if the program is already running")
    ap.add_argument("--open", metavar="PATH", help="a case folder or a .gwbackup file to open")
    args = ap.parse_args(argv)
    from . import instance
    if not args.new_instance and handed_over(instance, open_browser=not args.no_browser, open_path=args.open):
        return 0
    server = serve(args.port)
    if args.open:
        server.pending.put(args.open)
    held = False if args.new_instance else instance.claim(server, "browser")
    print(f"GeoWork OSINT interface: {server.url}  (Ctrl+C or Quit to stop; listening on 127.0.0.1 only)", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(server.url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if held:
            instance.release(server)
        server.server_close()
    return 0


def handed_over(instance, open_browser: bool = True, open_path: str | None = None) -> bool:
    """If the program is already running for this user, bring it forward (handing it ``open_path``, if any)
    and return True."""
    info = instance.running()
    if info is None:
        return False
    answer = instance.hand_over(info, open_path)
    if answer is None:
        return False
    if answer.get("focused") == "browser" and open_browser:
        webbrowser.open(answer.get("url") or f"http://127.0.0.1:{info['port']}/")
    print(f"GeoWork OSINT is already running ({'its window was brought forward' if answer.get('focused') == 'window' else 'opened in the browser'}).", flush=True)
    return True


if __name__ == "__main__":
    raise SystemExit(main())
