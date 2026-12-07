"""Server mode (PLAT-04): a case's ledger held in PostgreSQL, shared by several investigators' machines.

The case folder (vault and the JSON Lines mirror) lives on shared storage; the ledger's primary record is a
PostgreSQL table, written under a per-case advisory lock so that sequence numbers and previous hashes are
read and the event is written, committed and mirrored as one step, whichever machine is writing. The mirror
lets the standalone verifier check the case without database access; ``ledger/server.json`` in the case
folder says where the primary record is (the connection string is taken from an environment variable it
names, never stored in the folder).

The driver is ``pg8000`` (BSD-3-Clause, pure Python; optional extra ``server``). Triggers refuse UPDATE and
DELETE on the table; as with SQLite they guard against accidents, and tamper evidence comes from the chain,
the signatures and, in server mode, receipts from a transparency log (``geoworkosint.transparency``). Grant
the application's database role INSERT and SELECT only.
"""

from __future__ import annotations

import json
import os
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import GENESIS_PREV_HASH, LEDGER_JSONL, strict_loads

from .ledger import EventBuilder, LedgerError

SERVER_FILE = "server.json"
FORMAT = "geoworkosint/ledger-server/v1"
TABLE = "geowork_events"
_DDL = [
    f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        case_id    TEXT NOT NULL,
        seq        BIGINT NOT NULL CHECK (seq >= 0),
        event_hash CHAR(64) NOT NULL,
        body       TEXT NOT NULL,
        PRIMARY KEY (case_id, seq),
        UNIQUE (case_id, event_hash))""",
    """CREATE OR REPLACE FUNCTION geowork_append_only() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'ledger is append-only'; END; $$ LANGUAGE plpgsql""",
    f"DROP TRIGGER IF EXISTS geowork_no_update ON {TABLE}",
    f"CREATE TRIGGER geowork_no_update BEFORE UPDATE OR DELETE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION geowork_append_only()",
]


def server_settings(case_dir: Path | str) -> dict | None:
    p = Path(case_dir) / "ledger" / SERVER_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def _connect(dsn: str):
    """``postgresql://user:password@host:port/database`` to a pg8000 connection."""
    from urllib.parse import unquote, urlparse
    try:
        import pg8000.native
    except ImportError as exc:  # optional extra
        raise LedgerError("server mode needs the pg8000 package (python -m pip install pg8000)") from exc
    u = urlparse(dsn)
    if u.scheme not in ("postgresql", "postgres"):
        raise LedgerError("the connection string must start postgresql://")
    return pg8000.native.Connection(user=unquote(u.username or "postgres"), password=unquote(u.password) if u.password else None,
                                    host=u.hostname or "127.0.0.1", port=u.port or 5432, database=(u.path or "/postgres").lstrip("/"),
                                    ssl_context=True if "sslmode=require" in (u.query or "") else None)


