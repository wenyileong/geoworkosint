"""Discovery of external tools: where they are, which version, and the hash of the program used.

Package managers on Windows often put a small launcher on the PATH in place of the real program:
Chocolatey installs shimgen shims in ``%ChocolateyInstall%\\bin`` and Scoop installs shims with a
``<name>.shim`` text file beside them. Hashing the launcher would record the same hash for every program
it fronts and say nothing about the program that actually read the evidence. ``resolve_launcher`` follows
such a launcher to its target (and any symbolic link to its file), the target is the program run, and
the launcher is recorded beside it. A launcher that cannot be followed is recorded as unresolved, so the
record never claims more than is known.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from ..proc import NO_WINDOW

#: Optional overrides, eg GWO_EXIFTOOL=C:\Tools\exiftool.exe
ENV_PREFIX = "GWO_"


#: Kinds of launcher that ``resolve_launcher`` recognises.
LAUNCHER_KINDS = ("chocolatey_shim", "scoop_shim")


@dataclass(frozen=True)
class Launcher:
    """A launcher found on the PATH in front of the real program."""

    kind: str
    path: str
    sha256: str
    resolved: bool

    def record(self) -> dict:
        return {"kind": self.kind, "sha256": self.sha256, "resolved": self.resolved}


@dataclass(frozen=True)
class ToolInfo:
    name: str
    path: str
    version: str
    binary_sha256: str
    launcher: Launcher | None = None

    def record(self, args: list[str]) -> dict:
        """The ``tool`` block stored in ledger events and extraction-run records."""
        out = {"name": self.name, "version": self.version, "binary_sha256": self.binary_sha256, "args": list(args)}
        if self.launcher is not None:
            out["launcher"] = self.launcher.record()
        return out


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


# ---------------------------------------------------------------- launchers
_TARGET_RE = re.compile(r"^\s*target\s*[:=]\s*(.+?)\s*$", re.IGNORECASE)
_SCOOP_RE = re.compile(r"^\s*path\s*=\s*(.+?)\s*$", re.IGNORECASE)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value.strip()


def _chocolatey_roots() -> list[Path]:
    roots = []
    env = os.environ.get("ChocolateyInstall") or os.environ.get("CHOCOLATEYINSTALL")
    if env:
        roots.append(Path(env))
    roots.append(Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "chocolatey")
    return roots


def _is_chocolatey_shim(path: Path) -> bool:
    """A file in the ``bin`` folder of a Chocolatey installation."""
    folder = path.parent
    for root in _chocolatey_roots():
        try:
            if folder.resolve() == (root / "bin").resolve():
                return True
        except OSError:
            continue
    # A Chocolatey installation elsewhere: a ``bin`` folder beside ``lib`` and ``choco.exe``.
    return folder.name.lower() == "bin" and (folder.parent / "lib").is_dir() and (
        (folder.parent / "choco.exe").is_file() or (folder.parent / "bin" / "choco.exe").is_file())


def parse_shimgen_help(text: str, shim: Path) -> Path | None:
    """The target named in a shimgen shim's ``--shimgen-help`` output, if any."""
    for line in text.splitlines():
        m = _TARGET_RE.match(line)
        if m:
            raw = _unquote(m.group(1))
            if not raw:
                continue
            target = Path(raw)
            if not target.is_absolute():
                target = shim.parent / target
            return target
    return None


def parse_scoop_shim(text: str, shim: Path) -> Path | None:
    for line in text.splitlines():
        m = _SCOOP_RE.match(line)
        if m:
            raw = _unquote(m.group(1))
            if raw:
                target = Path(raw)
                return target if target.is_absolute() else shim.parent / target
    return None


def _usable_target(target: Path | None, launcher: Path) -> Path | None:
    if target is None:
        return None
    try:
        target = target.resolve()
    except OSError:
        return None
    if not target.is_file() or target == launcher.resolve():
        return None
    return target


def resolve_launcher(path: str, *, timeout: float = 15) -> tuple[str, Launcher | None]:
    """The program behind ``path`` and the launcher in front of it, if there is one.

    Symbolic links are followed by ``locate`` already. A shimgen shim is asked for its target with
    ``--shimgen-help``, which prints its help and exits without starting the target; a Scoop shim's
    target is read from the text file beside it. The target found is never itself followed again, so a
    chain of launchers cannot loop.
    """
    p = Path(path)
    scoop = p.with_suffix(".shim")
    if scoop.is_file():
        try:
            text = scoop.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        target = _usable_target(parse_scoop_shim(text, p), p)
        return _launcher_result(p, target, "scoop_shim")
    if _is_chocolatey_shim(p):
        try:
            out = subprocess.run([str(p), "--shimgen-help"], capture_output=True, timeout=timeout,
                                 stdin=subprocess.DEVNULL, **NO_WINDOW)
            text = (out.stdout or b"").decode("utf-8", "replace") + "\n" + (out.stderr or b"").decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        target = _usable_target(parse_shimgen_help(text, p), p)
        return _launcher_result(p, target, "chocolatey_shim")
    return str(p), None


def _launcher_result(launcher: Path, target: Path | None, kind: str) -> tuple[str, Launcher]:
    digest = _sha256_file(str(launcher))
    if target is None:
        return str(launcher), Launcher(kind, str(launcher), digest, False)
    return str(target), Launcher(kind, str(launcher), digest, True)


@lru_cache(maxsize=None)
def discover(name: str, executable: str, version_args: tuple[str, ...]) -> ToolInfo | None:
    """Find a tool and read its version. Returns None if it is not installed."""
    found = locate(executable)
    if found is None:
        return None
    path, launcher = resolve_launcher(found)
    try:
        out = subprocess.run([path, *version_args], capture_output=True, timeout=30, stdin=subprocess.DEVNULL, **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (out.stdout or out.stderr).decode("utf-8", "replace").strip()
    version = _first_version_line(name, text)
    if not version:
        return None
    return ToolInfo(name, path, version[:64], _sha256_file(path), launcher)


def _first_version_line(name: str, text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    if name == "mediainfo":
        for ln in lines:
            if ln.lower().startswith("mediainfolib - v"):
                return ln.split("- v", 1)[1]
        return lines[-1]
    if name in ("ffprobe", "ffmpeg"):
        parts = lines[0].split()
        return parts[2] if len(parts) > 2 and parts[0] == name else lines[0]
    return lines[0]
