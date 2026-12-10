"""No console window flashes up when the program starts another program (0.12).

Covers: T-UI-011
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "geoworkosint"


def test_every_subprocess_call_suppresses_console_windows():
    """Covers: T-UI-011"""
    missing = []
    for f in SRC.rglob("*.py"):
        if f.parts[-2:] == ("sim", "acoustic_e2e.py"):          # builds test material with ffmpeg; never run by the program
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("run", "Popen", "call", "check_output") \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                kw = {k.arg for k in node.keywords}
                star = [k for k in node.keywords if k.arg is None]
                if "creationflags" not in kw and not any(isinstance(k.value, ast.Name) and k.value.id in ("NO_WINDOW", "kwargs") for k in star):
                    missing.append(f"{f.relative_to(SRC)}:{node.lineno}")
    assert missing == []
