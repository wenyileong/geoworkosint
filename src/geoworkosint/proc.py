"""Starting other programs without flashing console windows.

On Windows a console program started from a windowed one (the program's own window, 0.12) opens a console
window of its own unless it is told not to; ``NO_WINDOW`` is the keyword argument that tells it. Elsewhere it
is empty. Every ``subprocess`` call in the package passes it.
"""

from __future__ import annotations

import subprocess
import sys

NO_WINDOW: dict = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
