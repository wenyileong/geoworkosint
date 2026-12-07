"""Write-once replicas in object-lock storage (server mode, PLAT-04; optional extra ``server``).

A case's vault objects (as stored: encrypted when the vault is) and a snapshot of its ledger mirror are
copied to an S3 bucket with Object Lock enabled, each object under COMPLIANCE-mode retention, so that for
the retention period nobody, including the bucket's owner, can delete or overwrite them. The replica is a
second, independent copy that the case can be checked against; the case folder stays the working copy.

Layout under ``PREFIX``: ``objects/<sha256>`` (vault objects), ``ledger/<case_id>/<head_seq>.jsonl``
(mirror snapshots) and ``ledger/<case_id>/<head_seq>.manifest.json``. The case records the replication
(``backup.create`` with format ``geoworkosint/object-lock-replica/v1``). Written for the S3 API through
``boto3`` (Apache-2.0); tested against an emulator, not against a cloud provider's service.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from geoworkosint_verifier.canonical import canonicalize

from .inventory import load_events

FORMAT = "geoworkosint/object-lock-replica/v1"


class ReplicaError(Exception):
    pass


def _client(client):
    if client is not None:
        return client
    try:
        import boto3
    except ImportError as exc:  # optional extra
        raise ReplicaError("object-lock replicas need boto3 (python -m pip install boto3)") from exc
    return boto3.client("s3")


def _exists(s3, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except Exception as exc:  # botocore ClientError 404
        if "404" in str(exc) or "Not Found" in str(exc) or "NoSuchKey" in str(exc):
            return False
        raise


def replicate(case, bucket: str, *, prefix: str = "geowork", retention_days: int = 3650, client=None,
              justification: str = "Write-once replica in object-lock storage") -> dict[str, Any]:
    """Copy every live vault object and a ledger snapshot to ``bucket`` under COMPLIANCE retention."""
    s3 = _client(client)
    case.require("backup.create")                  # uploads under object lock cannot be taken back
    if retention_days < 1:
        raise ReplicaError("retention must be at least one day")
    try:
        lock = s3.get_object_lock_configuration(Bucket=bucket)["ObjectLockConfiguration"]
    except Exception as exc:
        raise ReplicaError(f"the bucket has no Object Lock configuration: {exc}") from None
    if lock.get("ObjectLockEnabled") != "Enabled":
        raise ReplicaError("Object Lock is not enabled on the bucket")
    until = datetime.now(timezone.utc) + timedelta(days=retention_days)
    events = load_events(case.case_dir)
    gone = {i["sha256"] for e in events if e["type"] == "tombstone" for i in e["inputs"]}
    live = sorted({o["sha256"] for e in events if e["type"] in ("ingest", "derive") for o in e["outputs"]} - gone)
    sent = skipped = 0
    for sha in live:
        key = f"{prefix}/objects/{sha}"
        if _exists(s3, bucket, key):
            skipped += 1
            continue
        stored = case.vault.path_for(sha).read_bytes()
        case.vault.verify(sha)                    # never replicate an altered object
        s3.put_object(Bucket=bucket, Key=key, Body=stored, ObjectLockMode="COMPLIANCE", ObjectLockRetainUntilDate=until,
                      Metadata={"sha256-of-content": sha, "stored-sha256": hashlib.sha256(stored).hexdigest()})
        sent += 1
    head = events[-1]
    mirror = case.store.jsonl_path.read_bytes()
    manifest = {"format": FORMAT, "case_id": case.case_id, "head_seq": head["seq"], "head_hash": head["event_hash"],
                "objects": live, "mirror_sha256": hashlib.sha256(mirror).hexdigest(), "retain_until": until.strftime("%Y-%m-%dT%H:%M:%SZ")}
    mbytes = canonicalize(manifest)
    base = f"{prefix}/ledger/{case.case_id}/{head['seq']}"
    for key, body in ((base + ".jsonl", mirror), (base + ".manifest.json", mbytes)):
        s3.put_object(Bucket=bucket, Key=key, Body=body, ObjectLockMode="COMPLIANCE", ObjectLockRetainUntilDate=until)
    ev = case._append("backup.create", params={"backup_id": "bk_" + uuid.uuid4().hex, "format": FORMAT,
                                               "manifest_sha256": hashlib.sha256(mbytes).hexdigest(), "files": len(live) + 2,
                                               "recipients": "not_encrypted" if not case.vault.encrypted else "vault_encrypted"},
                      justification=justification)
    return {"bucket": bucket, "prefix": prefix, "sent": sent, "already_there": skipped, "manifest_key": base + ".manifest.json",
            "retain_until": manifest["retain_until"], "event": ev}


def check_replica(case_dir, bucket: str, manifest_key: str, *, client=None) -> list[str]:
    """Problems found comparing a replica with its manifest (an empty list when it is intact and locked)."""
    s3 = _client(client)
    manifest = json.loads(s3.get_object(Bucket=bucket, Key=manifest_key)["Body"].read())
    prefix = manifest_key.split("/ledger/")[0]
    problems = []
    for sha in manifest["objects"]:
        key = f"{prefix}/objects/{sha}"
        try:
            head = s3.head_object(Bucket=bucket, Key=key)
        except Exception:
            problems.append(f"{key} is missing")
            continue
        if head.get("ObjectLockMode") != "COMPLIANCE":
            problems.append(f"{key} is not under compliance retention")
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        if hashlib.sha256(body).hexdigest() != (head.get("Metadata") or {}).get("stored-sha256"):
            problems.append(f"{key} differs from what was stored")
    mirror = s3.get_object(Bucket=bucket, Key=manifest_key.replace(".manifest.json", ".jsonl"))["Body"].read()
    if hashlib.sha256(mirror).hexdigest() != manifest["mirror_sha256"]:
        problems.append("the ledger snapshot differs from its manifest")
    from pathlib import Path
    local = (Path(case_dir) / "ledger" / "ledger.jsonl").read_bytes()
    if not local.startswith(mirror):
        problems.append("the case's ledger no longer begins with the replicated snapshot: it has been rewritten")
    return problems
