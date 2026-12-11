"""Entry point of the windowed program (GeoWork OSINT.exe): the interface in its own window, with no console.

This is what the Start-menu shortcut runs. Everything else (the verifier, the self-test, the browser
interface) stays with the console program GeoWorkOSINT.exe beside it. A windowed program has no standard
output, so the isolated parser workers, which report through theirs, are started through the console
program, without a console window (geoworkosint.proc.NO_WINDOW).
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

CONSOLE_EXE = "GeoWorkOSINT.exe" if sys.platform == "win32" else "GeoWorkOSINT"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for name in ("stdout", "stderr"):            # a windowed program has none; printing must not fail
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    here = Path(sys.executable).resolve().parent
    console = here / CONSOLE_EXE
    if getattr(sys, "frozen", False) and console.is_file():
        sys.executable = str(console)            # workers: [sys.executable, "-I", worker.py, ...] (see launcher.py)
    if argv[:1] == ["--probe"] and len(argv) in (2, 4):
        # For the build check: proves the windowed program starts and finds the console program, without a window;
        # with --open PATH (as a file association passes it) also what it would open.
        import geoworkosint
        lines = [geoworkosint.__version__, Path(sys.executable).name]
        if len(argv) == 4 and argv[2] == "--open":
            from geoworkosint.ui.opening import classify
            lines.append(classify(argv[3])["kind"])
        Path(argv[1]).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0
    from geoworkosint.ui.window import main as window_main
    return window_main([a for a in argv if a in ("--new-instance",)] + (["--open", argv[argv.index("--open") + 1]]
                       if "--open" in argv and argv.index("--open") + 1 < len(argv) else []))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
