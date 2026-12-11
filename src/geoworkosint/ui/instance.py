"""One running copy of the interface per user (UI-12).

The running program writes ``instance.json`` in the user's settings folder: its address, process id, a random
instance id and its session token. The file is created exclusively and, on POSIX, readable by its owner only;
on Windows the settings folder (%APPDATA%) is already private to the user. A second launch reads it, checks
that the program is still there (the process exists and ``/api/about`` answers with the same instance id), and
asks it to come forward (``POST /api/instance/focus`` with the session token, so nothing new is exposed: anyone
who can read the file could already read the token from the page). If the lock is stale (process gone, or not
answering for longer than ``STARTUP_GRACE_S`` after it was written) it is replaced.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .paths import settings_dir

LOCK_NAME = "instance.json"
STARTUP_GRACE_S = 30          # a lock this young whose process lives may belong to a program still starting
PING_TIMEOUT_S = 2.0

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # loopback only, never a proxy


def lock_path(base: Path | None = None) -> Path:
    return (base or settings_dir()) / LOCK_NAME


def pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform.startswith("win"):
        import ctypes
        k = ctypes.windll.kernel32                                          # type: ignore[attr-defined]
        h = k.OpenProcess(0x1000, False, pid)                               # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read(path: Path | None = None) -> dict | None:
    try:
        info = json.loads(lock_path().read_text(encoding="utf-8") if path is None else path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(info, dict) and all(isinstance(info.get(k), t) for k, t in
                                        (("port", int), ("pid", int), ("instance", str), ("token", str), ("since", (int, float))))
    return info if ok and 0 < info["port"] < 65536 else None


def answers(info: dict) -> bool:
    """Whether the program the lock names is serving and is that program (same instance id)."""
    port = info["port"]
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/about", headers={"Host": f"127.0.0.1:{port}"})
    try:
        with _opener.open(req, timeout=PING_TIMEOUT_S) as r:
            return json.loads(r.read()).get("instance") == info["instance"]
    except (OSError, ValueError, urllib.error.URLError):
        return False


def running(path: Path | None = None) -> dict | None:
    """The live program named by the lock, or None. Does not change the lock."""
    info = read(path or lock_path())
    if info is None or not pid_alive(info["pid"]):
        return None
    return info if answers(info) else None


def _stale(info: dict | None) -> bool:
    if info is None or not pid_alive(info["pid"]):
        return True
    if answers(info):
        return False
    return time.time() - float(info["since"]) > STARTUP_GRACE_S


def claim(server, mode: str, path: Path | None = None) -> bool:
    """Record ``server`` as the running program. False if another live program holds the lock."""
    path = path or lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"port": server.server_address[1], "pid": os.getpid(), "instance": server.instance_id,
                       "token": server.token, "mode": mode, "since": time.time()}).encode()
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not _stale(read(path)):
                return False
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return True
    return False


def release(server, path: Path | None = None) -> None:
    """Remove the lock if it is still this program's."""
    path = path or lock_path()
    info = read(path)
    if info and info["instance"] == server.instance_id:
        try:
            path.unlink()
        except OSError:
            pass


def hand_over(info: dict, open_path: str | None = None) -> dict | None:
    """Ask the running program to come forward, and to open ``open_path`` if given. Its answer, or None."""
    port = info["port"]
    body = json.dumps({"open": str(Path(open_path).expanduser().resolve())} if open_path else {}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/instance/focus", data=body, method="POST",
                                 headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json",
                                          "X-GeoWork-Token": info["token"]})
    try:
        with _opener.open(req, timeout=PING_TIMEOUT_S) as r:
            return json.loads(r.read())
    except (OSError, ValueError, urllib.error.URLError):
        return None


def focus_window(window) -> bool:
    """Bring a pywebview window forward (restore if minimised, show if hidden, briefly on top)."""
    if window is None:
        return False
    for step in ("restore", "show"):
        try:
            getattr(window, step)()
        except Exception:                                   # not every toolkit has every call
            pass
    try:
        window.on_top = True
        window.on_top = False
    except Exception:
        pass
    return True
