"""Discovery of external tools: where they are, which version, and the hash of the program used."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

#: Optional overrides, eg GWO_EXIFTOOL=C:\Tools\exiftool.exe
ENV_PREFIX = "GWO_"


@dataclass(frozen=True)
class ToolInfo:
    name: str
    path: str
    version: str
    binary_sha256: str

    def record(self, args: list[str]) -> dict:
        """The ``tool`` block stored in ledger events and extraction-run records."""
        return {"name": self.name, "version": self.version, "binary_sha256": self.binary_sha256, "args": list(args)}


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def locate(executable: str) -> str | None:
    override = os.environ.get(ENV_PREFIX + executable.upper().replace("-", "_"))
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    found = shutil.which(executable)
    return str(Path(found).resolve()) if found else None


@lru_cache(maxsize=None)
def discover(name: str, executable: str, version_args: tuple[str, ...]) -> ToolInfo | None:
    """Find a tool and read its version. Returns None if it is not installed."""
    path = locate(executable)
    if path is None:
        return None
    try:
        out = subprocess.run([path, *version_args], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (out.stdout or out.stderr).decode("utf-8", "replace").strip()
    version = _first_version_line(name, text)
    if not version:
        return None
    return ToolInfo(name, path, version[:64], _sha256_file(path))


def _first_version_line(name: str, text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    if name == "mediainfo":
        for ln in lines:
            if ln.lower().startswith("mediainfolib - v"):
                return ln.split("- v", 1)[1]
        return lines[-1]
    if name == "ffprobe":
        parts = lines[0].split()
        return parts[2] if len(parts) > 2 and parts[0] == "ffprobe" else lines[0]
    return lines[0]
