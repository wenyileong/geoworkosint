"""Four-eyes review (REVIEW-01): a second person must approve a claim before it is final.

A review is an immutable record (``review.schema.json``) stored as a derivative of the claim version it
reviews, signed by the reviewer's own key. The workflow:

1. the author drafts a claim and submits it (``under_review``);
2. a reviewer (another user, with a live key in the case) records a challenge and an outcome:
   ``approved``, ``changes_requested`` or ``rejected``;
3. the author may answer a challenge: a new version of the review carrying the response, signed by the
   author, superseding the reviewer's version (the challenge is never edited);
4. the author revises the claim (back to ``draft``, then submitted again), or
5. once the *current* version of the claim has an approving review by someone other than its author,
   ``finalise`` records the final version, citing that review as an input.

The standalone verifier checks the same rule from the ledger alone (a final claim's event must cite an
approving review of the version it supersedes, signed by a key of a different user).
"""

from __future__ import annotations

import json
import uuid

from geoworkosint_verifier.canonical import canonicalize

from ..case import new_event_id
from ..inventory import load_events
from ..schemas import errors
from .claims import TOOL, ClaimError, latest, revise_claim

REVIEW_FORMAT = "geoworkosint/review/v1"
OUTCOMES = ("approved", "changes_requested", "rejected")


def _reviews(case_dir) -> list[tuple[dict, dict]]:
    from ..vault import Vault
    v = Vault(case_dir)
    out = []
    for ev in load_events(case_dir):
        for o in ev.get("outputs") or []:
            if o.get("role") == "review":
                out.append((ev, json.loads(v.read_verified(o["sha256"])) | {"_sha256": o["sha256"]}))
    return out


def reviews_of(case_dir, claim_record_id: str) -> list[dict]:
    """Current versions of the reviews of one claim version (responses folded in), oldest first."""
    current: dict[str, dict] = {}
    order: list[str] = []
    root: dict[str, str] = {}
    signed: dict[str, tuple[str, str]] = {}     # lineage -> (sha256, signer) of the reviewer's own version
    for ev, rec in _reviews(case_dir):
        first = root.get(rec["supersedes"], rec["id"]) if rec["supersedes"] else rec["id"]
        root[rec["id"]] = first
        if rec["claim_id"] != claim_record_id:
            continue
        if first not in current:
            order.append(first)
            signed[first] = (rec["_sha256"], ev["actor"]["user_id"])
        current[first] = {**{k: v for k, v in rec.items() if not k.startswith("_")}, "sha256": rec["_sha256"],
                          "event_id": ev["event_id"], "seq": ev["seq"], "time_utc": ev["time_utc"], "signed_by": ev["actor"]["user_id"],
                          "reviewer_sha256": signed[first][0], "reviewer_signed": signed[first][1] == rec["reviewer"]}
    return [current[k] for k in order]


def all_reviews(case_dir) -> list[dict]:
    """Every review version (for the report and the disclosure schedule)."""
    return [{**{k: v for k, v in rec.items() if not k.startswith("_")}, "sha256": rec["_sha256"], "event_id": ev["event_id"],
             "seq": ev["seq"], "time_utc": ev["time_utc"], "signed_by": ev["actor"]["user_id"]} for ev, rec in _reviews(case_dir)]


def _store(case, rec: dict, parents: list[str], action: str, justification: str, event_id: str) -> dict:
    errs = errors("review", rec)
    if errs:
        raise ClaimError("record_invalid", "; ".join(e.message for e in errs[:5]))
    ev = case.derive_many(parents, [(canonicalize({"format": REVIEW_FORMAT, **rec}), "review")], TOOL,
                          params={"action": action, "review_id": rec["id"], "claim_id": rec["claim_id"], "outcome": rec["outcome"]},
                          justification=justification, event_id=event_id)
    return {"review": rec, "sha256": ev["outputs"][0]["sha256"], "event": ev}


