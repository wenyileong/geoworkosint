"""Isolated execution of metadata extractors.

Every extractor runs as a separate operating-system process on a *working copy*
of the evidence in a fresh temporary folder, never on the vault object itself.
The isolation applied is recorded with every run, and is stated honestly:

* separate process, no shell, no standard input;
* a minimal environment whose HTTP(S) proxies point at a closed local port, so
  well-behaved tools cannot fetch anything (this is a deterrent, not a firewall);
* a time limit, and on POSIX systems CPU, memory and output-file limits;
* the working copy is hashed before and after, so a tool that modifies its input
  is detected and its output rejected.

Full network isolation (a firewall rule or container) is planned for the
hardening phase; the isolation string will then say so.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMEOUT_S = 120
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
BLACKHOLE_PROXY = "http://127.0.0.1:9"

if sys.platform == "win32":
    ISOLATION = "process+working_copy+timeout+env_scrub+proxy_blackhole"
else:
    ISOLATION = "process+working_copy+timeout+env_scrub+proxy_blackhole+rlimits"


@dataclass
class WorkerResult:
    outcome: str            # ok, error, timeout, integrity_failure
    returncode: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    isolation: str = ISOLATION


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_suffix(name: str) -> str:
    """A file extension that is safe to reuse for the working copy (tools sometimes rely on it)."""
    suffix = Path(name).suffix.lower()
    if 1 < len(suffix) <= 8 and suffix[1:].isalnum():
        return suffix
    return ".bin"


def scrubbed_env(workdir: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(workdir),
        "TMPDIR": str(workdir),
        "TEMP": str(workdir),
        "TMP": str(workdir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HTTP_PROXY": BLACKHOLE_PROXY,
        "HTTPS_PROXY": BLACKHOLE_PROXY,
        "http_proxy": BLACKHOLE_PROXY,
        "https_proxy": BLACKHOLE_PROXY,
        "ALL_PROXY": BLACKHOLE_PROXY,
        "NO_PROXY": "",
        "no_proxy": "",
    }
    for key in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PATHEXT", "COMSPEC", "PERL5LIB", "JAVA_HOME"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _posix_limits(timeout_s: int):  # pragma: no cover - runs in the child process
    def apply() -> None:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (timeout_s + 5, timeout_s + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (256 * 1024 * 1024, 256 * 1024 * 1024))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 * 1024 * 1024, 4 * 1024 * 1024 * 1024))
        except (ValueError, OSError):
            pass

    return apply


def run_isolated(argv_for: "callable", data: bytes, original_name: str,
                 timeout_s: int = DEFAULT_TIMEOUT_S, extra_files: dict[str, bytes] | None = None) -> WorkerResult:
    """Run ``argv_for(working_copy_path)`` on a working copy of ``data``.

    ``argv_for`` receives the working copy's path and returns the argument list. ``extra_files`` are
    written beside the working copy (for example a list of points to sample); only the working copy's
    hash is checked.
    """
    workdir = Path(tempfile.mkdtemp(prefix="gwo-extract-"))
    try:
        working = workdir / ("input" + safe_suffix(original_name))
        working.write_bytes(data)
        for name, content in (extra_files or {}).items():
            if "/" in name or "\\" in name or name.startswith(".") or name == working.name:
                raise ValueError(f"unsafe extra file name {name!r}")
            (workdir / name).write_bytes(content)
        before = hashlib.sha256(data).hexdigest()
        argv = [str(a) for a in argv_for(working)]
        start = time.monotonic()
        kwargs = dict(cwd=workdir, env=scrubbed_env(workdir), stdin=subprocess.DEVNULL,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s)
        if sys.platform != "win32":
            kwargs["preexec_fn"] = _posix_limits(timeout_s)
        else:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(argv, **kwargs)
        except subprocess.TimeoutExpired as exc:
            return WorkerResult("timeout", None, (exc.stdout or b"")[:MAX_OUTPUT_BYTES], exc.stderr or b"",
                                int((time.monotonic() - start) * 1000))
        except OSError as exc:
            return WorkerResult("error", None, b"", str(exc).encode("utf-8"), int((time.monotonic() - start) * 1000))
        duration = int((time.monotonic() - start) * 1000)
        if not working.is_file() or _sha256(working) != before:
            return WorkerResult("integrity_failure", proc.returncode, b"", b"tool modified or removed its input", duration)
        stdout = proc.stdout
        if len(stdout) > MAX_OUTPUT_BYTES:
            return WorkerResult("error", proc.returncode, b"", b"output exceeded the size limit", duration)
        outcome = "ok" if proc.returncode == 0 else "error"
        return WorkerResult(outcome, proc.returncode, stdout, proc.stderr[:1024 * 1024], duration)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
