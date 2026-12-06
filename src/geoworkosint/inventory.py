"""Read-only inventory of a case: which files it holds and how each was used.

Nothing here writes to the case, so it works on read-only copies received from
someone else. The ledger is the source of truth; the vault is checked against it.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from geoworkosint_verifier.events import HEX64, LEDGER_DB, LEDGER_JSONL, VAULT_OBJECTS, object_relpath
from geoworkosint_verifier.verify import Report, load_jsonl, load_sqlite

CHUNK = 1 << 20


@dataclass
class Use:
    seq: int
    kind: str          # view, derive, export, tombstone
    actor: str
    time_utc: str
    detail: str = ""


@dataclass
class ObjectRecord:
    sha256: str
    status: str = "live"                     # live or tombstoned
    acquisitions: list[dict[str, Any]] = field(default_factory=list)
    parents: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    uses: list[Use] = field(default_factory=list)
    integrity: str = "not_checked"           # ok, altered, missing, removed, not_checked

    @property
    def first_seq(self) -> int:
        return self.acquisitions[0]["seq"] if self.acquisitions else -1

    @property
    def names(self) -> list[str]:
        return sorted({a["name"] for a in self.acquisitions if a.get("name")})


def load_events(case_dir: Path | str) -> list[dict[str, Any]]:
    """Events from the database (or the mirror if the database is absent), read-only."""
    case_dir = Path(case_dir)
    scratch = Report(str(case_dir))
    events = load_sqlite(case_dir.joinpath(*LEDGER_DB), scratch)
    if events is None:
        events = load_jsonl(case_dir.joinpath(*LEDGER_JSONL), scratch)
    return [e for e in (events or []) if e]


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def build_inventory(case_dir: Path | str, check_integrity: bool = True) -> dict[str, ObjectRecord]:
    case_dir = Path(case_dir)
    records: dict[str, ObjectRecord] = {}

    def rec(sha: str) -> ObjectRecord:
        return records.setdefault(sha, ObjectRecord(sha))

    for ev in load_events(case_dir):
        etype, actor, t = ev["type"], ev["actor"]["user_id"], ev["time_utc"]
        if etype in ("ingest", "derive"):
            for out in ev["outputs"]:
                r = rec(out["sha256"])
                r.status = "live"
                params = ev.get("params", {})
                r.acquisitions.append({
                    "seq": ev["seq"], "type": etype, "actor": actor, "time_utc": t, "role": out["role"],
                    "method": params.get("method", "derived"), "name": params.get("original_name", ""),
                    "source_url": params.get("source_url", ""),
                    "tool": (ev.get("tool") or {}).get("name", ""),
                })
                for parent in ev["inputs"]:
                    if parent["sha256"] not in r.parents:
                        r.parents.append(parent["sha256"])
                    p = rec(parent["sha256"])
                    if out["sha256"] not in p.children:
                        p.children.append(out["sha256"])
                    p.uses.append(Use(ev["seq"], "derive", actor, t, f"produced {out['sha256'][:12]}..."))
        elif etype == "view":
            for ref in ev["inputs"]:
                rec(ref["sha256"]).uses.append(Use(ev["seq"], "view", actor, t, str(ev["params"].get("purpose", ""))))
        elif etype == "object.export":
            for ref in ev["inputs"]:
                rec(ref["sha256"]).uses.append(
                    Use(ev["seq"], "export", actor, t, f"to case {ev['params']['destination_case_id']}" if "destination_case_id" in ev["params"]
                        else f"in an export bundle ({ev['params'].get('profile', '?')})"))
        elif etype == "tombstone":
            for ref in ev["inputs"]:
                r = rec(ref["sha256"])
                r.status = "tombstoned"
                r.uses.append(Use(ev["seq"], "tombstone", actor, t, ev["justification"]))

    from .vault import IntegrityError, Vault, VaultLocked
    vault = Vault(case_dir)
    for sha, r in records.items():
        path = case_dir.joinpath(*object_relpath(sha))
        if r.status == "tombstoned":
            r.integrity = "removed" if not path.exists() else "not_removed"
        elif not check_integrity:
            r.integrity = "not_checked"
        elif not path.is_file():
            r.integrity = "missing"
        elif vault.encrypted:
            try:
                vault.verify(sha)
                r.integrity = "ok"
            except VaultLocked:
                r.integrity = "encrypted"
            except IntegrityError:
                r.integrity = "altered"
        else:
            r.integrity = "ok" if _file_sha256(path) == sha else "altered"
    return records


def unlogged_objects(case_dir: Path | str) -> list[str]:
    """Objects present in the vault that no event accounts for."""
    case_dir = Path(case_dir)
    known = set(build_inventory(case_dir, check_integrity=False))
    root = case_dir.joinpath(*VAULT_OBJECTS)
    found = sorted(p.name for p in root.rglob("*") if p.is_file() and HEX64.match(p.name)) if root.is_dir() else []
    return [sha for sha in found if sha not in known]


def locate(case_dir: Path | str, path: Path | str) -> ObjectRecord | None:
    """Is this outside file (by content) held in the case? Returns its record or None."""
    sha = _file_sha256(Path(path))
    return build_inventory(case_dir, check_integrity=True).get(sha)


CSV_COLUMNS = ("sha256", "status", "integrity", "first_seq", "names", "methods", "roles", "parents", "children",
               "views", "derivations", "exports", "last_use_utc")


def to_rows(records: dict[str, ObjectRecord]) -> list[dict[str, Any]]:
    rows = []
    for r in sorted(records.values(), key=lambda x: (x.first_seq, x.sha256)):
        rows.append({
            "sha256": r.sha256,
            "status": r.status,
            "integrity": r.integrity,
            "first_seq": r.first_seq,
            "names": "; ".join(r.names),
            "methods": "; ".join(sorted({a["method"] for a in r.acquisitions})),
            "roles": "; ".join(sorted({a["role"] for a in r.acquisitions if a.get("role")})),
            "parents": "; ".join(r.parents),
            "children": "; ".join(r.children),
            "views": sum(u.kind == "view" for u in r.uses),
            "derivations": sum(u.kind == "derive" for u in r.uses),
            "exports": sum(u.kind == "export" for u in r.uses),
            "last_use_utc": max((u.time_utc for u in r.uses), default=""),
        })
    return rows


def write_csv(records: dict[str, ObjectRecord], out: Path | str) -> None:
    with Path(out).open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(to_rows(records))


def key_users(case_dir: Path | str) -> dict[str, dict[str, Any]]:
    """Each user's keys from the ledger: ``{user_id: {"display_name", "keys": {key_id: live}, "live"}}``."""
    from geoworkosint_verifier.events import key_id_for
    users: dict[str, dict[str, Any]] = {}
    owner: dict[str, str] = {}
    for ev in load_events(case_dir):
        p = ev.get("params") or {}
        if ev.get("type") in ("case.create", "key.create") and p.get("public_key"):
            kid = key_id_for(p["public_key"])
            u = users.setdefault(p["user_id"], {"display_name": p.get("display_name", ""), "keys": {}})
            u["keys"][kid] = True
            owner[kid] = p["user_id"]
        elif ev.get("type") == "key.revoke" and p.get("key_id") in owner:
            users[owner[p["key_id"]]]["keys"][p["key_id"]] = False
    for u in users.values():
        u["live"] = any(u["keys"].values())
    return users
