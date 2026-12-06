"""Event hashing, signing messages and case layout shared by writer and verifier."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .canonical import canonicalize

SCHEMA_TAG = "ledger.event/1"
GENESIS_PREV_HASH = "0" * 64
SIGNING_DOMAIN = b"geoworkosint/ledger-event/v1\x00"
ANCHOR_DOMAIN = "geoworkosint/checkpoint-anchor/v1"

#: Every event has exactly these top-level members.
EVENT_FIELDS = frozenset(
    {
        "schema", "seq", "event_id", "case_id", "type", "actor", "time_utc",
        "inputs", "outputs", "tool", "environment", "params", "justification",
        "prev_hash", "event_hash", "signature",
    }
)
EVENT_TYPES = frozenset(
    {
        "case.create", "key.create", "key.revoke", "ingest", "derive", "view",
        "tombstone", "config.change", "incident", "checkpoint", "anchor", "note",
        "transfer.out", "transfer.in", "transfer.abort", "object.export",
        "role.set", "backup.create", "backup.restore",
    }
)

HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX128 = re.compile(r"^[0-9a-f]{128}$")
KEY_ID = re.compile(r"^ed25519:([0-9a-f]{64})$")

# Case directory layout (relative to the case root).
LEDGER_DB = ("ledger", "ledger.sqlite")
LEDGER_JSONL = ("ledger", "ledger.jsonl")
VAULT_OBJECTS = ("vault", "objects", "sha256")
COPY_NOTICE = "COPY-NOTICE.json"


def object_relpath(sha256_hex: str) -> tuple[str, ...]:
    """Location of an object inside the case directory."""
    if not HEX64.match(sha256_hex):
        raise ValueError(f"not a SHA-256 hex digest: {sha256_hex!r}")
    return (*VAULT_OBJECTS, sha256_hex[:2], sha256_hex[2:4], sha256_hex)


def hashable_view(event: dict[str, Any]) -> dict[str, Any]:
    """The event without the fields that depend on its own hash."""
    return {k: v for k, v in event.items() if k not in ("event_hash", "signature")}


def compute_event_hash(event: dict[str, Any]) -> str:
    return hashlib.sha256(canonicalize(hashable_view(event))).hexdigest()


def signing_message(event_hash_hex: str) -> bytes:
    return SIGNING_DOMAIN + bytes.fromhex(event_hash_hex)


def key_id_for(public_key_hex: str) -> str:
    return f"ed25519:{public_key_hex}"


def public_key_from_key_id(key_id: str) -> str:
    m = KEY_ID.match(key_id)
    if not m:
        raise ValueError(f"malformed key id {key_id!r}")
    return m.group(1)


def verify_signature(public_key_hex: str, message: bytes, signature_hex: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        key.verify(bytes.fromhex(signature_hex), message)
        return True
    except (InvalidSignature, ValueError):
        return False


def anchor_message(case_id: str, tree_size: int, root_hex: str) -> bytes:
    """The bytes submitted for time-stamping when a checkpoint is anchored."""
    return canonicalize({"domain": ANCHOR_DOMAIN, "case_id": case_id, "tree_size": tree_size, "root": root_hex})


class StrictJSONError(ValueError):
    pass


def _reject_float(text: str) -> Any:
    raise StrictJSONError(f"floating-point number {text} is not allowed")


def _reject_constant(text: str) -> Any:
    raise StrictJSONError(f"non-standard constant {text} is not allowed")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise StrictJSONError(f"duplicate member {k!r}")
        out[k] = v
    return out


def strict_loads(text: str) -> Any:
    """Parse JSON, rejecting floats, NaN/Infinity and duplicate member names."""
    return json.loads(
        text,
        parse_float=_reject_float,
        parse_constant=_reject_constant,
        object_pairs_hook=_no_duplicates,
    )
