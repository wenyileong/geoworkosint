"""Standalone verification of a geoworkosint case directory.

This module depends only on the Python standard library, ``cryptography`` and,
for time-stamp tokens, the optional ``rfc3161-client``. It never imports the
main application, so a third party can check a case without trusting it.

Usage::

    python -m geoworkosint_verifier CASE_DIR [--witness SIZE:ROOT] [--tsa-root PEM] [--json OUT]

Exit status: 0 passed, 2 passed with warnings, 1 failed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .canonical import CanonicalisationError, canonicalize
from .events import (
    COPY_NOTICE,
    EVENT_FIELDS,
    EVENT_TYPES,
    GENESIS_PREV_HASH,
    HEX64,
    HEX128,
    KEY_ID,
    LEDGER_DB,
    LEDGER_JSONL,
    SCHEMA_TAG,
    VAULT_OBJECTS,
    StrictJSONError,
    anchor_message,
    compute_event_hash,
    key_id_for,
    object_relpath,
    signing_message,
    strict_loads,
    verify_signature,
)
from .merkle import tree_hash, verify_inclusion
from .receipts import check_receipt
from .roles import RoleBook

PASS, INFO, WARN, FAIL = "PASS", "INFO", "WARN", "FAIL"
_ORDER = {PASS: 0, INFO: 0, WARN: 1, FAIL: 2}


@dataclass
class Finding:
    level: str
    code: str
    message: str
    seq: int | None = None


@dataclass
class Report:
    case_dir: str
    verifier_version: str = __version__
    findings: list[Finding] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def add(self, level: str, code: str, message: str, seq: int | None = None) -> None:
        self.findings.append(Finding(level, code, message, seq))

    @property
    def outcome(self) -> str:
        worst = max((_ORDER[f.level] for f in self.findings), default=0)
        return {0: PASS, 1: WARN, 2: FAIL}[worst]

    def codes(self, level: str | None = None) -> set[str]:
        return {f.code for f in self.findings if level is None or f.level == level}

    def to_json(self) -> str:
        data = asdict(self)
        data["outcome"] = self.outcome
        return json.dumps(data, indent=2, ensure_ascii=False)

    def to_text(self) -> str:
        lines = [
            f"geoworkosint verifier {self.verifier_version}",
            f"Case directory: {self.case_dir}",
            f"Outcome: {self.outcome}",
            "",
            "Facts:",
        ]
        for k, v in self.facts.items():
            lines.append(f"  {k}: {v}")
        lines.append("")
        lines.append("Findings:")
        if not self.findings:
            lines.append("  none")
        for f in self.findings:
            where = f" (event {f.seq})" if f.seq is not None else ""
            lines.append(f"  [{f.level}] {f.code}{where}: {f.message}")
        lines.append("")
        lines.append(
            "Note: this report shows whether the recorded history is internally consistent, "
            "correctly signed and matches the stored objects. It does not show that the actions "
            "recorded were correct or complete. Events after the last externally anchored or "
            "witnessed checkpoint could have been truncated without detection."
        )
        return "\n".join(lines)


# ----------------------------------------------------------------------------- loading

def _parse_line(text: str, where: str, report: Report) -> dict[str, Any] | None:
    try:
        obj = strict_loads(text)
    except (StrictJSONError, ValueError) as exc:
        report.add(FAIL, "unparseable", f"{where}: {exc}")
        return None
    if not isinstance(obj, dict):
        report.add(FAIL, "unparseable", f"{where}: not a JSON object")
        return None
    try:
        canonical = canonicalize(obj).decode("utf-8")
    except CanonicalisationError as exc:
        report.add(FAIL, "not-canonical", f"{where}: {exc}")
        return None
    if canonical != text:
        report.add(FAIL, "not-canonical", f"{where}: stored form is not canonical (edited outside the application?)")
    return obj


def load_sqlite(path: Path, report: Report) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
        try:
            rows = con.execute("SELECT seq, event_hash, body FROM events ORDER BY seq").fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        report.add(FAIL, "store-unreadable", f"ledger database cannot be read: {exc}")
        return []
    events = []
    for seq, ev_hash, body in rows:
        obj = _parse_line(body, f"database row seq={seq}", report)
        if obj is None:
            events.append({})
            continue
        if obj.get("seq") != seq or obj.get("event_hash") != ev_hash:
            report.add(FAIL, "store-index-mismatch", "database index columns disagree with the stored event", seq)
        events.append(obj)
    return events


def load_jsonl(path: Path, report: Report) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    if b"\r\n" in data:
        report.add(FAIL, "mirror-line-endings",
                   "JSON Lines mirror has Windows (CRLF) line endings, so it was rewritten after writing "
                   "(for example by a text-mode copy or a version-control line-ending conversion)")
    if data and not data.endswith(b"\n"):
        report.add(FAIL, "mirror-partial-line", "JSON Lines mirror ends with an incomplete line")
    events = []
    for n, raw in enumerate(data.split(b"\n")[:-1] if data.endswith(b"\n") else data.split(b"\n"), start=1):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            report.add(FAIL, "unparseable", f"mirror line {n} is not valid UTF-8")
            events.append({})
            continue
        obj = _parse_line(text, f"mirror line {n}", report)
        events.append(obj if obj is not None else {})
    return events


# ------------------------------------------------------------------------- checking

def _shape_ok(ev: dict[str, Any], i: int, report: Report) -> bool:
    if set(ev) != EVENT_FIELDS:
        missing = sorted(EVENT_FIELDS - set(ev))
        extra = sorted(set(ev) - EVENT_FIELDS)
        report.add(FAIL, "event-shape", f"fields missing {missing} or unexpected {extra}", i)
        return False
    problems = []
    if ev["schema"] != SCHEMA_TAG:
        problems.append("schema tag")
    if type(ev["seq"]) is not int:
        problems.append("seq")
    if ev["type"] not in EVENT_TYPES:
        problems.append("type")
    for name in ("prev_hash", "event_hash"):
        if not isinstance(ev[name], str) or not HEX64.match(ev[name]):
            problems.append(name)
    if not isinstance(ev["signature"], str) or not HEX128.match(ev["signature"]):
        problems.append("signature")
    actor = ev["actor"]
    if not (isinstance(actor, dict) and set(actor) == {"user_id", "key_id"}
            and isinstance(actor["user_id"], str) and isinstance(actor["key_id"], str)
            and KEY_ID.match(actor["key_id"])):
        problems.append("actor")
    if not isinstance(ev["params"], dict):
        problems.append("params")
    for name in ("inputs", "outputs"):
        refs = ev[name]
        if not isinstance(refs, list) or not all(
            isinstance(r, dict) and set(r) == {"sha256", "role"} and isinstance(r["sha256"], str)
            and HEX64.match(r["sha256"]) and isinstance(r["role"], str) for r in refs
        ):
            problems.append(name)
    if not isinstance(ev["time_utc"], str) or _parse_time(ev["time_utc"]) is None:
        problems.append("time_utc")
    if problems:
        report.add(FAIL, "event-shape", f"malformed fields: {', '.join(problems)}", i)
        return False
    return True


def _parse_time(value: str) -> datetime | None:
    if len(value) != 24 or not value.endswith("Z"):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@dataclass
class _Key:
    user_id: str
    from_seq: int
    revoked_at: int | None = None


def _check_anchor_token(params: dict[str, Any], message: bytes, tsa_roots: list[Any], seq: int, report: Report) -> bool:
    """Return True only if the token covers ``message`` and its signature verifies against ``tsa_roots``."""
    try:
        import rfc3161_client
    except ImportError:
        report.add(WARN, "anchor-unchecked", "rfc3161-client is not installed, so the time-stamp token was not checked", seq)
        return False
    try:
        raw = base64.b64decode(params["token_b64"], validate=True)
        response = rfc3161_client.decode_timestamp_response(raw)
    except Exception as exc:  # malformed base64 or DER
        report.add(FAIL, "anchor-token", f"time-stamp token cannot be decoded: {exc}", seq)
        return False
    if int(response.status) not in (0, 1):
        report.add(FAIL, "anchor-token", f"time-stamp authority did not grant the request (status {int(response.status)})", seq)
        return False
    imprint = response.tst_info.message_imprint
    if imprint.message not in (hashlib.sha256(message).digest(), hashlib.sha512(message).digest()):
        report.add(FAIL, "anchor-imprint", "time-stamp token covers different data from this checkpoint", seq)
        return False
    gen_time = response.tst_info.gen_time
    if tsa_roots:
        try:
            builder = rfc3161_client.VerifierBuilder()
            for root in tsa_roots:
                builder = builder.add_root_certificate(root)
            builder.build().verify_message(response, message)
        except Exception as exc:
            report.add(FAIL, "anchor-signature", f"time-stamp token signature does not verify against the supplied roots: {exc}", seq)
            return False
        report.add(INFO, "anchor-verified", f"checkpoint time-stamped at {gen_time.isoformat()} and signature verified", seq)
        return True
    report.add(WARN, "anchor-signature-unchecked",
               f"token covers this checkpoint (stamped {gen_time.isoformat()}), but no trusted TSA root was supplied, "
               "so its signature was not verified and the checkpoint is not counted as anchored", seq)
    return False


def verify_events(events: list[dict[str, Any]], report: Report, tsa_roots: list[Any] | None = None,
                  log_keys: dict[str, str] | None = None) -> dict[str, Any]:
    """Check chain, signatures, keys, object references, checkpoints and anchors."""
    tsa_roots = tsa_roots or []
    keys: dict[str, _Key] = {}
    hashes: list[str] = []          # recomputed hashes, used for chaining and checkpoints
    created: dict[str, dict[str, Any]] = {}
    tombstoned: dict[str, int] = {}
    checkpoints: dict[int, str] = {}
    anchored_size = 0
    case_id = None
    event_ids: set[str] = set()
    last_time: datetime | None = None
    chain_ok = True
    pending_handoff: tuple[int, Any] | None = None
    transfer_ids: set[Any] = set()
    last_transfer_out: dict[str, Any] | None = None
    book = RoleBook()

    for i, ev in enumerate(events):
        if not ev or not _shape_ok(ev, i, report):
            chain_ok = False
            hashes.append("")
            continue
        seq = ev["seq"]
        if seq != i:
            report.add(FAIL, "seq-gap", f"expected sequence number {i}, found {seq}", i)
            chain_ok = False
        if case_id is None:
            case_id = ev["case_id"]
        elif ev["case_id"] != case_id:
            report.add(FAIL, "case-mismatch", f"event belongs to case {ev['case_id']}", i)
        if ev["event_id"] in event_ids:
            report.add(FAIL, "duplicate-event-id", f"event_id {ev['event_id']} repeats", i)
        event_ids.add(ev["event_id"])

        expected_prev = GENESIS_PREV_HASH if i == 0 else hashes[i - 1]
        if ev["prev_hash"] != expected_prev:
            report.add(FAIL, "chain-break", "prev_hash does not match the previous event's hash", i)
            chain_ok = False
        try:
            recomputed = compute_event_hash(ev)
        except CanonicalisationError as exc:
            report.add(FAIL, "not-canonical", str(exc), i)
            hashes.append("")
            chain_ok = False
            continue
        hashes.append(recomputed)
        if recomputed != ev["event_hash"]:
            report.add(FAIL, "hash-mismatch", "event content does not match its recorded hash (altered after writing)", i)
            chain_ok = False

        t = _parse_time(ev["time_utc"])
        if last_time is not None and t is not None and t < last_time:
            report.add(WARN, "clock-backwards", f"time {ev['time_utc']} is earlier than the previous event", i)
        last_time = t if t is not None else last_time

        etype, params, actor = ev["type"], ev["params"], ev["actor"]

        # --- custody: after a handoff, only the matching receipt or an abort may follow
        if pending_handoff is not None:
            out_seq, tid = pending_handoff
            pending_handoff = None
            if etype == "transfer.in" and params.get("transfer_id") == tid:
                if params.get("source_event_hash") != hashes[out_seq]:
                    report.add(FAIL, "transfer-mismatch", "receipt names a different source event than the handoff before it", i)
            elif etype == "transfer.abort" and params.get("transfer_id") == tid:
                pass
            else:
                report.add(FAIL, "write-after-handoff",
                           f"event recorded after custody was handed off at event {out_seq} without a matching receipt", i)
        elif etype in ("transfer.in", "transfer.abort"):
            report.add(FAIL, "transfer-unmatched", f"{etype} does not immediately follow a matching handoff", i)
        if etype == "transfer.out":
            tid = params.get("transfer_id")
            if tid in transfer_ids:
                report.add(FAIL, "transfer-duplicate", "transfer identifier used twice", i)
            transfer_ids.add(tid)
            last_transfer_out = {"seq": i, "transfer_id": tid, "mode": params.get("mode"), "event_hash": recomputed}
            if params.get("mode") == "handoff":
                pending_handoff = (i, tid)

        # --- signer and key registry
        if i == 0:
            if etype != "case.create":
                report.add(FAIL, "genesis", "the first event must be case.create", i)
            elif not isinstance(params.get("public_key"), str) or key_id_for(params["public_key"]) != actor["key_id"]:
                report.add(FAIL, "genesis", "case.create must be signed by the key it introduces", i)
            elif params.get("user_id") != actor["user_id"]:
                report.add(FAIL, "genesis", "case.create user_id differs from the actor", i)
            else:
                keys[actor["key_id"]] = _Key(actor["user_id"], 0)
        elif etype == "case.create":
            report.add(FAIL, "genesis", "case.create may only appear as the first event", i)

        signer = keys.get(actor["key_id"])
        if signer is None:
            report.add(FAIL, "unknown-key", f"signing key {actor['key_id']} was never introduced", i)
        else:
            if signer.from_seq > i or (signer.revoked_at is not None and i > signer.revoked_at):
                report.add(FAIL, "key-inactive", f"signing key was not active at this event", i)
            if signer.user_id != actor["user_id"]:
                report.add(FAIL, "actor-mismatch", f"key belongs to {signer.user_id}, not {actor['user_id']}", i)
            if not verify_signature(actor["key_id"].split(":", 1)[1], signing_message(recomputed), ev["signature"]):
                report.add(FAIL, "bad-signature", "signature does not verify", i)

        # --- roles: what the signer was allowed to record, then any change the event makes
        if signer is not None and i > 0:
            why = book.denied(ev, {k: v.user_id for k, v in keys.items()})
            if why:
                report.add(FAIL, "role-denied", why, i)
        problem = book.apply(ev)
        if problem:
            report.add(FAIL, "role-invalid", problem, i)

        if etype == "key.create":
            pk = params.get("public_key")
            if not isinstance(pk, str) or not HEX64.match(pk):
                report.add(FAIL, "key-create", "malformed public key", i)
            elif key_id_for(pk) in keys:
                report.add(FAIL, "key-create", "key was already introduced (keys cannot be reintroduced)", i)
            elif not isinstance(params.get("user_id"), str):
                report.add(FAIL, "key-create", "missing user_id", i)
            else:
                keys[key_id_for(pk)] = _Key(params["user_id"], i + 1)
        elif etype == "key.revoke":
            target = keys.get(params.get("key_id"))
            if target is None:
                report.add(FAIL, "key-revoke", "revoked key was never introduced", i)
            elif target.revoked_at is not None:
                report.add(FAIL, "key-revoke", "key was already revoked", i)
            else:
                target.revoked_at = i

        # --- object references
        def live(sha: str) -> bool:
            return sha in created and sha not in tombstoned

        if etype in ("ingest", "derive"):
            if not ev["outputs"]:
                report.add(FAIL, "no-output", f"{etype} event records no output", i)
            for ref in ev["outputs"]:
                created.setdefault(ref["sha256"], {"seq": i, "params": params if etype == "ingest" else None})
                if ref["sha256"] in tombstoned:
                    report.add(WARN, "recreated", "object re-acquired after it was tombstoned", i)
                    tombstoned.pop(ref["sha256"])
        if etype in ("derive", "view", "tombstone", "object.export"):
            if not ev["inputs"]:
                report.add(FAIL, "no-input", f"{etype} event names no input", i)
            for ref in ev["inputs"]:
                if not live(ref["sha256"]):
                    report.add(FAIL, "dangling-ref", f"{etype} refers to object {ref['sha256'][:12]}... which is not live", i)
        if etype == "tombstone":
            for ref in ev["inputs"]:
                tombstoned[ref["sha256"]] = i

        # --- checkpoints and anchors
        if etype == "checkpoint":
            size, root = params.get("tree_size"), params.get("root")
            if size != i:
                report.add(FAIL, "checkpoint-size", f"checkpoint at event {i} must cover exactly {i} events, claims {size}", i)
            elif "" in hashes[:i] or tree_hash([bytes.fromhex(h) for h in hashes[:i]]).hex() != root:
                report.add(FAIL, "checkpoint-root", "checkpoint root does not match the preceding events", i)
            else:
                checkpoints[i] = root
        elif etype == "anchor":
            cp_seq, root = params.get("checkpoint_seq"), params.get("root")
            if cp_seq not in checkpoints or checkpoints[cp_seq] != root:
                report.add(FAIL, "anchor-target", "anchor does not refer to a valid earlier checkpoint", i)
            elif params.get("status") == "failed":
                report.add(WARN, "anchor-failed", f"anchoring of checkpoint {cp_seq} failed: {params.get('error', '')}", i)
            elif params.get("status") == "ok" and isinstance(params.get("token_b64"), str) and \
                    str(params.get("provider", "")).startswith("transparency:"):
                try:
                    receipt = strict_loads(base64.b64decode(params["token_b64"], validate=True).decode("utf-8"))
                except (ValueError, StrictJSONError, UnicodeDecodeError):
                    receipt = None
                outcome, why = check_receipt(receipt, anchor_message(case_id, cp_seq, root), log_keys)
                if outcome == "ok":
                    report.add(INFO, "receipt-verified", f"checkpoint {cp_seq} is in transparency log {receipt['log_id'][:24]}...", i)
                    anchored_size = max(anchored_size, cp_seq)
                elif outcome == "unchecked":
                    report.add(WARN, "receipt-unchecked", why, i)
                else:
                    report.add(FAIL, "receipt-invalid", why, i)
            elif params.get("status") == "ok" and isinstance(params.get("token_b64"), str) and \
                    str(params.get("provider", "")).startswith("opentimestamps"):
                report.add(WARN, "anchor-ots-unchecked", "an OpenTimestamps proof is recorded; this verifier does not read its "
                                                         "format: check it with the ots tool (ots verify)", i)
            elif params.get("status") == "ok" and isinstance(params.get("token_b64"), str):
                if _check_anchor_token(params, anchor_message(case_id, cp_seq, root), tsa_roots, i, report):
                    anchored_size = max(anchored_size, cp_seq)
            else:
                report.add(FAIL, "anchor-shape", "anchor has neither a token nor a failure status", i)

    active = [k for k, v in keys.items() if v.revoked_at is None]
    report.facts.update(
        {
            "case_id": case_id,
            "events": len(events),
            "genesis_key": events[0].get("actor", {}).get("key_id") if events and events[0] else None,
            "keys_introduced": len(keys),
            "keys_active": len(active),
            "checkpoints": len(checkpoints),
            "anchored_events": anchored_size,
            "unanchored_events": len(events) - anchored_size,
            "objects_created": len(created),
            "objects_tombstoned": len(tombstoned),
            "custody_state": "handed_off" if pending_handoff is not None else "active",
        }
    )
    if events and not active:
        report.add(INFO, "no-active-key", "every key has been revoked; the case can no longer be extended")
    if events:
        report.add(INFO, "unanchored-tail",
                   f"{len(events) - anchored_size} event(s) after the last verified anchor are protected only by the hash chain and signatures")
    return {
        "hashes": hashes,
        "roles": {u: sorted(r) for u, r in book.roles.items()},
        "created": created,
        "tombstoned": tombstoned,
        "chain_ok": chain_ok,
        "case_id": case_id,
        "keys": {k: {"user_id": v.user_id, "from_seq": v.from_seq, "revoked_at": v.revoked_at} for k, v in keys.items()},
        "custody_state": "handed_off" if pending_handoff is not None else "active",
        "pending_transfer": pending_handoff[1] if pending_handoff is not None else None,
        "last_transfer_out": last_transfer_out,
        "last_event_seq": len(events) - 1,
    }


def _file_sha256(path: Path) -> tuple[str, str, int]:
    h, h3, size = hashlib.sha256(), hashlib.sha3_256(), 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
            h3.update(chunk)
            size += len(chunk)
    return h.hexdigest(), h3.hexdigest(), size


def verify_reviews(events: list[dict[str, Any]], state: dict[str, Any], read: Any, report: Report) -> None:
    """Four-eyes rule: every claim made final cites an approving review of the version it supersedes,
    signed by a live key of a user other than the claim's author. ``read(sha)`` returns an object's bytes
    or None when the object is not available (as in an export that withholds it)."""
    keys = state["keys"]

    def load(sha: str) -> dict[str, Any] | None:
        data = read(sha)
        if data is None:
            return None
        try:
            return strict_loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, StrictJSONError):
            return None
    claims: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}       # claim id -> (record, event)
    reviews: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}      # object sha -> (record, event)
    unavailable: set[str] = set()
    for ev in events:
        if not ev or ev.get("type") != "derive":
            continue
        for out in ev.get("outputs") or []:
            role = out.get("role")
            if role not in ("claim", "review"):
                continue
            rec = load(out["sha256"])
            if rec is None:
                unavailable.add(out["sha256"])
            if rec is None:
                report.add(WARN, "review-unchecked", f"{role} object {out['sha256'][:12]}... is not available, so the four-eyes rule was not checked for it", ev["seq"])
                continue
            if role == "claim":
                claims[rec.get("id")] = (rec, ev)
            else:
                reviews[out["sha256"]] = (rec, ev)
                if ev["actor"]["user_id"] != rec.get("reviewer") and not rec.get("supersedes"):
                    report.add(FAIL, "review-signer", "a review is signed by someone other than the reviewer it names", ev["seq"])
    for cid, (rec, ev) in claims.items():
        if rec.get("status") != "final":
            continue
        prev = claims.get(rec.get("supersedes") or "")
        cited = [reviews[i["sha256"]] for i in ev.get("inputs") or [] if i["sha256"] in reviews]
        good = False
        for rv, rev_ev in cited:
            kid = rev_ev["actor"]["key_id"]
            k = keys.get(kid, {})
            revoked = k.get("revoked_at")
            if (rv.get("outcome") == "approved" and prev is not None and rv.get("claim_id") == prev[0].get("id")
                    and rev_ev["actor"]["user_id"] == rv.get("reviewer") and rv.get("reviewer") != rec.get("author")
                    and k.get("user_id") == rv.get("reviewer") and (revoked is None or revoked > ev["seq"])):
                good = True
        approvers = {rv.get("reviewer") for rv, _ in cited if rv.get("outcome") == "approved"}
        if good and ev["actor"]["user_id"] in approvers:
            report.add(FAIL, "finalised-by-reviewer", f"claim {cid} was made final by the person who approved it", ev["seq"])
        if not good and (prev is None or any(i["sha256"] in unavailable for i in ev.get("inputs") or [])):
            report.add(WARN, "four-eyes-unchecked", f"claim {cid} is final, but the claim version or review it rests on is not "
                       "available here, so the four-eyes rule could not be checked", ev["seq"])
        elif not good:
            report.add(FAIL, "four-eyes", f"claim {cid} was made final without an approving review of its previous version by another person", ev["seq"])


BUNDLE_FORMAT = "geoworkosint/export-bundle/v1"


def _manifest_shape(m: dict[str, Any]) -> str | None:
    """What is wrong with the shape of a bundle manifest, before any of it is trusted (None if nothing)."""
    files = m.get("files") or {}
    if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        return "files must map paths to hashes"
    for key in ("ledger", "objects"):
        if not isinstance(m.get(key) or {}, dict):
            return f"{key} must be an object"
    objs = m.get("objects") or {}
    for key in ("included", "withheld"):
        if not isinstance(objs.get(key) or [], list) or not all(isinstance(x, str) for x in objs.get(key) or []):
            return f"objects.{key} must be a list of hashes"
    return None


def verify_bundle(bundle_dir: Path | str, tsa_roots: list[Any] | None = None, log_keys: dict[str, str] | None = None) -> Report:
    """Check an export bundle: its manifest, the ledger it carries, the inclusion proofs, the objects
    supplied and the four-eyes rule. Objects the manifest lists as withheld may be absent."""
    bundle_dir = Path(bundle_dir)
    report = Report(str(bundle_dir))
    if bundle_dir.is_file():
        report.add(FAIL, "bundle-is-file", "this is a file, not a bundle folder: unzip an export bundle first; a case hand-off file "
                                           "is not an export bundle and is checked by importing it")
        return report
    mpath = bundle_dir / "manifest.json"
    if not mpath.is_file():
        report.add(FAIL, "no-manifest", "manifest.json is missing")
        return report
    try:
        manifest = strict_loads(mpath.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError, StrictJSONError) as exc:
        report.add(FAIL, "manifest-unreadable", f"manifest.json cannot be read: {exc}")
        return report
    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        fmt = manifest.get("format") if isinstance(manifest, dict) else type(manifest).__name__
        report.add(FAIL, "manifest-format", f"unknown bundle format {fmt!r}")
        return report
    problem = _manifest_shape(manifest)
    if problem:
        report.add(FAIL, "manifest-format", f"manifest.json is malformed: {problem}")
        return report
    listed = manifest.get("files") or {}
    for rel, sha in sorted(listed.items()):
        path = bundle_dir.joinpath(*rel.split("/"))
        if ".." in rel.split("/") or not path.is_file():
            report.add(FAIL, "bundle-file-missing", f"{rel} is listed in the manifest but absent")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            report.add(FAIL, "bundle-file-altered", f"{rel} does not match the hash in the manifest")
    for path in sorted(p for p in bundle_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(bundle_dir).as_posix()
        if rel != "manifest.json" and rel not in listed and "__pycache__" not in rel:
            report.add(WARN, "bundle-extra-file", f"{rel} is in the bundle but not in the manifest")

    events = load_jsonl(bundle_dir / "ledger" / "events.jsonl", report)
    if not events:
        report.add(FAIL, "no-ledger", "the bundle carries no ledger")
        return report
    state = verify_events(events, report, tsa_roots, log_keys)
    led = manifest.get("ledger") or {}
    if state["case_id"] != manifest.get("case_id"):
        report.add(FAIL, "case-mismatch", "the ledger belongs to a different case than the manifest names")
    if led.get("head_hash") != state["hashes"][-1] or led.get("events") != len(events):
        report.add(FAIL, "head-mismatch", "the ledger's head is not the one the manifest names")

    created, tombstoned = state["created"], state["tombstoned"]
    objs = manifest.get("objects") or {}
    included, withheld = set(objs.get("included") or []), set(objs.get("withheld") or [])
    proofs = {}
    ppath = bundle_dir / "ledger" / "proofs.json"
    if ppath.is_file():
        try:
            proofs = {p["sha256"]: p for p in strict_loads(ppath.read_text(encoding="utf-8")).get("proofs", [])}
        except (UnicodeDecodeError, ValueError, StrictJSONError, KeyError, TypeError):
            report.add(FAIL, "proofs-unreadable", "ledger/proofs.json cannot be read")
    size, root = led.get("tree_size"), led.get("root")
    cp_seq = led.get("checkpoint_seq")
    if not (isinstance(cp_seq, int) and 0 <= cp_seq < len(events) and events[cp_seq].get("type") == "checkpoint"
            and events[cp_seq]["params"].get("tree_size") == size and events[cp_seq]["params"].get("root") == root):
        report.add(FAIL, "proof-checkpoint", "the manifest's checkpoint is not a checkpoint event of this ledger")
    for sha in sorted(included):
        if sha not in created:
            report.add(FAIL, "object-unrecorded", f"object {sha[:12]}... is supplied but no event records it")
            continue
        path = bundle_dir / "objects" / sha
        if not path.is_file():
            report.add(FAIL, "object-missing", f"object {sha[:12]}... is listed as included but absent")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            report.add(FAIL, "object-altered", f"object {sha[:12]}... no longer matches its hash")
        pr = proofs.get(sha)
        seq = created[sha]["seq"]
        if pr is None or pr.get("event_seq") != seq or not isinstance(size, int) or not isinstance(root, str) or seq >= size or not \
                verify_inclusion(seq, size, bytes.fromhex(state["hashes"][seq]), [bytes.fromhex(x) for x in pr.get("proof", [])], bytes.fromhex(root)):
            report.add(FAIL, "inclusion-proof", f"object {sha[:12]}...: its event's inclusion proof does not verify", seq)
    for sha in sorted(set(created) - included - set(tombstoned)):
        if sha not in withheld:
            report.add(WARN, "object-unlisted", f"object {sha[:12]}... is neither supplied nor listed as withheld")
    if withheld:
        report.add(INFO, "objects-withheld", f"{len(withheld)} object(s) recorded in the ledger are withheld from this bundle")

    def read(sha: str) -> bytes | None:
        path = bundle_dir / "objects" / sha
        return path.read_bytes() if sha in included and path.is_file() else None
    verify_reviews(events, state, read, report)
    if not any(f.level == FAIL for f in report.findings):
        report.add(PASS, "ok", "manifest, ledger, inclusion proofs, supplied objects and reviews are consistent")
    return report


def verify_vault(case_dir: Path, state: dict[str, Any], report: Report, decrypt: Any = None) -> None:
    created, tombstoned = state["created"], state["tombstoned"]
    referenced = set(created)
    encrypted = (case_dir / "vault" / "encryption.json").is_file()
    unchecked = 0
    for sha, info in sorted(created.items()):
        path = case_dir.joinpath(*object_relpath(sha))
        if sha in tombstoned:
            if path.exists():
                report.add(WARN, "tombstone-not-applied", f"object {sha[:12]}... was tombstoned but is still present", tombstoned[sha])
            continue
        if not path.is_file():
            report.add(FAIL, "object-missing", f"object {sha[:12]}... is missing from the vault", info["seq"])
            continue
        if encrypted:
            if decrypt is None:
                unchecked += 1
                continue
            try:
                plain = decrypt(path.read_bytes())
            except Exception:
                report.add(FAIL, "object-undecryptable", f"object {sha[:12]}... cannot be decrypted with the case's key", info["seq"])
                continue
            actual, actual3, size = hashlib.sha256(plain).hexdigest(), hashlib.sha3_256(plain).hexdigest(), len(plain)
        else:
            actual, actual3, size = _file_sha256(path)
        if actual != sha:
            report.add(FAIL, "object-altered", f"object {sha[:12]}... no longer matches its hash", info["seq"])
            continue
        params = info["params"]
        if params is not None:
            if params.get("size_bytes") != size:
                report.add(FAIL, "object-size", f"object {sha[:12]}... size differs from the ingest record", info["seq"])
            if params.get("sha3_256") not in (None, actual3):
                report.add(FAIL, "object-sha3", f"object {sha[:12]}... SHA3-256 differs from the ingest record", info["seq"])
    if unchecked:
        report.add(WARN, "vault-encrypted", f"{unchecked} object(s) are encrypted at rest and were checked for presence only; "
                                             "verify with the case's key, or check an export bundle, to check their contents")
    root = case_dir.joinpath(*VAULT_OBJECTS)
    if root.is_dir():
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            name = path.name
            if not HEX64.match(name) or path.relative_to(case_dir).parts != object_relpath(name):
                report.add(WARN, "vault-stray-file", f"unexpected file in vault: {path.relative_to(case_dir)}")
            elif name not in referenced:
                report.add(WARN, "vault-unlogged-object", f"object {name[:12]}... is in the vault but no event records its acquisition")


ALLOWED_TOP_LEVEL = {"ledger", "vault", COPY_NOTICE}
ALLOWED_LEDGER_FILES = {LEDGER_DB[-1], LEDGER_JSONL[-1], "server.json"}


def verify_layout(case_dir: Path, state: dict[str, Any], report: Report) -> None:
    """Check the case folder holds nothing unexpected, and check copy notices."""
    for entry in sorted(case_dir.iterdir()):
        if entry.name not in ALLOWED_TOP_LEVEL:
            report.add(WARN, "case-stray-file", f"unexpected item in case folder: {entry.name}")
    ledger_dir = case_dir / LEDGER_DB[0]
    if ledger_dir.is_dir():
        for entry in sorted(ledger_dir.iterdir()):
            if entry.name.endswith("-journal"):
                report.add(WARN, "ledger-journal", "a database journal is present: a write was interrupted or is in progress")
            elif entry.name not in ALLOWED_LEDGER_FILES:
                report.add(WARN, "case-stray-file", f"unexpected item in ledger folder: {entry.name}")
    notice_path = case_dir / COPY_NOTICE
    if notice_path.is_file():
        try:
            notice = strict_loads(notice_path.read_text(encoding="utf-8"))
        except (StrictJSONError, ValueError, UnicodeDecodeError) as exc:
            report.add(FAIL, "copy-notice", f"copy notice cannot be read: {exc}")
            return
        last = state.get("last_transfer_out")
        if (last is None or last["mode"] != "copy" or last["transfer_id"] != notice.get("transfer_id")
                or last["event_hash"] != notice.get("source_event_hash")):
            report.add(FAIL, "copy-notice", "copy notice does not match a copy event in this ledger")
        elif last["seq"] != state["last_event_seq"]:
            report.add(FAIL, "copy-written-to",
                       f"this is a read-only copy taken at event {last['seq']}, but {state['last_event_seq'] - last['seq']} event(s) were recorded in it afterwards")
        else:
            report.add(INFO, "read-only-copy", f"read-only copy taken at event {last['seq']} (transfer {last['transfer_id']})")
        report.facts["copy_of_transfer"] = notice.get("transfer_id")


def compare_ledgers(dir_a: Path | str, dir_b: Path | str) -> dict[str, Any]:
    """Relationship between two copies of a case ledger: identical, prefix, fork or unrelated."""
    ra, rb = Report(str(dir_a)), Report(str(dir_b))
    ea = load_sqlite(Path(dir_a).joinpath(*LEDGER_DB), ra) or load_jsonl(Path(dir_a).joinpath(*LEDGER_JSONL), ra) or []
    eb = load_sqlite(Path(dir_b).joinpath(*LEDGER_DB), rb) or load_jsonl(Path(dir_b).joinpath(*LEDGER_JSONL), rb) or []
    if not ea or not eb or ea[0].get("case_id") != eb[0].get("case_id") or ea[0].get("event_hash") != eb[0].get("event_hash"):
        return {"relation": "unrelated"}
    n = min(len(ea), len(eb))
    for i in range(n):
        if ea[i].get("event_hash") != eb[i].get("event_hash"):
            return {"relation": "fork", "diverges_at": i, "length_a": len(ea), "length_b": len(eb)}
    if len(ea) == len(eb):
        return {"relation": "identical", "length": n}
    return {"relation": "a_prefix_of_b" if len(ea) < len(eb) else "b_prefix_of_a", "length_a": len(ea), "length_b": len(eb)}


def verify_witnesses(hashes: list[str], witnesses: list[tuple[int, str]], report: Report) -> None:
    """Check the log against checkpoint roots held outside the case directory."""
    for size, root in witnesses:
        if size > len(hashes):
            report.add(FAIL, "witness-truncated", f"external witness covers {size} events but the log has only {len(hashes)} (truncated?)")
        elif "" in hashes[:size] or tree_hash([bytes.fromhex(h) for h in hashes[:size]]).hex() != root:
            report.add(FAIL, "witness-mismatch", f"the first {size} events do not match the external witness root (history rewritten?)")
        else:
            report.add(INFO, "witness-ok", f"the first {size} events match the external witness")


def verify_case(case_dir: Path | str, witnesses: list[tuple[int, str]] | None = None,
                tsa_roots: list[Any] | None = None, decrypt: Any = None, log_keys: dict[str, str] | None = None) -> Report:
    """Verify a case folder. ``decrypt(stored_bytes) -> bytes`` is given by software holding the key of an
    encrypted vault; without it, encrypted objects are checked for presence only."""
    case_dir = Path(case_dir)
    report = Report(str(case_dir))
    db_events = load_sqlite(case_dir.joinpath(*LEDGER_DB), report)
    jl_events = load_jsonl(case_dir.joinpath(*LEDGER_JSONL), report)
    if db_events is None and jl_events is None:
        report.add(FAIL, "no-ledger", "no ledger database or mirror found")
        return report
    if db_events is None and (case_dir / "ledger" / "server.json").is_file():
        report.add(INFO, "server-ledger", "the ledger's primary record is held in a database server; verifying its mirror in this folder")
    elif db_events is None:
        report.add(WARN, "no-database", "ledger database missing; verifying the JSON Lines mirror only")
    if jl_events is None:
        report.add(WARN, "no-mirror", "JSON Lines mirror missing; verifying the database only")
    primary = db_events if db_events is not None else jl_events
    assert primary is not None
    if not primary:
        report.add(FAIL, "empty-ledger", "the ledger contains no events")
        return report

    if db_events is not None and jl_events is not None:
        common = min(len(db_events), len(jl_events))
        for i in range(common):
            if db_events[i] != jl_events[i]:
                report.add(FAIL, "mirror-divergence", "database and mirror disagree", i)
        if len(jl_events) < len(db_events):
            report.add(WARN, "mirror-behind", f"mirror lacks the last {len(db_events) - len(jl_events)} event(s) held in the database")
        elif len(jl_events) > len(db_events):
            report.add(FAIL, "mirror-ahead", f"mirror holds {len(jl_events) - len(db_events)} event(s) absent from the database")

    state = verify_events(primary, report, tsa_roots, log_keys)
    verify_vault(case_dir, state, report, decrypt)
    verify_layout(case_dir, state, report)
    encrypted = (case_dir / "vault" / "encryption.json").is_file()

    def read(sha: str) -> bytes | None:
        path = case_dir.joinpath(*object_relpath(sha))
        if not path.is_file() or sha in state["tombstoned"]:
            return None
        if encrypted:
            if decrypt is None:
                return None
            try:
                return decrypt(path.read_bytes())
            except Exception:
                return None
        return path.read_bytes()
    verify_reviews(primary, state, read, report)
    if witnesses:
        verify_witnesses(state["hashes"], witnesses, report)
    if not any(f.level == FAIL for f in report.findings):
        report.add(PASS, "ok", "hash chain, signatures, checkpoints and stored objects are consistent")
    return report


def verify_object_provenance(dest_dir: Path | str, source_dirs: list[Path | str]) -> Report:
    """Check that objects received from other cases match the exports recorded there."""
    report = Report(str(dest_dir))
    scratch = Report(str(dest_dir))
    dest_events = load_sqlite(Path(dest_dir).joinpath(*LEDGER_DB), scratch) or []
    exports: dict[str, dict[str, Any]] = {}
    for src in source_dirs:
        for ev in load_sqlite(Path(src).joinpath(*LEDGER_DB), Report(str(src))) or []:
            if ev and ev.get("type") == "object.export":
                exports[ev["event_hash"]] = ev
    for ev in dest_events:
        prov = ev.get("params", {}).get("provenance") if ev and ev.get("type") == "ingest" else None
        if not prov:
            continue
        exp = exports.get(prov.get("export_event_hash"))
        sha = ev["outputs"][0]["sha256"]
        if exp is None:
            report.add(WARN, "provenance-unchecked", f"object {sha[:12]}... names an export event not found in the cases supplied", ev["seq"])
        elif (exp["case_id"] != prov.get("case_id") or exp["params"].get("transfer_id") != prov.get("transfer_id")
              or exp["params"].get("destination_case_id") != ev["case_id"]
              or sha not in {i["sha256"] for i in exp["inputs"]}):
            report.add(FAIL, "provenance-mismatch", f"object {sha[:12]}... does not match the export it names", ev["seq"])
        else:
            report.add(INFO, "provenance-ok", f"object {sha[:12]}... matches export {prov['transfer_id']}", ev["seq"])
    return report


def _parse_witness(value: str) -> tuple[int, str]:
    size, _, root = value.partition(":")
    if not size.isdigit() or not HEX64.match(root):
        raise argparse.ArgumentTypeError("witness must be SIZE:ROOT with a 64-hex-digit root")
    return int(size), root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="geoworkosint-verify", description=__doc__.split("\n\n")[0])
    parser.add_argument("case_dir", help="a case directory, or with --bundle an export bundle")
    parser.add_argument("--bundle", action="store_true", help="check an export bundle instead of a case")
    parser.add_argument("--witness", action="append", type=_parse_witness, default=[],
                        help="externally held checkpoint as SIZE:ROOT (repeatable)")
    parser.add_argument("--tsa-root", action="append", default=[], help="PEM file of a trusted time-stamping root (repeatable)")
    parser.add_argument("--log-key", action="append", default=[],
                        help="public key (64 hex digits) of a trusted transparency log (repeatable)")
    parser.add_argument("--json", help="also write the report as JSON to this path")
    args = parser.parse_args(argv)
    logs = {}
    for k in args.log_key:
        if not HEX64.match(k.strip().lower()):
            parser.error("a log key is 64 hexadecimal digits")
        logs[key_id_for(k.strip().lower())] = k.strip().lower()
    roots = []
    if args.tsa_root:
        from cryptography import x509

        for path in args.tsa_root:
            roots.append(x509.load_pem_x509_certificate(Path(path).read_bytes()))
    report = (verify_bundle(args.case_dir, roots, logs) if args.bundle
              else verify_case(args.case_dir, args.witness, roots, log_keys=logs))
    print(report.to_text())
    if args.json:
        Path(args.json).write_text(report.to_json(), encoding="utf-8")
    return {PASS: 0, WARN: 2, FAIL: 1}[report.outcome]
