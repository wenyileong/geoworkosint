"""Moving and copying cases between folders and devices without breaking the record.

Two kinds of transfer exist:

* **handoff** (a move): custody passes to the destination. The source records
  ``transfer.out``; the destination's first new event is ``transfer.in``, which
  names the source event and the manifest it received. The source becomes
  read-only, so the two copies can never both grow (which would fork the record).
* **copy**: a read-only copy for review, disclosure or backup. The source records
  ``transfer.out`` with mode ``copy`` and carries on; the copy carries a
  ``COPY-NOTICE.json`` and refuses to be opened for writing.

Transfers go either straight to another folder (:func:`transfer_case`) or through
a single bundle file for another device (:func:`export_bundle` and
:func:`import_bundle`). In every path the destination is assembled in a staging
folder, checked file by file against a manifest of SHA-256 hashes, checked again
by the standalone verifier, and only then given its final name.

Nothing is ever re-hashed differently: files are copied byte for byte and the
vault keeps its content-addressed layout, so every recorded hash stays valid.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import COPY_NOTICE, LEDGER_DB, strict_loads
from geoworkosint_verifier.verify import FAIL, Report, verify_case

from .case import Case, CaseError, utc_now
from .keys import Signer

MANIFEST_SCHEMA = "geoworkosint.manifest/1"
MANIFEST_NAME = "manifest.json"
CHUNK = 1 << 20


class TransferError(CaseError):
    pass


@dataclass
class TransferResult:
    transfer_id: str
    mode: str
    destination: Path
    manifest_sha256: str
    report: Report


# ------------------------------------------------------------------ manifests

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _case_files(case_dir: Path) -> list[Path]:
    files = []
    for path in sorted(case_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(case_dir)
        if rel.parts[:2] == ("vault", "tmp") or rel.name.endswith("-journal") or rel.name == COPY_NOTICE:
            continue
        files.append(path)
    return files


def build_manifest(case_dir: Path | str) -> dict[str, Any]:
    """A list of every file in the case with its SHA-256 and size."""
    case_dir = Path(case_dir)
    if (case_dir.joinpath(*LEDGER_DB).with_name("ledger.sqlite-journal")).exists():
        raise TransferError("the ledger has an unfinished write; close other programs and retry")
    events = list(_events(case_dir))
    if not events:
        raise TransferError("the case has no events")
    files = []
    for path in _case_files(case_dir):
        files.append({
            "path": path.relative_to(case_dir).as_posix(),
            "sha256": _sha256_file(path),
            "size": path.stat().st_size,
        })
    return {
        "schema": MANIFEST_SCHEMA,
        "case_id": events[0]["case_id"],
        "head_seq": events[-1]["seq"],
        "head_hash": events[-1]["event_hash"],
        "files": files,
    }


def manifest_sha256(manifest: dict[str, Any]) -> str:
    return hashlib.sha256(canonicalize(manifest)).hexdigest()


def _events(case_dir: Path):
    from .inventory import load_events

    return load_events(case_dir)


def check_against_manifest(case_dir: Path | str, manifest: dict[str, Any]) -> list[str]:
    """Problems found comparing a folder with a manifest (empty list means identical)."""
    case_dir = Path(case_dir)
    problems = []
    expected = {f["path"]: f for f in manifest["files"]}
    present = {p.relative_to(case_dir).as_posix(): p for p in _case_files(case_dir)}
    for rel in sorted(set(expected) - set(present)):
        problems.append(f"missing: {rel}")
    for rel in sorted(set(present) - set(expected)):
        problems.append(f"unexpected: {rel}")
    for rel in sorted(set(expected) & set(present)):
        path, want = present[rel], expected[rel]
        if path.stat().st_size != want["size"] or _sha256_file(path) != want["sha256"]:
            problems.append(f"altered: {rel}")
    return problems


# ------------------------------------------------------------------ helpers

def _new_transfer_id() -> str:
    return "tr_" + uuid.uuid4().hex


def _make_writable_tree(root: Path) -> None:
    for path in root.rglob("*"):
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if path.is_dir() else 0))
        except OSError:
            pass


def _remove_tree(root: Path) -> None:
    if root.exists():
        _make_writable_tree(root)
        shutil.rmtree(root)


def _protect(root: Path, read_only_all: bool) -> None:
    """Vault objects read-only always; everything read-only for copies."""
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if read_only_all or rel.parts[:1] == ("vault",):
            os.chmod(path, stat.S_IREAD)


def _copy_verified(src: Path, dst: Path, want_sha: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    with src.open("rb") as fin, dst.open("wb") as fout:
        for chunk in iter(lambda: fin.read(CHUNK), b""):
            h.update(chunk)
            fout.write(chunk)
        fout.flush()
        os.fsync(fout.fileno())
    if h.hexdigest() != want_sha:
        raise TransferError(f"{src} changed while it was being copied")


def _staging_for(dest: Path) -> Path:
    return dest.with_name(f".{dest.name}.partial-{uuid.uuid4().hex[:8]}")


def _check_destination_free(dest: Path) -> None:
    if dest.exists():
        raise TransferError(f"{dest} already exists; transfers never overwrite")
    dest.parent.mkdir(parents=True, exist_ok=True)


def _finalise(staging: Path, dest: Path, manifest: dict[str, Any], mode: str, transfer_id: str,
              out_event: dict[str, Any], receiver: Signer | None, received_from: str) -> Report:
    """Check the staged copy, then either receive custody or mark it as a copy, then rename."""
    problems = check_against_manifest(staging, manifest)
    if problems:
        raise TransferError("copy does not match the manifest: " + "; ".join(problems[:10]))
    report = verify_case(staging)
    if report.outcome == FAIL:
        raise TransferError("copied case fails verification: " + "; ".join(
            f"{f.code}: {f.message}" for f in report.findings if f.level == FAIL)[:2000])
    if mode == "handoff":
        if receiver is None:
            raise TransferError("a handoff needs the receiving investigator's signer")
        case = Case.open(staging, receiver, _allow_handed_off=True)
        try:
            case._append("transfer.in", params={
                "transfer_id": transfer_id,
                "source_event_hash": out_event["event_hash"],
                "manifest_sha256": manifest_sha256(manifest),
                "verification": report.outcome,
                "received_from": received_from[:300] or "unspecified",
            }, justification="Custody received after manifest and verifier checks")
        finally:
            case.close()
        _protect(staging, read_only_all=False)
    else:
        notice = {
            "notice": "Read-only copy. The live case is elsewhere; do not add to this copy.",
            "transfer_id": transfer_id,
            "source_event_hash": out_event["event_hash"],
            "manifest_sha256": manifest_sha256(manifest),
            "created_utc": utc_now(),
        }
        (staging / COPY_NOTICE).write_bytes(canonicalize(notice))
        _protect(staging, read_only_all=True)
    final_report = verify_case(staging)
    if final_report.outcome == FAIL:
        raise TransferError("destination fails verification after finalising")
    os.replace(staging, dest)
    return verify_case(dest)


def _begin(case: Case, mode: str, label: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    if mode not in ("handoff", "copy"):
        raise ValueError("mode must be 'handoff' or 'copy'")
    pre = case.verify()
    if pre.outcome == FAIL:
        raise TransferError("the source case fails verification; resolve that before transferring it")
    transfer_id = _new_transfer_id()
    out_event = case._append("transfer.out", params={
        "transfer_id": transfer_id, "mode": mode, "destination_label": (label or "unspecified")[:300],
    }, justification=f"Case {'handed off' if mode == 'handoff' else 'copied'}: {label}"[:4000])
    manifest = build_manifest(case.case_dir)
    if manifest["head_hash"] != out_event["event_hash"]:
        raise TransferError("another event was written during the transfer; retry")
    return transfer_id, out_event, manifest


def _abort_after_failure(case: Case, transfer_id: str, mode: str, error: Exception) -> None:
    if mode == "handoff":
        case._append("transfer.abort", params={"transfer_id": transfer_id},
                     justification=f"Transfer failed and was abandoned: {error}"[:4000])
    else:
        case.record_incident("software_fault", f"Copy {transfer_id} failed: {error}"[:4000])


# ---------------------------------------------------------- folder to folder

def transfer_case(case: Case, dest: Path | str, mode: str = "handoff", label: str = "",
                  receiver: Signer | None = None, remove_source: bool = False) -> TransferResult:
    """Move (``handoff``) or copy (``copy``) a case to another folder.

    ``receiver`` is the investigator taking custody (it may be the same signer).
    ``remove_source`` deletes the source folder after a handoff is fully verified.
    The source :class:`Case` object is closed after a handoff.
    """
    dest = Path(dest)
    _check_destination_free(dest)
    if mode == "handoff" and receiver is None:
        receiver = case.signer
    transfer_id, out_event, manifest = _begin(case, mode, label or str(dest))
    staging = _staging_for(dest)
    try:
        for entry in manifest["files"]:
            _copy_verified(case.case_dir / entry["path"], staging / entry["path"], entry["sha256"])
        report = _finalise(staging, dest, manifest, mode, transfer_id, out_event, receiver, str(case.case_dir))
    except BaseException as exc:
        _remove_tree(staging)
        if not dest.exists():  # never abort once the destination exists: that would fork the record
            _abort_after_failure(case, transfer_id, mode, exc)
        raise
    msha = manifest_sha256(manifest)
    if mode == "handoff":
        source_dir = case.case_dir
        case.close()
        if remove_source:
            _remove_tree(source_dir)
    return TransferResult(transfer_id, mode, dest, msha, report)


# ---------------------------------------------------------- device to device

def export_bundle(case: Case, bundle_path: Path | str, mode: str = "handoff", label: str = "") -> TransferResult:
    """Write the case to a single bundle file for another device.

    For a handoff the source becomes read-only immediately. If the bundle is
    lost, :meth:`Case.abort_transfer` returns the source to use; never do that
    once the bundle has been imported, or the record forks.
    """
    bundle_path = Path(bundle_path)
    if bundle_path.exists():
        raise TransferError(f"{bundle_path} already exists")
    transfer_id, out_event, manifest = _begin(case, mode, label or bundle_path.name)
    tmp = bundle_path.with_name(bundle_path.name + ".partial")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            zf.writestr(_zipinfo(MANIFEST_NAME), canonicalize(manifest))
            for entry in manifest["files"]:
                with (case.case_dir / entry["path"]).open("rb") as fin, zf.open(_zipinfo("case/" + entry["path"]), "w", force_zip64=True) as fout:
                    h = hashlib.sha256()
                    for chunk in iter(lambda: fin.read(CHUNK), b""):
                        h.update(chunk)
                        fout.write(chunk)
                if h.hexdigest() != entry["sha256"]:
                    raise TransferError(f"{entry['path']} changed while it was being bundled")
        os.replace(tmp, bundle_path)
    except BaseException as exc:
        if tmp.exists():
            tmp.unlink()
        _abort_after_failure(case, transfer_id, mode, exc)
        raise
    report = Report(str(bundle_path))
    if mode == "handoff":
        case.close()
    return TransferResult(transfer_id, mode, bundle_path, manifest_sha256(manifest), report)


def _zipinfo(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o644 << 16
    return info


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
            or not path.parts or path.parts[0] != "case" or len(path.parts) < 2):
        raise TransferError(f"bundle contains an unsafe path: {name!r}")
    return PurePosixPath(*path.parts[1:])


def import_bundle(bundle_path: Path | str, dest: Path | str, receiver: Signer | None = None,
                  received_from: str = "") -> TransferResult:
    """Unpack a bundle into a new folder after checking every file against its manifest."""
    bundle_path, dest = Path(bundle_path), Path(dest)
    _check_destination_free(dest)
    staging = _staging_for(dest)
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            names = zf.namelist()
            if len(names) != len(set(names)):
                raise TransferError("bundle contains duplicate entries")
            if MANIFEST_NAME not in names:
                raise TransferError("bundle has no manifest")
            manifest = strict_loads(zf.read(MANIFEST_NAME).decode("utf-8"))
            if manifest.get("schema") != MANIFEST_SCHEMA:
                raise TransferError("unknown manifest format")
            expected = {f["path"]: f for f in manifest["files"]}
            members = [n for n in names if n != MANIFEST_NAME]
            if {str(_safe_member(n)) for n in members} != set(expected):
                raise TransferError("bundle contents do not match its manifest")
            for name in members:
                info = zf.getinfo(name)
                if info.compress_type != zipfile.ZIP_STORED or info.is_dir():
                    raise TransferError(f"unexpected entry type for {name}")
                rel = _safe_member(name)
                want = expected[str(rel)]
                if info.file_size != want["size"]:
                    raise TransferError(f"size of {rel} differs from the manifest")
                target = staging.joinpath(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                with zf.open(info) as fin, target.open("wb") as fout:
                    for chunk in iter(lambda: fin.read(CHUNK), b""):
                        h.update(chunk)
                        fout.write(chunk)
                if h.hexdigest() != want["sha256"]:
                    raise TransferError(f"{rel} does not match its manifest hash")
        events = list(_events(staging))
        out_event = events[-1]
        if out_event["type"] != "transfer.out" or out_event["event_hash"] != manifest["head_hash"]:
            raise TransferError("bundle does not end with the transfer event its manifest names")
        mode = out_event["params"]["mode"]
        report = _finalise(staging, dest, manifest, mode, out_event["params"]["transfer_id"], out_event,
                           receiver, received_from or bundle_path.name)
    except BaseException:
        _remove_tree(staging)
        raise
    return TransferResult(out_event["params"]["transfer_id"], mode, dest, manifest_sha256(manifest), report)


# -------------------------------------------------------- objects between cases

def transfer_objects(source: Case, shas: list[str], destination: Case, justification: str,
                     remove_from_source: bool = False) -> dict[str, Any]:
    """Send evidence objects from one case to another, keeping provenance at both ends.

    The source records ``object.export``; the destination records one ``ingest``
    per object with method ``received`` and a ``provenance`` block naming the
    source case and the export event. With ``remove_from_source`` the source
    then tombstones the objects (a move rather than a copy).
    """
    if source.case_id == destination.case_id:
        raise TransferError("source and destination are the same case")
    if not shas or len(set(shas)) != len(shas):
        raise ValueError("give at least one object, each once")
    from .inventory import build_inventory

    # every refusal before anything moves: a move refused at the tombstone would leave a copy behind
    source.require("object.export", inputs=[{"sha256": sha, "role": "exported"} for sha in shas])
    destination.require("ingest", params={"method": "received"})
    if remove_from_source:
        from .case import KEPT_ROLES
        for sha in shas:
            source.require("tombstone", inputs=[{"sha256": sha, "role": "removed"}])
            kept = {o.get("role") for ev in source.store.events() if ev["type"] == "derive"
                    for o in ev["outputs"] if o["sha256"] == sha} & KEPT_ROLES
            if kept:
                raise TransferError(f"a {sorted(kept)[0]} is part of the reasoning record and cannot be moved out; "
                                    "send a copy instead")
    inventory = build_inventory(source.case_dir, check_integrity=False)
    payloads = {sha: source._verified(sha, "export") for sha in shas}
    transfer_id = _new_transfer_id()
    export = source._append(
        "object.export",
        inputs=[{"sha256": sha, "role": "exported"} for sha in shas],
        params={"transfer_id": transfer_id, "destination_case_id": destination.case_id},
        justification=justification,
    )
    received = []
    try:
        for sha in shas:
            stored = destination.vault.put_bytes(payloads[sha])
            if stored.sha256 != sha:
                raise TransferError(f"object {sha} changed in transit")
            names = inventory[sha].names if sha in inventory else []
            params = {
                "method": "received",
                "original_name": names[0] if names else sha,
                "size_bytes": stored.size_bytes,
                "sha3_256": stored.sha3_256,
                "provenance": {"case_id": source.case_id, "transfer_id": transfer_id,
                               "export_event_hash": export["event_hash"]},
            }
            with destination._undo_if_unlogged(stored):
                received.append(destination._append(
                    "ingest", params=params, outputs=[{"sha256": sha, "role": "original"}],
                    justification=f"Received from case {source.case_id}: {justification}"[:4000]))
    except BaseException as exc:
        source.record_incident("software_fault", f"Export {transfer_id} not fully received: {exc}"[:4000])
        raise
    if remove_from_source:
        for sha in shas:
            source.tombstone(sha, f"Moved to case {destination.case_id} (transfer {transfer_id})",
                             authorised_by=source.signer.user_id)
    return {"transfer_id": transfer_id, "export": export, "received": received}