class PostgresLedgerStore:
    """The same interface as :class:`geoworkosint.ledger.LedgerStore`, with PostgreSQL as primary record."""

    def __init__(self, case_dir: Path | str, dsn: str | None = None) -> None:
        self.case_dir = Path(case_dir)
        self.jsonl_path = self.case_dir.joinpath(*LEDGER_JSONL)
        self.db_path = self.case_dir / "ledger" / SERVER_FILE        # its presence marks a ledger, as for SQLite
        self.settings = server_settings(case_dir)
        self._dsn = dsn
        self._con = None
        self.case_id: str | None = (self.settings or {}).get("case_id")

    # ------------------------------------------------------------- set-up
    @classmethod
    def initialise(cls, case_dir: Path | str, case_id: str, dsn_env: str) -> "PostgresLedgerStore":
        dsn = os.environ.get(dsn_env)
        if not dsn:
            raise LedgerError(f"set the environment variable {dsn_env} to the database's connection string")
        p = Path(case_dir) / "ledger" / SERVER_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            raise LedgerError("this case already has a server ledger")
        p.write_text(json.dumps({"format": FORMAT, "backend": "postgresql", "dsn_env": dsn_env, "table": TABLE, "case_id": case_id},
                                indent=1, sort_keys=True) + "\n", encoding="utf-8")
        store = cls(case_dir, dsn)
        store.connect(create=True)
        return store

    def connect(self, create: bool = False) -> None:
        if self.settings is None:
            raise LedgerError(f"no server ledger at {self.db_path}")
        dsn = self._dsn or os.environ.get(self.settings["dsn_env"])
        if not dsn:
            raise LedgerError(f"set the environment variable {self.settings['dsn_env']} to the database's connection string")
        self._con = _connect(dsn)
        if create:
            for stmt in _DDL:
                self._con.run(stmt)

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    @property
    def con(self):
        if self._con is None:
            raise LedgerError("ledger is not connected: the case has been closed; open it again to continue")
        return self._con

    def _lock_key(self) -> int:
        return zlib.crc32(self.case_id.encode("utf-8")) - 2 ** 31

    # ------------------------------------------------------------- reading
    def head(self) -> tuple[int, str]:
        row = self.con.run("SELECT seq, event_hash FROM geowork_events WHERE case_id = :c ORDER BY seq DESC LIMIT 1", c=self.case_id)
        return (0, GENESIS_PREV_HASH) if not row else (row[0][0] + 1, row[0][1])

    def hashes(self, limit: int | None = None) -> list[str]:
        sql = "SELECT event_hash FROM geowork_events WHERE case_id = :c ORDER BY seq"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [r[0] for r in self.con.run(sql, c=self.case_id)]

    def events(self) -> Iterator[dict[str, Any]]:
        for (body,) in self.con.run("SELECT body FROM geowork_events WHERE case_id = :c ORDER BY seq", c=self.case_id):
            yield strict_loads(body)

    def event(self, seq: int) -> dict[str, Any]:
        row = self.con.run("SELECT body FROM geowork_events WHERE case_id = :c AND seq = :s", c=self.case_id, s=seq)
        if not row:
            raise KeyError(seq)
        return strict_loads(row[0][0])

    # ------------------------------------------------------------- writing
    def append(self, build: EventBuilder) -> dict[str, Any]:
        con = self.con
        con.run("SELECT pg_advisory_lock(:k)", k=self._lock_key())
        try:
            con.run("START TRANSACTION")
            try:
                row = con.run("SELECT seq, event_hash FROM geowork_events WHERE case_id = :c ORDER BY seq DESC LIMIT 1", c=self.case_id)
                seq, prev = (0, GENESIS_PREV_HASH) if not row else (row[0][0] + 1, row[0][1])
                event = build(seq, prev, self)
                if event["seq"] != seq or event["prev_hash"] != prev:
                    raise LedgerError("builder returned an event for the wrong position")
                if self.case_id is None or event["case_id"] != self.case_id:
                    raise LedgerError("the event belongs to another case")
                con.run("INSERT INTO geowork_events (case_id, seq, event_hash, body) VALUES (:c, :s, :h, :b)",
                        c=self.case_id, s=seq, h=event["event_hash"], b=canonicalize(event).decode("utf-8"))
                con.run("COMMIT")
            except BaseException:
                con.run("ROLLBACK")
                raise
            self.sync_mirror()
        finally:
            con.run("SELECT pg_advisory_unlock(:k)", k=self._lock_key())
        return event

    def load_from_mirror(self) -> int:
        """Put this case's mirror into a database that holds nothing for the case (restoring a server-mode
        case after the database lost it). Refuses if the database still holds any of the case's events."""
        from .ledger import _mirror_lines
        lines = _mirror_lines(self.jsonl_path)
        con = self.con
        con.run("SELECT pg_advisory_lock(:k)", k=self._lock_key())
        try:
            con.run("START TRANSACTION")
            try:
                if con.run("SELECT COUNT(*) FROM geowork_events WHERE case_id = :c", c=self.case_id)[0][0]:
                    raise LedgerError("the database still holds this case; restore it as a standalone copy instead")
                for seq, body, event in lines:
                    if event["case_id"] != self.case_id:
                        raise LedgerError("the mirror belongs to another case")
                    con.run("INSERT INTO geowork_events (case_id, seq, event_hash, body) VALUES (:c, :s, :h, :b)",
                            c=self.case_id, s=seq, h=event["event_hash"], b=body)
                con.run("COMMIT")
            except BaseException:
                con.run("ROLLBACK")
                raise
        finally:
            con.run("SELECT pg_advisory_unlock(:k)", k=self._lock_key())
        return len(lines)

    def sync_mirror(self) -> int:
        """Append to the shared mirror every event it lacks (called under the case's lock)."""
        count = self.jsonl_path.read_bytes().count(b"\n") if self.jsonl_path.is_file() else 0
        rows = self.con.run("SELECT seq, body FROM geowork_events WHERE case_id = :c AND seq >= :n ORDER BY seq", c=self.case_id, n=count)
        if not rows:
            return 0
        if rows[0][0] != count:
            raise LedgerError("the mirror and the database disagree on where the ledger ends")
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with self.jsonl_path.open("ab") as fh:
            for _, body in rows:
                fh.write(body.encode("utf-8") + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        return len(rows)


def open_store(case_dir: Path | str):
    """The ledger store of a case folder: PostgreSQL in server mode, SQLite otherwise."""
    from .ledger import LedgerStore
    return PostgresLedgerStore(case_dir) if server_settings(case_dir) else LedgerStore(case_dir)
