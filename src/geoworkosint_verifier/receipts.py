"""Receipts from a transparency log (LEDGER-11): checking that a statement (a checkpoint's anchor message)
was entered in a log, using only the standard library and ``cryptography``.

A receipt names the log (its Ed25519 key id), the entry's index, the SHA-256 of the statement, and the log's
signed tree head at registration (tree size, root, time), with an RFC 9162 inclusion proof of the entry in
that tree. The concepts follow SCITT (RFC 9943: a signed statement entered in a transparency log, a receipt
proving inclusion); the encoding is JSON, not SCITT's COSE, so this is not a SCITT receipt on the wire.
"""

from __future__ import annotations

import hashlib
from typing import Any

from .canonical import canonicalize
from .events import HEX64, verify_signature
from .merkle import verify_inclusion

RECEIPT_FORMAT = "geoworkosint/transparency-receipt/v1"
STH_DOMAIN = "geoworkosint/transparency-tree-head/v1"


def tree_head_message(log_id: str, tree_size: int, root_hex: str, time_utc: str) -> bytes:
    return canonicalize({"domain": STH_DOMAIN, "log_id": log_id, "tree_size": tree_size, "root": root_hex, "time_utc": time_utc})


def check_receipt(receipt: Any, statement: bytes, trusted_logs: dict[str, str] | None) -> tuple[str, str]:
    """('ok' | 'unchecked' | 'bad', reason). ``trusted_logs`` maps log ids (``ed25519:<hex>``) to public keys."""
    if not isinstance(receipt, dict) or receipt.get("format") != RECEIPT_FORMAT:
        return "bad", "not a transparency receipt"
    try:
        log_id, index, size = receipt["log_id"], receipt["leaf_index"], receipt["tree_size"]
        root, proof, time_utc, sig = receipt["root"], receipt["proof"], receipt["time_utc"], receipt["signature"]
        if not (isinstance(index, int) and isinstance(size, int) and 0 <= index < size and HEX64.match(root)):
            return "bad", "malformed receipt"
        leaf = hashlib.sha256(statement).digest()
        if receipt.get("statement_sha256") != leaf.hex():
            return "bad", "the receipt is for a different statement"
        if not verify_inclusion(index, size, leaf, [bytes.fromhex(p) for p in proof], bytes.fromhex(root)):
            return "bad", "the inclusion proof does not verify"
    except (KeyError, TypeError, ValueError):
        return "bad", "malformed receipt"
    if not trusted_logs or log_id not in trusted_logs:
        return "unchecked", f"log {log_id[:24]}... is not among the trusted logs given, so its signature was not checked"
    if not verify_signature(trusted_logs[log_id], tree_head_message(log_id, size, root, time_utc), sig):
        return "bad", "the log's signature on its tree head does not verify"
    return "ok", ""
