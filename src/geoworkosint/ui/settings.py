"""The interface's own settings (UI-17): kept in ``settings.json`` in the user's settings folder.

Browser storage belongs to one address, and the port can change between runs, so settings and the list of
recent cases kept there could vanish; and the program's own window and the browser did not share them. Here
they are one small file that only this module writes. Every value is checked against a fixed list, unknown
keys are refused, and a recent case may hold its path, title, user id and where its key is, never a passphrase
or a key. The file is replaced atomically and, on POSIX, readable by its owner only.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .paths import settings_dir

FILE_NAME = "settings.json"
IDLE_CHOICES = (15, 30, 60, 120)                  # minutes an unused case stays open
RECENT_MAX = 8
RECENT_FIELDS = {"path": 1000, "title": 300, "user": 200, "key_file": 1000, "keyring_id": 300}
DEFAULTS: dict = {"version": 1, "theme": "system", "locale": "", "mode": "plain", "start_folder": "", "idle_minutes": 60,
                  "update_check": False, "recent": [], "migrated": False}


class SettingsError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _text(field: str, limit: int):
    def check(v):
        if not isinstance(v, str) or len(v) > limit or any(c in v for c in "\x00\r\n"):
            raise SettingsError(field, f"{field} must be text of at most {limit} characters on one line")
        return v
    return check


def _choice(field: str, options: tuple):
    def check(v):
        if v not in options:
            raise SettingsError(field, f"{field} must be one of {', '.join(map(str, options))}")
        return v
    return check


def _bool(field: str):
    def check(v):
        if not isinstance(v, bool):
            raise SettingsError(field, f"{field} must be true or false")
        return v
    return check


def _recent(v):
    if not isinstance(v, list) or len(v) > RECENT_MAX:
        raise SettingsError("recent", f"recent must be a list of at most {RECENT_MAX} cases")
    out, seen = [], set()
    for item in v:
        if not isinstance(item, dict) or not item.get("path"):
            raise SettingsError("recent", "each recent case needs a path")
        extra = set(item) - set(RECENT_FIELDS)
        if extra:                                 # in particular, never a passphrase
            raise SettingsError("recent", f"a recent case may not hold {sorted(extra)[0]}")
        clean = {k: _text("recent." + k, n)(item[k]) for k, n in RECENT_FIELDS.items() if item.get(k) not in (None, "")}
        if clean["path"] not in seen:
            seen.add(clean["path"])
            out.append(clean)
    return out


CHECKS = {"theme": _choice("theme", ("system", "light", "dark")), "locale": _text("locale", 20),
          "mode": _choice("mode", ("plain", "technical")), "start_folder": _text("start_folder", 1000),
          "idle_minutes": _choice("idle_minutes", IDLE_CHOICES), "update_check": _bool("update_check"),
          "recent": _recent, "migrated": _bool("migrated")}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else settings_dir() / FILE_NAME
        self._lock = threading.Lock()

    def get(self) -> dict:
        """The settings, with defaults for anything missing; an unreadable or invalid file gives the defaults."""
        with self._lock:
            return self._read()

    def _read(self) -> dict:
        out = dict(DEFAULTS, recent=[])
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        if isinstance(stored, dict):
            for k, check in CHECKS.items():
                if k in stored:
                    try:
                        out[k] = check(stored[k])
                    except SettingsError:         # one bad value does not lose the others
                        pass
        return out

    def update(self, changes: dict) -> dict:
        """Check and apply ``changes`` (any of the known keys), write the file, and return the settings."""
        if not isinstance(changes, dict):
            raise SettingsError("settings", "send an object of settings")
        unknown = set(changes) - set(CHECKS)
        if unknown:
            raise SettingsError(sorted(unknown)[0], f"there is no setting called {sorted(unknown)[0]}")
        clean = {k: CHECKS[k](v) for k, v in changes.items()}
        with self._lock:
            cur = self._read()
            cur.update(clean)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            return cur
