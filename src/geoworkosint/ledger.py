"""Append-only ledger store: SQLite as the primary record, JSON Lines as a mirror.

Writers are serialised by SQLite's write lock (``BEGIN IMMEDIATE``), so the
sequence number and the previous hash are read and the new event is written in
one transaction. The mirror is brought up to date from the database, also under
the write lock, so it always follows database order.

The triggers that block UPDATE and DELETE protect against accidents only:
anyone with file access can drop them. Tamper evidence comes from the hash
chain and signatures, which the standalone verifier checks.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import GENESIS_PREV_HASH, LEDGER_DB, LEDGER_JSONL, strict_loads

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY CHECK (seq >= 0),
    event_hash TEXT NOT NULL UNIQUE CHECK (length(event_hash) = 64),
    body       TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
"""

#: Builds a complete, signed event given (seq, prev_hash, store).
EventBuilder = Callable[[int, str, "LedgerStore"], dict[str, Any]]


class LedgerError(Exception):
    pass


class LedgerStore:
    def __init__(self, case_dir: Path | str) -> None:
        self.case_dir = Path(case_dir)
        self.db_path = self.case_dir.joinpath(*LEDGER_DB)
        self.jsonl_path = self.case_dir.joinpath(*LEDGER_JSONL)
        self._con: sqlite3.Connection | None = None

    # ------------------------------------------------------------- connection

    def connect(self, create: bool = False) -> None:
        if not create and not self.db_path.is_file():
            raise LedgerError(f"no ledger at {self.db_path}")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, isolation_level=None, timeout=30,
                              check_same_thread=False)   # one thread at a time; callers that share a case (the interface) lock it
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("PRAGMA synchronous=FULL")
        if create:
            con.executescript(_SCHEMA)
        self._con = con

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    @property
    def con(self) -> sqlite3.Connection:
        if self._con is None:
            raise LedgerError("ledger is not connected: the case has been closed (for example after a hand-off); open it again to continue")
        return self._con

    @contextmanager
    def _write_lock(self) -> Iterator[sqlite3.Connection]:
        con = self.con
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        else:
            con.execute("COMMIT")

    # ---------------------------------------------------------------- reading

    def head(self) -> tuple[int, str]:
        """(next sequence number, hash of the last event)."""
        row = self.con.execute("SELECT seq, event_hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return (0, GENESIS_PREV_HASH) if row is None else (row[0] + 1, row[1])

    def hashes(self, limit: int | None = None) -> list[str]:
        sql = "SELECT event_hash FROM events ORDER BY seq"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [r[0] for r in self.con.execute(sql)]

    def events(self) -> Iterator[dict[str, Any]]:
        for (body,) in self.con.execute("SELECT body FROM events ORDER BY seq"):
            yield strict_loads(body)

    def event(self, seq: int) -> dict[str, Any]:
        row = self.con.execute("SELECT body FROM events WHERE seq = ?", (seq,)).fetchone()
        if row is None:
            raise KeyError(seq)
        return strict_loads(row[0])

    # ---------------------------------------------------------------- writing

    def append(self, build: EventBuilder) -> dict[str, Any]:
        with self._write_lock() as con:
            row = con.execute("SELECT seq, event_hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
            seq, prev = (0, GENESIS_PREV_HASH) if row is None else (row[0] + 1, row[1])
            self._check_mirror_writable(seq)
            event = build(seq, prev, self)
            if event["seq"] != seq or event["prev_hash"] != prev:
                raise LedgerError("builder returned an event for the wrong position")
            body = canonicalize(event).decode("utf-8")
            con.execute("INSERT INTO events (seq, event_hash, body) VALUES (?, ?, ?)", (seq, event["event_hash"], body))
        self.sync_mirror()
        return event

    def load_from_mirror(self) -> int:
        """Fill an empty database from the JSON Lines mirror (used when a case is restored from a backup whose
        primary record was elsewhere). The caller verifies the mirror first; this refuses a non-empty database
        and checks that each line is its event's canonical form. Returns the number of events."""
        lines = _mirror_lines(self.jsonl_path)
        with self._write_lock() as con:
            if con.execute("SELECT COUNT(*) FROM events").fetchone()[0]:
                raise LedgerError("the database already holds events")
            for seq, body, event in lines:
                con.execute("INSERT INTO events (seq, event_hash, body) VALUES (?, ?, ?)", (seq, event["event_hash"], body))
        return len(lines)

    def _check_mirror_writable(self, next_seq: int) -> None:
        """Refuse to record anything while the mirror is damaged or ahead of the database."""
        count, partial = self._mirror_count()
        if partial:
            raise LedgerError("mirror ends with a partial line; run the verifier and repair manually")
        if count > next_seq:
            raise LedgerError("mirror is longer than the database")

    def _mirror_count(self) -> tuple[int, bool]:
        """(number of complete lines, whether a partial trailing line exists)."""
        if not self.jsonl_path.is_file():
            return 0, False
        data = self.jsonl_path.read_bytes()
        return data.count(b"\n"), bool(data) and not data.endswith(b"\n")

    def sync_mirror(self) -> int:
        """Append to the mirror every database event it lacks. Returns how many."""
        with self._write_lock() as con:
            count, partial = self._mirror_count()
            if partial:
                raise LedgerError("mirror ends with a partial line; run the verifier and repair manually")
            total = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            if count > total:
                raise LedgerError("mirror is longer than the database")
            rows = con.execute("SELECT seq, body FROM events WHERE seq >= ? ORDER BY seq", (count,)).fetchall()
            if not rows:
                return 0
            if rows[0][0] != count or len(rows) != total - count:
                raise LedgerError("database sequence numbers are not contiguous")
            with self.jsonl_path.open("ab") as fh:
                for _, body in rows:
                    fh.write(body.encode("utf-8") + b"\n")
                fh.flush()
                os.fsync(fh.fileno())
            return len(rows)


def _mirror_lines(path: Path) -> list[tuple[int, str, dict[str, Any]]]:
    """(seq, canonical body, event) for each line of a mirror, refusing lines out of order or not canonical."""
    out = []
    data = path.read_bytes() if path.is_file() else b""
    if data and not data.endswith(b"\n"):
        raise LedgerError("the mirror ends with a partial line")
    for i, raw in enumerate(data.split(b"\n")[:-1]):
        body = raw.decode("utf-8")
        event = strict_loads(body)
        if event.get("seq") != i or canonicalize(event).decode("utf-8") != body:
            raise LedgerError(f"mirror line {i + 1} is out of order or not in canonical form")
        out.append((i, body, event))
    return out
