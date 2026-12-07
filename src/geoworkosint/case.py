"""A case: evidence vault plus signed, hash-chained audit ledger.

Every change of state goes through :meth:`Case._append`, which builds the
event, validates it against the ledger-event schema, hashes it canonically,
signs it and writes it in one database transaction.
"""

from __future__ import annotations

import base64
import platform
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from geoworkosint_verifier.events import (
    COPY_NOTICE,
    SCHEMA_TAG,
    anchor_message,
    compute_event_hash,
    key_id_for,
    signing_message,
)
from geoworkosint_verifier.merkle import tree_hash
from geoworkosint_verifier.roles import RoleBook
from geoworkosint_verifier.verify import FAIL, Report, verify_case

from . import __version__, schemas
from .anchor import AnchorError, AnchorProvider
from .keys import Signer
from .ledger import LedgerError, LedgerStore
from .vault import IntegrityError, StoredObject, Vault, release, setup_encryption, unlock, vault_decryptor


KEPT_ROLES = frozenset({"claim", "review", "report"})   # never tombstoned (P9, EXPORT-05)


class CaseError(Exception):
    pass


class CaseIntegrityError(CaseError):
    """The case failed verification and was not opened for writing."""

    def __init__(self, report: Report) -> None:
        self.report = report
        fails = [f for f in report.findings if f.level == FAIL]
        super().__init__(f"case failed verification ({len(fails)} failure(s)); first: {fails[0].code}: {fails[0].message}")


def new_event_id() -> str:
    return "ev_" + uuid.uuid4().hex


def utc_now() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def environment() -> dict[str, Any]:
    return {
        "app_version": __version__,
        "python": platform.python_version(),
        "os": platform.platform(terse=True)[:128] or "unknown",
        "lockfile_sha256": None,
    }


