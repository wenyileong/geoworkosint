"""Opening a path given to the program when it starts (UI-19): from a file association, the folder menu,
or the command line (``--open PATH``).

The path is only looked at, never changed. A backup (a file that starts with the backup header) opens the
Restore dialog with it filled in; a case folder opens on the Case page and is checked; anything else is
reported as something the program cannot open. If the program is already running the path is handed to it.
"""

from __future__ import annotations

import threading
from pathlib import Path

BACKUP_SUFFIX = ".gwbackup"


def classify(path: str) -> dict:
    """What ``path`` is, for the interface: backup, case, folder, missing or unknown."""
    from ..backup import MAGIC
    from ..ledger import LedgerStore
    p = Path(path).expanduser()
    out = {"path": str(p)}
    try:
        if p.is_dir():
            store = LedgerStore(p)
            is_case = store.db_path.exists() or store.jsonl_path.exists() or (p / "ledger" / "server.json").exists()
            return {**out, "kind": "case" if is_case else "folder"}
        if p.is_file():
            with p.open("rb") as fh:
                return {**out, "kind": "backup" if fh.read(len(MAGIC)) == MAGIC else "unknown"}
    except OSError:
        pass
    return {**out, "kind": "missing"}


class Pending:
    """One path waiting for the interface to pick it up (it is taken once)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._item: dict | None = None

    def put(self, path: str) -> dict:
        item = classify(path)
        with self._lock:
            self._item = item
        return item

    def take(self) -> dict | None:
        with self._lock:
            item, self._item = self._item, None
        return item
