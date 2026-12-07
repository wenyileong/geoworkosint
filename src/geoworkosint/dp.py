"""Data-protection tooling (DP-01): a lawful-basis record, a DPIA template, retention rules and their
enforcement, and redaction as derivatives with the originals restricted.

Everything here is recorded in the case's ledger:

* the lawful basis, as a ``config.change`` of ``dp_lawful_basis`` (who the controller is, the regime, the
  basis and the purpose, as the case lead states them: this module records them, it does not decide them);
* retention rules, as ``config.change`` of ``dp_retention``; :func:`retention_due` lists what has passed its
  period and :func:`apply_retention` removes it (tombstones, by a case lead, citing the rule);
* restriction, as ``config.change`` of ``dp_restricted``: restricted objects may be read, derived from or
  exported only by a case lead (checked when recording and by the standalone verifier);
* redaction, as a derivative of the original (role ``redacted``), so the redacted copy can be worked on and
  disclosed while the original is kept, restricted.

The DPIA template is a starting point drawn from the case: it must be completed, and checked against the
regulator's current guidance, by the controller.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from . import __version__
from .inventory import key_users, load_events

TOOL = {"name": "geoworkosint.dp", "version": __version__, "binary_sha256": None, "args": []}
KEPT_ROLES = ("claim", "review", "report")


class DPError(ValueError):
    pass


def _current(case_dir, key: str) -> Any:
    value = None
    for ev in load_events(case_dir):
        if ev["type"] == "config.change" and ev["params"].get("key") == key:
            value = ev["params"].get("new_value")
    return value


# --------------------------------------------------------------------------- lawful basis
def record_lawful_basis(case, *, controller: str, regime: str, basis: str, purpose: str,
                        special_categories: str = "", justification: str = "") -> dict:
    """Record (or replace) the lawful basis for processing personal data in this case."""
    for name, v in (("controller", controller), ("regime", regime), ("basis", basis), ("purpose", purpose)):
        if not isinstance(v, str) or not v.strip():
            raise DPError(f"{name} is required")
    new = {"controller": controller.strip(), "regime": regime.strip(), "basis": basis.strip(), "purpose": purpose.strip(),
           "special_categories": special_categories.strip()}
    return case.change_config("dp_lawful_basis", _current(case.case_dir, "dp_lawful_basis"), new,
                              justification or "lawful basis for processing personal data recorded")


def lawful_basis(case_dir) -> dict | None:
    return _current(case_dir, "dp_lawful_basis")


# --------------------------------------------------------------------------- retention
def set_retention(case, rules: list[dict], justification: str) -> dict:
    """Replace the retention rules. Each rule: ``{"role": ROLE or "*", "keep_days": N, "basis": TEXT}``; the
    period runs from the event that recorded the object. Claims, reviews and reports are never removed."""
    clean = []
    for r in rules:
        days = r.get("keep_days")
        if not isinstance(days, int) or days < 1 or not str(r.get("basis", "")).strip() or not str(r.get("role", "")).strip():
            raise DPError("each rule needs a role (or *), whole keep_days of at least 1, and a basis")
        if r["role"] in KEPT_ROLES:
            raise DPError(f"{r['role']} records are part of the reasoning record and are never removed")
        clean.append({"role": str(r["role"]), "keep_days": days, "basis": str(r["basis"]).strip()})
    return case.change_config("dp_retention", _current(case.case_dir, "dp_retention"), clean, justification)


def retention_due(case_dir, now: datetime | None = None) -> list[dict]:
    """Live objects past their retention period, with the rule that applies (the most specific: a role's own
    rule before ``*``; the shortest if a role has several)."""
    rules = _current(case_dir, "dp_retention") or []
    now = now or datetime.now(timezone.utc)
    events = load_events(case_dir)
    gone = {i["sha256"] for ev in events if ev["type"] == "tombstone" for i in ev["inputs"]}
    first: dict[str, tuple[dict, str]] = {}
    for ev in events:
        if ev["type"] in ("ingest", "derive"):
            for o in ev["outputs"]:
                first.setdefault(o["sha256"], (ev, o["role"]))
    due = []
    for sha, (ev, role) in first.items():
        if sha in gone or role in KEPT_ROLES:
            continue
        own = [r for r in rules if r["role"] == role] or [r for r in rules if r["role"] == "*"]
        if not own:
            continue
        rule = min(own, key=lambda r: r["keep_days"])
        since = datetime.fromisoformat(ev["time_utc"].replace("Z", "+00:00"))
        if now >= since + timedelta(days=rule["keep_days"]):
            due.append({"sha256": sha, "role": role, "recorded": ev["time_utc"], "rule": rule,
                        "due_since": (since + timedelta(days=rule["keep_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return sorted(due, key=lambda d: d["due_since"])


def apply_retention(case, now: datetime | None = None) -> list[dict]:
    """Remove (tombstone) every object past its retention period. A case lead must do this."""
    done = []
    for d in retention_due(case.case_dir, now):
        r = d["rule"]
        ev = case.tombstone(d["sha256"], f"Retention period ended ({r['keep_days']} days for {r['role']}; {r['basis']})"[:4000],
                            case.signer.user_id)
        done.append({**d, "event_seq": ev["seq"]})
    return done


# --------------------------------------------------------------------------- restriction and redaction
def restricted(case_dir) -> set[str]:
    return set(_current(case_dir, "dp_restricted") or [])


def restrict(case, shas: list[str], justification: str) -> dict:
    """Restrict objects to case leads (reading, deriving from and exporting them)."""
    before = sorted(restricted(case.case_dir))
    for s in shas:
        if case.object_status(s) != "live":
            raise DPError(f"object {s[:12]}... is not live in this case")
    return case.change_config("dp_restricted", before or None, sorted(set(before) | set(shas)), justification)


def _can_restrict(case, restrict_original: bool) -> None:
    """Refuse a redaction up front when its last step, restricting the original, is not open to the signer, so
    that a redacted copy is never recorded beside an original left unrestricted."""
    if restrict_original and "case_lead" not in case.roles_of(case.signer.user_id):
        raise PermissionError("restricting the original needs a case lead; ask one to redact, or keep the original "
                              "unrestricted with restrict_original=False")


def redact_image(case, sha256: str, boxes: list[list[int]], justification: str, *, restrict_original: bool = True) -> dict:
    """A redacted copy of an image (boxes filled black, metadata dropped), made in the isolated worker and
    recorded as a derivative (role ``redacted``); the original is then restricted unless told otherwise."""
    _can_restrict(case, restrict_original)
    from .extract.adapters.library import WORKER
    from .extract.workers import run_isolated
    import sys
    if not boxes or any(len(b) != 4 or b[0] >= b[2] or b[1] >= b[3] for b in boxes):
        raise DPError("each box is [left, top, right, bottom] in pixels, with left < right and top < bottom")
    data = case._verified(sha256, "redact")
    res = run_isolated(lambda p: [sys.executable, "-I", str(WORKER), "redact_image", p], data, "image",
                       extra_files={"boxes.json": json.dumps(boxes).encode("utf-8")})
    if res.outcome != "ok":
        raise DPError(f"the picture could not be redacted ({res.outcome}): {res.stderr[-300:].decode(errors='replace')}")
    png = base64.b64decode(json.loads(res.stdout)["png_b64"])
    ev = case.derive_many([sha256], [(png, "redacted")], TOOL,
                          params={"action": "dp.redact_image", "boxes": [[str(int(v)) for v in b] for b in boxes]},
                          justification=justification)
    if restrict_original:
        restrict(case, [sha256], f"original of a redacted copy: {justification}"[:4000])
    return {"event": ev, "redacted_sha256": ev["outputs"][0]["sha256"]}


def redact_text(case, sha256: str, phrases: list[str], justification: str, *, restrict_original: bool = True) -> dict:
    """A redacted copy of a UTF-8 text object with each phrase replaced by ``[REDACTED]``."""
    _can_restrict(case, restrict_original)
    if not phrases or any(not isinstance(p, str) or not p for p in phrases):
        raise DPError("give at least one non-empty phrase")
    text = case._verified(sha256, "redact").decode("utf-8")
    counts = {}
    for p in sorted(set(phrases), key=len, reverse=True):
        counts[p] = text.count(p)
        text = text.replace(p, "[REDACTED]")
    if not any(counts.values()):
        raise DPError("none of the phrases occurs in the text")
    ev = case.derive_many([sha256], [(text.encode("utf-8"), "redacted")], TOOL,
                          params={"action": "dp.redact_text", "replacements": sum(counts.values())}, justification=justification)
    if restrict_original:
        restrict(case, [sha256], f"original of a redacted copy: {justification}"[:4000])
    return {"event": ev, "redacted_sha256": ev["outputs"][0]["sha256"], "replacements": sum(counts.values())}


# --------------------------------------------------------------------------- DPIA template
def dpia_template(case_dir) -> str:
    """A data-protection impact assessment template filled from the case where it can be."""
    events = load_events(case_dir)
    basis = lawful_basis(case_dir) or {}
    rules = _current(case_dir, "dp_retention") or []
    users = key_users(case_dir)
    roles = {}
    for ev in events:
        if ev["type"] in ("ingest", "derive"):
            for o in ev["outputs"]:
                roles[o["role"]] = roles.get(o["role"], 0) + 1
    enc = _current(case_dir, "vault_encryption")
    exports = sum(1 for e in events if e["type"] in ("object.export", "transfer.out"))
    title = (events[0]["params"].get("title") if events else "") or ""
    blank = "_to be completed_"
    lines = [f"# Data protection impact assessment: {title}", "",
             "DRAFT TEMPLATE generated from the case's ledger. The controller must complete it, decide whether a DPIA "
             "is required and whether to consult the regulator, and check it against the regulator's current guidance.", "",
             "## 1. Need for a DPIA", "", blank, "",
             "## 2. The processing", "",
             f"- Controller: {basis.get('controller') or blank}",
             f"- Regime: {basis.get('regime') or blank}",
             f"- Lawful basis: {basis.get('basis') or blank}",
             f"- Purpose: {basis.get('purpose') or blank}",
             f"- Special category or criminal offence data: {basis.get('special_categories') or blank}",
             f"- Material held (objects by kind): " + (", ".join(f"{k} {v}" for k, v in sorted(roles.items())) or "none yet"),
             f"- People with access (keys in the case): " + (", ".join(f"{v['display_name']}" for v in users.values()) or "none"),
             f"- Disclosures recorded (exports and transfers): {exports}", "",
             "## 3. Consultation", "", blank, "",
             "## 4. Necessity and proportionality", "",
             "- Data minimisation: " + blank,
             "- Retention: " + ("; ".join(f"{r['role']} kept {r['keep_days']} days ({r['basis']})" for r in rules) or "no retention rule recorded"),
             "- Accuracy: every object is hash-checked and every step is recorded and signed in the case's ledger.", "",
             "## 5. Risks to individuals", "",
             "| Risk | Likelihood | Severity | Overall |", "|---|---|---|---|", f"| {blank} | | | |", "",
             "## 6. Measures", "",
             f"- Encryption at rest: {'yes (' + enc['scheme'] + ')' if enc else 'no'}",
             f"- Restricted originals: {len(restricted(case_dir))}",
             "- Access by role, checked from the ledger; every view of an object is recorded.",
             "- " + blank, "",
             "## 7. Sign-off", "", "| Item | Name and date | Notes |", "|---|---|---|",
             "| Measures approved by | | |", "| Residual risks approved by | | |", "| Data protection officer's advice | | |", ""]
    return "\n".join(lines)