class Case:
    def __init__(self, case_dir: Path, signer: Signer, store: LedgerStore, case_id: str) -> None:
        self.case_dir = case_dir
        self.signer = signer
        self.store = store
        self.vault = Vault(case_dir)
        self.case_id = case_id
        self._book: RoleBook | None = None
        self._key_user: dict[str, str] = {}

    # ------------------------------------------------------------ lifecycle

    @classmethod
    def create(cls, case_dir: Path | str, title: str, signer: Signer, display_name: str,
               justification: str = "Case opened", vault_passphrase: str | None = None,
               server_dsn_env: str | None = None) -> "Case":
        """Open a new case. With ``vault_passphrase`` its vault is encrypted at rest (VAULT-07); with
        ``server_dsn_env`` its ledger is held in PostgreSQL, reached through the connection string in that
        environment variable (server mode, PLAT-04)."""
        case_dir = Path(case_dir)
        store = LedgerStore(case_dir)
        if store.db_path.exists() or store.jsonl_path.exists() or (case_dir / "ledger" / "server.json").exists():
            raise CaseError(f"{case_dir} already contains a ledger")
        case_id = "case_" + uuid.uuid4().hex
        if vault_passphrase is not None:
            setup_encryption(case_dir, vault_passphrase)
        try:
            if server_dsn_env is not None:
                from .server_store import PostgresLedgerStore
                store = PostgresLedgerStore.initialise(case_dir, case_id, server_dsn_env)
            else:
                store.connect(create=True)
        except BaseException:
            if vault_passphrase is not None:
                release(case_dir)
            raise
        case = cls(case_dir, signer, store, case_id)
        case._vault_hold = vault_passphrase is not None
        case.vault.initialise()
        case._append(
            "case.create",
            params={"title": title, "public_key": signer.public_key_hex, "user_id": signer.user_id,
                    "display_name": display_name},
            justification=justification,
        )
        if vault_passphrase is not None:
            st = case.vault.settings
            case.change_config("vault_encryption", None, {"scheme": st["scheme"], "recipient": st["recipient"]},
                               "Vault encrypted at rest from the start (age X25519; key held encrypted with a passphrase)")
        return case

    @classmethod
    def open(cls, case_dir: Path | str, signer: Signer, allow_damaged: bool = False,
             _allow_handed_off: bool = False, vault_passphrase: str | None = None) -> "Case":
        """Open a case for writing after verifying it.

        A case that fails verification is refused unless ``allow_damaged`` is
        set, in which case an incident recording the failures is appended
        before anything else. An encrypted vault is unlocked with ``vault_passphrase`` (or must already be
        unlocked in this process), and its contents are verified with the key.
        """
        case_dir = Path(case_dir)
        if (case_dir / COPY_NOTICE).exists():
            raise CaseError(f"{case_dir} is a read-only copy; open the live case instead")
        held = False
        if vault_passphrase is not None:
            unlock(case_dir, vault_passphrase)
            held = True
        try:
            report = verify_case(case_dir, decrypt=vault_decryptor(case_dir))
            from .server_store import open_store
            store = open_store(case_dir)
            store.connect()
            if hasattr(store, "settings") and report.outcome != FAIL:
                from geoworkosint_verifier.verify import load_jsonl
                mirror = load_jsonl(store.jsonl_path, Report(str(case_dir))) or []
                if [e.get("event_hash") for e in mirror] != store.hashes():
                    store.close()
                    raise CaseError("the database ledger and the shared mirror disagree; run the verifier and investigate")
            try:
                genesis = store.event(0)
            except KeyError:
                store.close()
                raise CaseError("ledger is empty")
            case = cls(case_dir, signer, store, genesis["case_id"])
            state = case._state()
            if state["custody_state"] == "handed_off" and not _allow_handed_off:
                store.close()
                raise CaseError(
                    f"custody of this case was handed off (transfer {state['pending_transfer']}); it is now read-only here. "
                    "If the transfer never arrived, use Case.abort_transfer."
                )
            keys = state["keys"]
            entry = keys.get(signer.key_id)
            if entry is None or entry["revoked_at"] is not None:
                store.close()
                raise PermissionError("this signing key is not an active key of the case")
            if entry["user_id"] != signer.user_id:
                store.close()
                raise PermissionError(f"this key belongs to {entry['user_id']}, not {signer.user_id}")
            if report.outcome == FAIL:
                if not allow_damaged:
                    store.close()
                    raise CaseIntegrityError(report)
                fails = [f"{f.code}@{f.seq}" for f in report.findings if f.level == FAIL]
                case.record_incident("integrity_failure", "Opened despite verification failures: " + ", ".join(fails)[:3900])
            case._vault_hold = held
            return case
        except BaseException:
            if held:
                release(case_dir)
            raise

    def close(self) -> None:
        self.store.close()
        if getattr(self, "_vault_hold", False):     # forget the vault's key once no open case needs it
            self._vault_hold = False
            release(self.case_dir)

    def __enter__(self) -> "Case":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _state(self) -> dict[str, Any]:
        from geoworkosint_verifier.verify import Report as _Report, verify_events

        return verify_events(list(self.store.events()), _Report(str(self.case_dir)))

    def _roles(self) -> RoleBook:
        """Everyone's roles, replayed from the ledger once and then kept up to date as events are added."""
        if self._book is None:
            book, key_user = RoleBook(), {}
            for ev in self.store.events():
                book.apply(ev)
                if ev["type"] in ("case.create", "key.create"):
                    key_user[key_id_for(ev["params"]["public_key"])] = ev["params"]["user_id"]
            self._book, self._key_user = book, key_user
        return self._book

    def roles_of(self, user_id: str) -> list[str]:
        return sorted(self._roles().of(user_id))

    def _key_registry(self) -> dict[str, dict[str, Any]]:
        return self._state()["keys"]

    @classmethod
    def abort_transfer(cls, case_dir: Path | str, signer: Signer, reason: str) -> dict[str, Any]:
        """Return a handed-off case to active use when the transfer did not complete.

        Use only if the destination copy was never opened for writing; otherwise the
        two copies would diverge (which the verifier's ledger comparison detects).
        """
        case = cls.open(case_dir, signer, _allow_handed_off=True)
        try:
            state = case._state()
            if state["custody_state"] != "handed_off":
                raise CaseError("no handoff is pending")
            return case._append("transfer.abort", params={"transfer_id": state["pending_transfer"]},
                                justification=reason)
        finally:
            case.close()

    # ------------------------------------------------------------- writing

    def require(self, etype: str, *, params: dict[str, Any] | None = None, inputs: list[dict[str, str]] | None = None) -> None:
        """Raise PermissionError if this case's signer may not record ``etype`` (with these params and inputs).

        Operations that write files or copy data before recording what they did call this first, so that a
        refusal comes before anything has left the case."""
        why = self._roles().denied({"type": etype, "params": params or {}, "inputs": inputs or [],
                                    "actor": {"user_id": self.signer.user_id, "key_id": self.signer.key_id}}, self._key_user)
        if why:
            raise PermissionError(why)

    def _append(self, etype: str, *, params: dict[str, Any] | None = None,
                inputs: list[dict[str, str]] | None = None, outputs: list[dict[str, str]] | None = None,
                tool: dict[str, Any] | None = None, justification: str = "",
                event_id: str | None = None) -> dict[str, Any]:
        signer = self.signer
        event_id = event_id or new_event_id()
        if etype != "case.create":
            self.require(etype, params=params, inputs=inputs)

        def build(seq: int, prev_hash: str, store: LedgerStore) -> dict[str, Any]:
            event: dict[str, Any] = {
                "schema": SCHEMA_TAG,
                "seq": seq,
                "event_id": event_id,
                "case_id": self.case_id,
                "type": etype,
                "actor": {"user_id": signer.user_id, "key_id": signer.key_id},
                "time_utc": utc_now(),
                "inputs": inputs or [],
                "outputs": outputs or [],
                "tool": tool,
                "environment": environment(),
                "params": _resolve(params, seq, store),
                "justification": justification,
                "prev_hash": prev_hash,
            }
            event["event_hash"] = compute_event_hash(event)
            event["signature"] = signer.sign(signing_message(event["event_hash"]))
            schemas.validate("ledger-event", event)
            return event

        event = self.store.append(build)
        if self._book is not None:
            self._book.apply(event)
            if etype in ("case.create", "key.create"):
                self._key_user[key_id_for(event["params"]["public_key"])] = event["params"]["user_id"]
        return event

    # ------------------------------------------------------------ key management

    def add_key(self, public_key_hex: str, user_id: str, display_name: str, justification: str,
                roles: list[str] | None = None) -> dict[str, Any]:
        """Introduce a person's key. ``roles`` (see ``geoworkosint_verifier.roles``) default to investigator
        and reviewer for a new person; a further key for someone already in the case keeps their roles."""
        params: dict[str, Any] = {"public_key": public_key_hex, "user_id": user_id, "display_name": display_name}
        if roles is not None:
            params["roles"] = list(roles)
        return self._append("key.create", params=params, justification=justification)

    def rotate_key(self, new_signer: Signer, justification: str) -> dict[str, Any]:
        """Replace this person's signing key: introduce the new key, revoke the old one (superseded) with the
        new key, and continue with the new key. Returns the revocation event."""
        if new_signer.user_id != self.signer.user_id:
            raise CaseError("a rotated key must belong to the same person")
        from .inventory import key_users
        old = self.signer
        name = key_users(self.case_dir).get(old.user_id, {}).get("display_name") or old.user_id
        self.add_key(new_signer.public_key_hex, old.user_id, name, justification)
        self.signer = new_signer
        return self.revoke_key(old.key_id, "superseded", justification)

    def set_roles(self, user_id: str, roles: list[str], justification: str) -> dict[str, Any]:
        """Change a person's roles (case lead only). The case always keeps at least one case lead."""
        trial = RoleBook()
        trial.roles = dict(self._roles().roles)
        why = trial.apply({"type": "role.set", "params": {"user_id": user_id, "roles": list(roles)}})
        if why:
            raise CaseError(why)
        return self._append("role.set", params={"user_id": user_id, "roles": list(roles)}, justification=justification)

    def revoke_key(self, key_id: str, reason: str, justification: str) -> dict[str, Any]:
        return self._append("key.revoke", params={"key_id": key_id, "reason": reason}, justification=justification)

    # -------------------------------------------------------------- evidence

    def ingest(self, path: Path | str, method: str = "local_import", source_url: str | None = None,
               justification: str = "", tool: dict[str, Any] | None = None,
               original_name: str | None = None) -> dict[str, Any]:
        path = Path(path)
        stored = self.vault.put_file(path)
        params: dict[str, Any] = {"method": method, "original_name": original_name or path.name,
                                  "size_bytes": stored.size_bytes, "sha3_256": stored.sha3_256}
        if source_url is not None:
            params["source_url"] = source_url
        with self._undo_if_unlogged(stored):
            return self._append("ingest", params=params, outputs=[{"sha256": stored.sha256, "role": "original"}],
                                justification=justification, tool=tool)

    def derive(self, parents: list[str], data: bytes, tool: dict[str, Any], role: str,
               justification: str = "") -> dict[str, Any]:
        for sha in parents:
            self._verified(sha, "derive")
        stored = self.vault.put_bytes(data)
        with self._undo_if_unlogged(stored):
            return self._append("derive", inputs=[{"sha256": s, "role": "parent"} for s in parents],
                                outputs=[{"sha256": stored.sha256, "role": role}], tool=tool,
                                justification=justification)

    def derive_many(self, parents: list[str], outputs: list[tuple[bytes, str]], tool: dict[str, Any],
                    params: dict[str, Any] | None = None, justification: str = "",
                    event_id: str | None = None) -> dict[str, Any]:
        """Record one transformation that produces several objects (eg raw output plus a record)."""
        for sha in parents:
            self._verified(sha, "derive")
        stored = [self.vault.put_bytes(data) for data, _ in outputs]
        try:
            return self._append(
                "derive",
                inputs=[{"sha256": s, "role": "parent"} for s in parents],
                outputs=[{"sha256": st.sha256, "role": role} for st, (_, role) in zip(stored, outputs)],
                tool=tool, params=params, justification=justification, event_id=event_id,
            )
        except BaseException:
            for st in stored:
                if not st.already_present and self.vault.exists(st.sha256):
                    self.vault.remove(st.sha256)
            raise

    @contextmanager
    def _undo_if_unlogged(self, stored: StoredObject) -> Iterator[None]:
        """Remove a newly stored object if its acquisition could not be logged,
        so the vault never holds an object the ledger does not account for."""
        try:
            yield
        except BaseException:
            if not stored.already_present and self.vault.exists(stored.sha256):
                self.vault.remove(stored.sha256)
            raise

    def read_for_analysis(self, sha256: str, purpose: str) -> bytes:
        """Return an object's bytes after verifying its hash, and log the access."""
        data = self._verified(sha256, "read")
        self._append("view", inputs=[{"sha256": sha256, "role": "viewed"}], params={"purpose": purpose})
        return data

    def _verified(self, sha256: str, action: str) -> bytes:
        status = self.object_status(sha256)
        if status != "live":
            raise CaseError(f"{action} refused: object {sha256} is {status}")
        try:
            return self.vault.read_verified(sha256)
        except IntegrityError as exc:
            self.record_incident("integrity_failure", f"{action} refused: {exc}")
            raise

    def object_status(self, sha256: str) -> str:
        """'live', 'tombstoned' or 'unknown', according to the ledger (not the vault)."""
        status = "unknown"
        for ev in self.store.events():
            if ev["type"] in ("ingest", "derive") and any(o["sha256"] == sha256 for o in ev["outputs"]):
                status = "live"
            elif ev["type"] == "tombstone" and any(i["sha256"] == sha256 for i in ev["inputs"]):
                status = "tombstoned"
        return status

    def tombstone(self, sha256: str, justification: str, authorised_by: str) -> dict[str, Any]:
        """Record the removal of an object, then remove it. The hash stays in the ledger."""
        status = self.object_status(sha256)
        if status != "live":
            raise CaseError(f"object {sha256} is {status}, so it cannot be tombstoned")
        roles = {o.get("role") for ev in self.store.events() if ev["type"] == "derive"
                 for o in ev["outputs"] if o["sha256"] == sha256}
        if roles & KEPT_ROLES:
            raise CaseError(f"a {sorted(roles & KEPT_ROLES)[0]} is part of the reasoning record and is kept: withdraw a claim "
                            "instead of removing it, so that set-aside reasoning stays disclosable")
        event = self._append("tombstone", inputs=[{"sha256": sha256, "role": "removed"}],
                             params={"authorised_by": authorised_by}, justification=justification)
        self.vault.remove(sha256)
        return event

    # ------------------------------------------------------------ records

    def change_config(self, key: str, old_value: Any, new_value: Any, justification: str) -> dict[str, Any]:
        return self._append("config.change", params={"key": key, "old_value": old_value, "new_value": new_value},
                            justification=justification)

    def record_incident(self, kind: str, detail: str) -> dict[str, Any]:
        return self._append("incident", params={"kind": kind, "detail": detail})

    def note(self, text: str) -> dict[str, Any]:
        return self._append("note", params={"text": text})

    # ---------------------------------------------------- checkpoints and anchors

    def checkpoint(self) -> dict[str, Any]:
        return self._append("checkpoint", params={"tree_size": _CHECKPOINT_SIZE, "root": _CHECKPOINT_ROOT})

    def latest_checkpoint(self) -> dict[str, Any] | None:
        latest = None
        for ev in self.store.events():
            if ev["type"] == "checkpoint":
                latest = ev
        return latest

    def anchor(self, provider: AnchorProvider, checkpoint: dict[str, Any] | None = None) -> dict[str, Any]:
        """Time-stamp a checkpoint (a new one by default). Failures are recorded, not hidden."""
        checkpoint = checkpoint or self.checkpoint()
        size, root = checkpoint["params"]["tree_size"], checkpoint["params"]["root"]
        params: dict[str, Any] = {"checkpoint_seq": checkpoint["seq"], "root": root, "provider": provider.name}
        try:
            token = provider.timestamp(anchor_message(self.case_id, size, root))
        except (AnchorError, OSError, ValueError) as exc:
            params.update(status="failed", error=str(exc)[:4000])
        else:
            params.update(status="ok", token_b64=base64.b64encode(token).decode("ascii"))
        return self._append("anchor", params=params)

    # --------------------------------------------------------------- checking

    def verify(self, **kwargs: Any) -> Report:
        kwargs.setdefault("decrypt", vault_decryptor(self.case_dir))
        return verify_case(self.case_dir, **kwargs)


# Placeholders replaced inside the write transaction, so the checkpoint covers
# exactly the events that precede it even if another writer appended first.
_CHECKPOINT_SIZE = object()
_CHECKPOINT_ROOT = object()


def _resolve(params: dict[str, Any] | None, seq: int, store: LedgerStore) -> dict[str, Any]:
    params = dict(params or {})
    if params.get("tree_size") is _CHECKPOINT_SIZE:
        hashes = store.hashes(limit=seq)
        if len(hashes) != seq:
            raise LedgerError("ledger is not contiguous")
        params["tree_size"] = seq
        params["root"] = tree_hash([bytes.fromhex(h) for h in hashes]).hex()
    return params
