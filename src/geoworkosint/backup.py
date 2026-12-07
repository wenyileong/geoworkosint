"""Encrypted backup and verified restore of a case (PLAT-03; optional extra ``encryption``).

A backup is one file:

    GEOWORK-BACKUP v1\\n
    <one line of JSON: format, backup id, case id, how the key is held>\\n
    <an age file (X25519) holding a ZIP of the case folder and its manifest>

The archive is encrypted with ``pyrage`` (age), an established format and implementation, never with
first-party cryptography. Either a one-off age identity is made for the backup and held, encrypted with a
passphrase (age scrypt), in the header line; or the backup is encrypted to the age recipients given (for
example a team's recovery key), whose identities restore it. The manifest lists every file of the case with
its SHA-256 (as for a hand-off), so a restore checks each file before the case is verified as a whole.

Recording: the case records ``backup.create`` (backup id, manifest hash, number of files). A restore
writes the case to a new folder, checks every file, verifies the case and, if a signer is given (who must be
a case lead), records ``backup.restore`` in the restored case. Restoring over an existing case is refused.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geoworkosint_verifier.canonical import canonicalize

from .case import Case, CaseError
from .custody import build_manifest, manifest_sha256
from .keys import MIN_PASSPHRASE_LENGTH
from .vault import VaultLocked, _age, vault_decryptor

MAGIC = b"GEOWORK-BACKUP v1\n"
FORMAT = "geoworkosint/backup/v1"
MANIFEST = "manifest.json"


class BackupError(Exception):
    pass


@dataclass
class BackupResult:
    path: Path
    backup_id: str
    manifest_sha256: str
    files: int
    event: dict[str, Any] | None = None


def backup_case(case: Case, out_path: Path | str, *, passphrase: str | None = None, recipients: list[str] | None = None,
                justification: str = "Backup") -> BackupResult:
    """Write an encrypted backup of ``case`` to ``out_path`` (which must not exist) and record it."""
    age = _age()
    out = Path(out_path)
    if out.exists():
        raise BackupError(f"{out} already exists")
    case.require("backup.create")                  # before anything is copied out of the case
    if (passphrase is None) == (not recipients):
        raise BackupError("give either a passphrase or age recipients")
    header: dict[str, Any] = {"format": FORMAT, "backup_id": "bk_" + uuid.uuid4().hex, "case_id": case.case_id}
    if passphrase is not None:
        if len(passphrase) < MIN_PASSPHRASE_LENGTH:
            raise BackupError(f"passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters")
        ident = age.x25519.Identity.generate()
        rcpts = [ident.to_public()]
        header.update({"key": "passphrase", "identity_age_scrypt_b64":
                       base64.b64encode(age.passphrase.encrypt(str(ident).encode("ascii"), passphrase)).decode("ascii")})
    else:
        rcpts = [age.x25519.Recipient.from_str(r) for r in recipients]
        header.update({"key": "age_recipients", "recipients": list(recipients)})
    manifest = build_manifest(case.case_dir)
    msha = manifest_sha256(manifest)
    work = Path(tempfile.mkdtemp(prefix="gwo-backup-", dir=out.parent))
    try:
        zpath = work / "case.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.writestr(MANIFEST, canonicalize(manifest))
            for entry in manifest["files"]:
                zf.write(case.case_dir / entry["path"], "case/" + entry["path"])
        tmp = out.with_name(out.name + ".partial")
        with tmp.open("wb") as fh, zpath.open("rb") as zin:
            fh.write(MAGIC)
            fh.write(json.dumps(header, sort_keys=True).encode("ascii") + b"\n")
            age.encrypt_io(zin, fh, rcpts)
        os.replace(tmp, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    try:
        ev = case._append("backup.create", params={"backup_id": header["backup_id"], "format": FORMAT, "manifest_sha256": msha,
                                                   "files": len(manifest["files"]), "recipients": "passphrase" if passphrase else "age_recipients"},
                          justification=justification)
    except BaseException:
        out.unlink(missing_ok=True)                # never leave an unrecorded copy of the case behind
        raise
    return BackupResult(out, header["backup_id"], msha, len(manifest["files"]), ev)


def _safe_member(name: str) -> Path:
    """The case-relative path of an archive member, refusing anything that could land outside the case
    (absolute paths, "..", backslashes, and drive letters or drive-relative names such as ``C:x``)."""
    parts = name.split("/")
    if (len(parts) < 2 or parts[0] != "case" or any(p in ("", ".", "..") for p in parts[1:])
            or "\\" in name or ":" in name or name.startswith("/")):
        raise BackupError(f"unsafe path in backup: {name!r}")
    return Path(*parts[1:])


def read_header(path: Path | str) -> dict[str, Any]:
    with Path(path).open("rb") as fh:
        if fh.read(len(MAGIC)) != MAGIC:
            raise BackupError("not a GeoWork OSINT backup")
        try:
            header = json.loads(fh.readline().decode("ascii"))
        except ValueError as exc:                      # includes UnicodeDecodeError and JSONDecodeError
            raise BackupError(f"the backup's header cannot be read: {exc}") from None
    if not isinstance(header, dict) or header.get("format") != FORMAT:
        header = header if isinstance(header, dict) else {}
        raise BackupError(f"unknown backup format {header.get('format')!r}")
    return header


def restore_case(backup_path: Path | str, dest: Path | str, *, passphrase: str | None = None, identities: list[str] | None = None,
                 signer=None, vault_passphrase: str | None = None, justification: str = "Restored from backup",
                 server_dsn_env: str | None = None) -> dict[str, Any]:
    """Restore a backup into ``dest`` (which must not exist), check every file and verify the case.

    Returns the verification report (and the restore event, when ``signer`` is given). An encrypted vault is
    checked with its key when ``vault_passphrase`` is given, and for presence only otherwise.

    A backup of a server-mode case is restored as a standalone copy with its own ledger database, built from
    the verified mirror, so that it never shares rows with the case it was copied from (``standalone`` in the
    result). To put it back into a database that has lost the case, give ``server_dsn_env``; that is refused
    while the database still holds any of the case's events."""
    from geoworkosint_verifier.verify import FAIL, verify_case
    import hashlib
    age = _age()
    src, dest = Path(backup_path), Path(dest)
    if dest.exists():
        raise BackupError(f"{dest} already exists; a restore never writes over a case")
    header = read_header(src)
    if header["key"] == "passphrase":
        if passphrase is None:
            raise BackupError("this backup needs its passphrase")
        try:
            text = age.passphrase.decrypt(base64.b64decode(header["identity_age_scrypt_b64"]), passphrase).decode("ascii")
        except Exception as exc:
            raise BackupError("wrong passphrase for this backup") from exc
        idents = [age.x25519.Identity.from_str(text.strip())]
    else:
        if not identities:
            raise BackupError("this backup needs one of its recipients' age identities")
        idents = [age.x25519.Identity.from_str(i) for i in identities]
    work = Path(tempfile.mkdtemp(prefix="gwo-restore-", dir=dest.parent if dest.parent.exists() else None))
    staging = dest.with_name(dest.name + ".restoring")
    try:
        zpath = work / "case.zip"
        with src.open("rb") as fh, zpath.open("wb") as zout:
            fh.read(len(MAGIC))
            fh.readline()
            try:
                age.decrypt_io(fh, zout, idents)
            except Exception as exc:
                raise BackupError(f"the backup cannot be decrypted with the key given: {exc}") from None
        with zipfile.ZipFile(zpath) as zf:
            try:
                manifest = json.loads(zf.read(MANIFEST))
                want = {"case/" + e["path"]: e["sha256"] for e in manifest["files"]}
            except (KeyError, TypeError, ValueError) as exc:
                raise BackupError(f"the backup's manifest cannot be read: {exc}") from None
            names = set(zf.namelist()) - {MANIFEST}
            if names != set(want):
                raise BackupError("the archive's files differ from its manifest")
            for name, sha in want.items():
                rel = _safe_member(name)
                data = zf.read(name)
                if hashlib.sha256(data).hexdigest() != sha:
                    raise BackupError(f"{rel} does not match its hash in the manifest")
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        os.replace(staging, dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)
    decrypt = None
    if vault_passphrase is not None:
        from .vault import release, unlock
        unlock(dest, vault_passphrase)
        try:
            report = verify_case(dest, decrypt=vault_decryptor(dest))
        finally:
            release(dest)                  # the restored case is opened again, with its passphrase, to use it
    else:
        try:
            decrypt = vault_decryptor(dest)
        except VaultLocked:
            decrypt = None
        report = verify_case(dest, decrypt=decrypt)
    result: dict[str, Any] = {"path": str(dest), "backup_id": header["backup_id"], "manifest_sha256": manifest_sha256(manifest),
                              "outcome": report.outcome, "report": report}
    if report.outcome == FAIL:
        raise BackupError("the restored case does not verify: " + "; ".join(f.code for f in report.findings if f.level == FAIL))
    server_file = dest / "ledger" / "server.json"
    if server_file.is_file():
        settings = json.loads(server_file.read_text(encoding="utf-8"))
        server_file.unlink()
        try:
            if server_dsn_env:
                from .server_store import PostgresLedgerStore
                store = PostgresLedgerStore.initialise(dest, settings["case_id"], server_dsn_env)
            else:
                from .ledger import LedgerStore
                store = LedgerStore(dest)
                store.connect(create=True)
            try:
                store.load_from_mirror()
            finally:
                store.close()
        except Exception as exc:
            shutil.rmtree(dest, ignore_errors=True)
            raise BackupError(f"the server-mode case could not be restored: {exc}") from None
        result["standalone"] = not server_dsn_env
    if signer is not None:
        case = Case.open(dest, signer, vault_passphrase=vault_passphrase)
        try:
            result["event"] = case._append("backup.restore", params={"backup_id": header["backup_id"],
                                                                     "manifest_sha256": result["manifest_sha256"],
                                                                     "restored_from": src.name[:500]},
                                           justification=justification)
        finally:
            case.close()
    return result


__all__ = ["BackupError", "BackupResult", "backup_case", "read_header", "restore_case", "CaseError"]
