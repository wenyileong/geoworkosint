"""A transparency log for checkpoints (LEDGER-11, server mode): an independent, append-only record that a
case's ledger reached a given state, returning receipts the standalone verifier checks.

The log keeps the SHA-256 of each statement registered (a case's checkpoint anchor message: case id, tree
size, root) as an RFC 9162 Merkle tree in SQLite, and signs a tree head with its own Ed25519 key for every
receipt. A case registers a checkpoint through :class:`TransparencyProvider` (local log) or
:class:`HTTPTransparencyProvider` (a log served by ``python -m geoworkosint.transparency serve``); the receipt
is recorded as an ``anchor`` event, and the verifier checks it against the log keys it is told to trust
(``--log-key``). It gives no time-stamp authority's attestation: its value is that the log is kept by
someone other than the case's investigators (for example a unit's records office), so a case cannot later be
rewritten to differ from what was registered without the log's own signed history showing it.

Concepts follow SCITT (RFC 9943); the encoding is JSON (``geoworkosint_verifier.receipts``), not COSE.
"""

from __future__ import annotations

import hashlib
from contextlib import closing
import json
import sqlite3
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from geoworkosint_verifier.merkle import inclusion_proof, tree_hash
from geoworkosint_verifier.receipts import RECEIPT_FORMAT, tree_head_message

from .anchor import AnchorError
from .keys import Signer

MAX_STATEMENT = 4096


class TransparencyLog:
    def __init__(self, path: Path | str, signer: Signer) -> None:
        self.path = Path(path)
        self.signer = signer
        self.log_id = signer.key_id
        self.public_key_hex = signer.public_key_hex
        self._lock = threading.Lock()
        with closing(self._db()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS entries (idx INTEGER PRIMARY KEY, leaf TEXT NOT NULL, time_utc TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            row = db.execute("SELECT v FROM meta WHERE k = 'log_id'").fetchone()
            if row is None:
                db.execute("INSERT INTO meta VALUES ('log_id', ?)", (self.log_id,))
            elif row[0] != self.log_id:
                raise ValueError("this log file belongs to another log key")

    def _db(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        return con

    def _leaves(self, db, size: int | None = None) -> list[bytes]:
        if size is None:
            rows = db.execute("SELECT leaf FROM entries ORDER BY idx")
        else:
            rows = db.execute("SELECT leaf FROM entries ORDER BY idx LIMIT ?", (int(size),))
        return [bytes.fromhex(r[0]) for r in rows]

    def register(self, statement: bytes) -> dict[str, Any]:
        """Enter a statement and return its receipt."""
        if not statement or len(statement) > MAX_STATEMENT:
            raise ValueError("a statement is 1 to 4096 bytes")
        leaf = hashlib.sha256(statement).hexdigest()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with self._lock, closing(self._db()) as db:
            db.execute("BEGIN IMMEDIATE")
            idx = db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            db.execute("INSERT INTO entries VALUES (?, ?, ?)", (idx, leaf, now))
            db.execute("COMMIT")
            leaves = self._leaves(db, idx + 1)
        return self._receipt(idx, leaves, now)

    def _receipt(self, idx: int, leaves: list[bytes], time_utc: str) -> dict[str, Any]:
        size = len(leaves)
        root = tree_hash(leaves).hex()
        sig = self.signer.sign(tree_head_message(self.log_id, size, root, time_utc))
        return {"format": RECEIPT_FORMAT, "log_id": self.log_id, "leaf_index": idx, "statement_sha256": leaves[idx].hex(),
                "tree_size": size, "root": root, "proof": [p.hex() for p in inclusion_proof(idx, leaves)],
                "time_utc": time_utc, "signature": sig}

    def tree_head(self) -> dict[str, Any]:
        with closing(self._db()) as db:
            leaves = self._leaves(db)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        root = tree_hash(leaves).hex()
        return {"log_id": self.log_id, "tree_size": len(leaves), "root": root, "time_utc": now,
                "signature": self.signer.sign(tree_head_message(self.log_id, len(leaves), root, now))}

    def size(self) -> int:
        with closing(self._db()) as db:
            return db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]


class TransparencyProvider:
    """Registers checkpoints in a log this process holds (``Case.anchor(TransparencyProvider(log))``)."""

    def __init__(self, log: TransparencyLog) -> None:
        self.log = log
        self.name = f"transparency:{log.log_id}"

    def timestamp(self, data: bytes) -> bytes:
        return json.dumps(self.log.register(data), sort_keys=True).encode("utf-8")


class HTTPTransparencyProvider:
    """Registers checkpoints with a log served over HTTP, and checks the receipt before recording it."""

    def __init__(self, url: str, log_public_key_hex: str, timeout: float = 30.0) -> None:
        from geoworkosint_verifier.events import key_id_for
        if not url.startswith(("https://", "http://")):
            raise ValueError("the transparency log's URL must be http(s)")
        self.url = url.rstrip("/")
        self.log_key = log_public_key_hex
        self.log_id = key_id_for(log_public_key_hex)
        self.name = f"transparency:{self.log_id}"
        self.timeout = timeout

    def timestamp(self, data: bytes) -> bytes:
        import urllib.request
        from geoworkosint_verifier.receipts import check_receipt
        req = urllib.request.Request(self.url + "/register", data=json.dumps({"statement_hex": data.hex()}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            # The URL was checked to be http or https in __init__, so this cannot open file: or other schemes (bandit B310).
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # nosec B310
                raw = resp.read(1 << 20)
        except OSError as exc:
            raise AnchorError(f"the transparency log could not be reached: {exc}") from None
        receipt = json.loads(raw)
        outcome, why = check_receipt(receipt, data, {self.log_id: self.log_key})
        if outcome != "ok":
            raise AnchorError(f"the log returned an invalid receipt: {why}")
        return json.dumps(receipt, sort_keys=True).encode("utf-8")


def serve(log: TransparencyLog, host: str = "127.0.0.1", port: int = 8780) -> ThreadingHTTPServer:
    """A minimal HTTP front for a log: POST /register {"statement_hex"}; GET /tree-head; GET /key."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj, sort_keys=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/tree-head":
                return self._json(200, log.tree_head())
            if self.path == "/key":
                return self._json(200, {"log_id": log.log_id, "public_key": log.public_key_hex})
            return self._json(404, {"error": "not_found"})

        def do_POST(self):
            if self.path != "/register":
                return self._json(404, {"error": "not_found"})
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 2 * MAX_STATEMENT + 64:
                return self._json(413, {"error": "too_large"})
            try:
                statement = bytes.fromhex(json.loads(self.rfile.read(n))["statement_hex"])
                return self._json(200, log.register(statement))
            except (ValueError, KeyError, TypeError) as exc:
                return self._json(400, {"error": "bad_request", "message": str(exc)[:200]})

    return ThreadingHTTPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import getpass
    ap = argparse.ArgumentParser(prog="python -m geoworkosint.transparency", description="Serve a transparency log")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--db", required=True)
    s.add_argument("--key", required=True, help="the log's Ed25519 key file (PEM, passphrase-protected)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8780)
    args = ap.parse_args(argv)
    signer = Signer.load(args.key, getpass.getpass("Log key passphrase: "), "transparency-log")
    log = TransparencyLog(args.db, signer)
    srv = serve(log, args.host, args.port)
    print(f"transparency log {log.log_id} on http://{args.host}:{srv.server_address[1]}/ ({log.size()} entries)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
