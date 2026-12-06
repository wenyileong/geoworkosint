"""Entry point of the packaged application (GeoWorkOSINT.exe).

    GeoWorkOSINT                     open the interface in the default browser (as ``python -m geoworkosint.ui``)
    GeoWorkOSINT --window            open the interface in its own window (needs pywebview; falls back to the browser)
    GeoWorkOSINT verify PATH [...]   the standalone verifier (a case folder, or ``--bundle`` for an export bundle)
    GeoWorkOSINT demo FOLDER         build the synthetic exit-gate case and its bundle
    GeoWorkOSINT selftest            check the packaged program end to end, without opening a window
    GeoWorkOSINT version             print the version

Isolated workers. Parsers run in separate processes started as ``[sys.executable, "-I", WORKER.py, ...]``.
In the packaged program ``sys.executable`` is this program, so a call of that shape is recognised here and
the worker script (shipped inside the package, and only those) is run in the fresh process.
"""

from __future__ import annotations

import multiprocessing
import os
import runpy
import sys
from pathlib import Path


def _bundle_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1] / "src"))


def _run_worker(argv: list[str]) -> int | None:
    """If ``argv`` asks for a bundled worker script, run it and return its exit status."""
    if len(argv) < 3 or argv[1] != "-I" or not argv[2].endswith(".py"):
        return None
    script = Path(argv[2]).resolve()
    root = _bundle_root().resolve()
    allowed = {root / "geoworkosint" / "extract" / "pyworker.py", root / "geoworkosint" / "geodata" / "worker.py"}
    if script not in allowed:
        print(f"refused: {script} is not a worker of this program", file=sys.stderr)
        return 2
    sys.argv = [str(script), *argv[3:]]
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    status = _run_worker(argv)
    if status is not None:
        return status
    args = argv[1:]
    cmd = args[0] if args and not args[0].startswith("-") else "ui"
    rest = args[1:] if args and not args[0].startswith("-") else args
    if cmd == "version":
        import geoworkosint
        print(f"GeoWork OSINT {geoworkosint.__version__}")
        return 0
    if cmd == "verify":
        from geoworkosint_verifier.verify import main as verify_main
        return verify_main(rest)
    if cmd == "demo":
        from geoworkosint.report.demo import main as demo_main
        return demo_main(rest)
    if cmd == "selftest":
        from geoworkosint.ui.selftest import run
        return run(rest)
    if cmd == "ui":
        if "--window" in rest:
            from geoworkosint.ui.window import main as window_main
            return window_main([a for a in rest if a != "--window"])
        from geoworkosint.ui.server import main as ui_main
        return ui_main(rest)
    print(__doc__)
    return 2


if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
