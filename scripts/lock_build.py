"""Regenerate requirements/build-windows.txt: every package the Windows program is built from, pinned with hashes.

The build installs with ``pip install --require-hashes --no-deps -r requirements/build-windows.txt``, so a
package that changed on the index after locking, or one not in the lock, stops the build (GOV-07). Run this
after changing a dependency in pyproject.toml or requirements/build-tools.in and commit the result; uv
(Apache-2.0 OR MIT, a development tool, not shipped) resolves for Windows and Python 3.12 from any platform.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTRAS = ["anchor", "extract", "geo", "geodata", "solar", "tracks", "encryption", "keystore", "dp", "window"]


def command() -> list[str]:
    cmd = ["uv", "pip", "compile", "pyproject.toml", "requirements/build-tools.in"]
    for e in EXTRAS:
        cmd += ["--extra", e]
    return cmd + ["--python-platform", "windows", "--python-version", "3.12", "--generate-hashes",
                  "--custom-compile-command", "python scripts/lock_build.py", "-o", "requirements/build-windows.txt"]


def main(argv: list[str] | None = None) -> int:
    upgrade = ["--upgrade"] if argv and "--upgrade" in argv else []
    return subprocess.call(command() + upgrade, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