def review(case, claim_id: str, outcome: str, challenge: str, justification: str = "") -> dict:
    """The case's current operator reviews the current version of a claim."""
    cur = latest(case.case_dir, claim_id)
    if cur["status"] != "under_review":
        raise ClaimError("status_invalid", f"only a claim under review can be reviewed (this one is {cur['status']})")
    if case.signer.user_id == cur["author"]:
        raise ClaimError("same_person", "the author cannot review their own claim")
    if outcome not in OUTCOMES:
        raise ClaimError("outcome_invalid", f"outcome must be one of {OUTCOMES}")
    if outcome != "approved" and not challenge.strip():
        raise ClaimError("challenge_missing", "say what must change or why the claim is rejected")
    event_id = new_event_id()
    rec = {"id": f"rev_{uuid.uuid4().hex}", "case_id": case.case_id, "created_event_id": event_id, "supersedes": None,
           "claim_id": cur["id"], "reviewer": case.signer.user_id, "challenge": challenge, "response": "", "outcome": outcome}
    return _store(case, rec, [cur["sha256"]], f"review.{outcome}", justification or f"review: {outcome}", event_id)


def respond(case, review_id: str, response: str, justification: str = "") -> dict:
    """The claim's author answers a review; the reviewer's challenge and outcome are kept unchanged."""
    found = next(((ev, rec) for ev, rec in _reviews(case.case_dir) if rec["id"] == review_id), None)
    if found is None:
        raise ClaimError("review_unknown", "no such review")
    _, old = found
    if any(rec["supersedes"] == review_id for _, rec in _reviews(case.case_dir)):
        raise ClaimError("review_superseded", "answer the latest version of the review")
    claim = next((c for c in _claim_versions(case.case_dir) if c["id"] == old["claim_id"]), None)
    if claim is None or case.signer.user_id != claim["author"]:
        raise ClaimError("not_author", "only the claim's author answers a review")
    if not response.strip():
        raise ClaimError("response_missing", "the response is empty")
    event_id = new_event_id()
    rec = {**{k: v for k, v in old.items() if not k.startswith("_") and k != "format"}, "id": f"rev_{uuid.uuid4().hex}",
           "created_event_id": event_id, "supersedes": old["id"], "response": response}
    return _store(case, rec, [old["_sha256"]], "review.response", justification or "response to a review", event_id)


def _claim_versions(case_dir) -> list[dict]:
    from ..vault import Vault
    v = Vault(case_dir)
    out = []
    for ev in load_events(case_dir):
        for o in ev.get("outputs") or []:
            if o.get("role") == "claim":
                out.append(json.loads(v.read_verified(o["sha256"])))
    return out


def finalise(case, claim_id: str, justification: str = "") -> dict:
    """Mark a claim final, citing an approving review of its current version by another person."""
    cur = latest(case.case_dir, claim_id)
    if cur["status"] != "under_review":
        raise ClaimError("status_invalid", f"only a claim under review can be finalised (this one is {cur['status']})")
    revs = reviews_of(case.case_dir, cur["id"])
    if any(r["outcome"] == "rejected" for r in revs):
        raise ClaimError("review_rejected", "a review rejected this version of the claim")
    approving = [r for r in revs if r["outcome"] == "approved" and r["reviewer"] != cur["author"]]
    if not approving:
        raise ClaimError("review_required", "the current version has no approving review by another person")
    from ..inventory import key_users
    keys = key_users(case.case_dir)
    live = [r for r in approving if keys.get(r["reviewer"], {}).get("live") and r["reviewer_signed"]]
    if not live:
        raise ClaimError("reviewer_key_revoked", "the approving reviewer's key has since been revoked")
    me = case.signer.user_id
    if me == live[-1]["reviewer"]:
        raise ClaimError("reviewer_finalising", "the person who approved a claim may not also make it final")
    if me != cur["author"] and "case_lead" not in case.roles_of(me):
        raise ClaimError("not_author", "only the claim's author or a case lead may make it final")
    return revise_claim(case, cur["lineage"], status="final", justification=justification or "finalised after review",
                        _review_sha=live[-1]["reviewer_sha256"])
