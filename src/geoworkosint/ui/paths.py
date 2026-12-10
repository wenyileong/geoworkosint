"""Where the interface keeps its own settings (not case data)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

SETTINGS_ENV = "GEOWORK_SETTINGS_DIR"       # overrides the folder (tests; portable use)


def settings_dir() -> Path:
    """%APPDATA% on Windows, ~/Library/Application Support on macOS, $XDG_CONFIG_HOME or ~/.config elsewhere,
    each with "GeoWork OSINT"; or the folder named by GEOWORK_SETTINGS_DIR."""
    if os.environ.get(SETTINGS_ENV):
        return Path(os.environ[SETTINGS_ENV])
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "GeoWork OSINT"
