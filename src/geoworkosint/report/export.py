"""Export bundles (EXPORT-01, EXPORT-04, EXPORT-05): a case, or the part of it a report relies on, packed
so that a recipient can check it without this software.

A bundle is a directory (zip it to send) holding:

* ``manifest.json``: profile, case, ledger head, the checkpoint the proofs are against, and the SHA-256
  of every other file in the bundle;
* ``ledger/events.jsonl``: the whole signed ledger (events carry public keys, so it is also the key
  history), and ``ledger/proofs.json``: for each included object, the event that recorded it and an
  inclusion proof of that event against the checkpoint;
* ``ledger/keys.json`` and ``ledger/anchors.json``: the public keys and anchors, extracted for reading;
* ``objects/<sha256>``: the objects included (others are *withheld*: named in the ledger, not supplied);
* ``report/``: the case report (Markdown and HTML) and ``method_cards/``: the method cards it cites;
* ``verifier/``: the standalone verifier's source, which needs only Python and ``cryptography``;
* by profile: ``disclosure/`` (schedule of everything in the case, EXPORT-05), ``s90a/`` (supporting
  statement for a certificate under section 90A of the Evidence Act 1950 (Malaysia), EXPORT-04) or
  ``tribunal/`` (an electronic-bundle index).

After writing, an ``object.export`` event records the bundle (its manifest hash and the objects
included) in the case's own ledger, so the case shows what left it and when.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
from pathlib import Path

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import key_id_for
from geoworkosint_verifier.merkle import inclusion_proof

from .. import __version__
from ..inventory import key_users, load_events
from ..reason.claims import claims as list_claims
from ..reason.review import all_reviews
from .case_report import method_card_dir, method_cards, record_case_report

PROFILES = ("standard", "disclosure", "my_s90a", "tribunal")
BUNDLE_FORMAT = "geoworkosint/export-bundle/v1"


class ExportError(ValueError):
    pass


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _created(events: list[dict]) -> dict[str, dict]:
    """sha256 -> (first event that recorded it, role)."""
    out: dict[str, dict] = {}
    for ev in events:
        if ev["type"] in ("ingest", "derive"):
            for o in ev.get("outputs") or []:
                out.setdefault(o["sha256"], {"seq": ev["seq"], "event_id": ev["event_id"], "type": ev["type"], "role": o.get("role"),
                                             "params": ev.get("params") or {}, "justification": ev.get("justification") or ""})
    return out


def _tombstoned(events: list[dict]) -> dict[str, dict]:
    return {i["sha256"]: {"seq": ev["seq"], "justification": ev.get("justification") or "", "params": ev.get("params") or {}}
            for ev in events if ev["type"] == "tombstone" for i in ev.get("inputs") or []}


# --------------------------------------------------------------------------- profile documents
def disclosure_schedule(case, events: list[dict], included: set[str]) -> dict:
    """Everything the case holds or held (EXPORT-05): every object with its status, including tombstoned
    material, and every claim version and review, including withdrawn claims and rejected reviews."""
    from ..dp import restricted
    created, gone = _created(events), _tombstoned(events)
    restricted_set = restricted(case.case_dir)
    objects = []
    for sha, info in sorted(created.items(), key=lambda kv: kv[1]["seq"]):
        status = "tombstoned" if sha in gone else ("supplied" if sha in included else
                                                   ("restricted" if sha in restricted_set else "withheld"))
        objects.append({"sha256": sha, "role": info["role"], "recorded_at_seq": info["seq"], "event_id": info["event_id"],
                        "name": info["params"].get("original_name") or info["params"].get("action") or "", "status": status,
                        "reason": gone[sha]["justification"] if sha in gone else ""})
    cl = [{"id": c["id"], "lineage": c["lineage"], "statement": c["statement"], "band": c["confidence_band"], "status": c["status"],
           "versions": c["versions"], "seq": c["seq"], "note": c.get("justification") or ""} for c in list_claims(case.case_dir)]
    rv = [{"id": r["id"], "claim_id": r["claim_id"], "reviewer": r["reviewer"], "outcome": r["outcome"], "challenge": r["challenge"],
           "response": r.get("response"), "seq": r["seq"]} for r in all_reviews(case.case_dir)]
    return {"objects": objects, "claims": cl, "reviews": rv,
            "counts": {"objects": len(objects), "tombstoned": sum(o["status"] == "tombstoned" for o in objects),
                       "withheld": sum(o["status"] == "withheld" for o in objects),
                       "withdrawn_claims": sum(c["status"] == "withdrawn" for c in cl),
                       "reviews_not_approving": sum(r["outcome"] != "approved" for r in rv)}}


def _schedule_md(s: dict) -> str:
    lines = ["# Disclosure schedule", "",
             "Everything this case holds or has held, including material set aside, so that what is unhelpful to the conclusions "
             "can be seen as readily as what supports them.", "",
             "## Objects", "", "| # | SHA-256 | Role | Name | Recorded at event | Status | Reason |", "|---|---|---|---|---|---|---|"]
    for n, o in enumerate(s["objects"], 1):
        lines.append(f"| {n} | `{o['sha256'][:16]}…` | {o['role']} | {o['name']} | {o['recorded_at_seq']} | {o['status']} | {o['reason']} |")
    lines += ["", "## Claims (latest version of each)", "", "| Claim | Statement | Band | Status | Versions | Note |", "|---|---|---|---|---|---|"]
    lines += [f"| `{c['lineage'][:12]}…` | {c['statement']} | {c['band']} | {c['status']} | {c['versions']} | {c['note']} |" for c in s["claims"]]
    lines += ["", "## Reviews", "", "| Review | Claim version | Reviewer | Outcome | Challenge | Response |", "|---|---|---|---|---|---|"]
    lines += [f"| `{r['id'][:12]}…` | `{r['claim_id'][:12]}…` | {r['reviewer']} | {r['outcome']} | {r['challenge']} | {r.get('response') or ''} |"
              for r in s["reviews"]]
    return "\n".join(lines) + "\n"


def s90a_statement(case, events: list[dict]) -> str:
    """A supporting statement for a certificate under s 90A of the Evidence Act 1950 (Malaysia) (EXPORT-04).

    The statement describes the system, its ordinary use and the records of its operating conditions. It is a
    draft to support a certificate, which must be signed by the person responsible for the management of the
    operation of the computer or the conduct of the activities for which it was used; it is not itself that
    certificate, and it is not legal advice."""
    users = key_users(case.case_dir)
    configs = [e for e in events if e["type"] == "config.change"]
    incidents = [e for e in events if e["type"] == "incident"]
    keyev = [e for e in events if e["type"] in ("case.create", "key.create", "key.revoke")]
    anchors = [e for e in events if e["type"] == "anchor"]
    envs = sorted({json.dumps(e.get("environment") or {}, sort_keys=True) for e in events})
    first, last = events[0], events[-1]
    lines = [
        "# Statement in support of a certificate under section 90A of the Evidence Act 1950", "",
        "DRAFT. This statement is generated from the case's ledger to assist the person who signs a certificate under "
        "section 90A(2) of the Evidence Act 1950. It is not the certificate and does not itself prove anything. The signatory "
        "must be a person responsible for the management of the operation of the computer, or for the conduct of the activities "
        "for which it was used, and should read, correct and adopt it in their own words. Check the current text of section 90A "
        "and take advice on its application to the documents tendered.", "",
        "## 1. The system", "",
        f"The documents were produced by GeoWork OSINT {__version__}, open-source software for recording and analysing "
        "open-source material for geolocation. Every acquisition, derivation, viewing, configuration change, incident and "
        "key change is recorded as an event in an append-only ledger. Each event carries the hash of the one before it and is "
        "signed with the Ed25519 key of the person who caused it. Stored material is kept in a content-addressed vault: each "
        "item is named by its SHA-256 hash and is checked against that hash whenever it is read.", "",
        "## 2. Ordinary use", "",
        f"Case `{case.case_id}` was opened at {first['time_utc']} and its ledger holds {len(events)} events up to {last['time_utc']}. "
        f"Events by type: " + ", ".join(f"{t} {n}" for t, n in sorted(_count(events).items())) + ".", "",
        "The people who operated the case, and their keys:", ""]
    for u, v in sorted(users.items()):
        lines.append(f"- {v['display_name']} (`{u}`): " + ", ".join(f"key `{k[:16]}…` ({'in force' if live else 'revoked'})"
                                                                  for k, live in v["keys"].items()))
    lines += ["", "Key events:", ""]
    lines += [f"- Event {e['seq']} ({e['time_utc']}): {e['type']} by `{e['actor']['user_id']}`. {e.get('justification') or ''}".rstrip()
              for e in keyev]
    lines += ["", "## 3. Operating conditions", "",
              "Configuration changes recorded in the ledger:" if configs else "No configuration change was recorded.", ""]
    lines += [f"- Event {e['seq']} ({e['time_utc']}): `{e['params'].get('key')}` changed. {e.get('justification') or ''}".rstrip()
              for e in configs]
    lines += ["", "Incidents recorded in the ledger (failures, interruptions or irregularities in operation):" if incidents
              else "No incident was recorded: the ledger contains no record of a failure or irregularity in the operation of the system "
                   "during the period. (The absence of a record is not proof of proper operation; the signatory should state what "
                   "they know of the computer's operation.)", ""]
    lines += [f"- Event {e['seq']} ({e['time_utc']}): {e['params'].get('kind')}: {e['params'].get('detail')}" for e in incidents]
    lines += ["", f"Software environments recorded with the events ({len(envs)} distinct):", ""]
    lines += [f"- `{x}`" for x in envs]
    lines += ["", "## 4. Integrity of the record", "",
              f"The ledger head is event {last['seq']}, hash `{last['event_hash']}`. "
              + (f"{sum(a['params'].get('status') == 'ok' for a in anchors)} checkpoint(s) were time-stamped by an outside "
                 "authority." if anchors else "No checkpoint was time-stamped by an outside authority."),
              "Anyone may check the hash chain, signatures and stored material with the standalone verifier supplied in this "
              "bundle (`verifier/`), which does not depend on GeoWork OSINT.", "",
              "## 5. For the signatory to complete", "",
              "- Name, position and the basis of your responsibility for the computer or the activities.",
              "- The computer(s) on which the case was kept and how it was used in the ordinary course.",
              "- Whether, to your knowledge, the computer was operating properly throughout the material period, and, if not, the "
              "effect of any problem on the documents.",
              "- Identification of each document tendered (use the SHA-256 hashes in `manifest.json`).", "",
              "Signed: ______________________  Date: ____________", ""]
    return "\n".join(lines)


def attributions(created: dict[str, dict], included: list[str]) -> str:
    """Sources and licences of the reference data supplied (open data licences such as ODbL and CC BY require
    attribution, and share-alike terms travel with the data)."""
    rows = [created[s] | {"sha256": s} for s in included if created[s]["role"] == "reference_layer"]
    lines = ["# Attributions", "", "Reference data supplied in this bundle, with the source and licence recorded when it was imported.", ""]
    if not rows:
        return "\n".join(lines + ["No reference data is supplied in this bundle.", ""])
    lines += ["| Layer | Source | Licence | Retrieved | Object |", "|---|---|---|---|---|"]
    lines += [f"| {r['params'].get('title', '')} | {r['params'].get('source', '')} | {r['params'].get('licence', '')} | "
              f"{r['params'].get('retrieved_on', '')} | `{r['sha256'][:16]}…` |" for r in rows]
    lines += ["", "Where a licence is share-alike (for example ODbL), the same terms apply to the data as supplied here.", ""]
    return "\n".join(lines)


def _count(events: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in events:
        out[e["type"]] = out.get(e["type"], 0) + 1
    return out


def tribunal_index(events: list[dict], included: list[str]) -> tuple[dict, str]:
    """An electronic-bundle index: one numbered entry per document supplied, with its hash, kind, date
    recorded and description. Generic: check it against the tribunal's own e-bundle protocol."""
    created = _created(events)
    rows = []
    for n, sha in enumerate(sorted(included, key=lambda s: (created[s]["seq"], s)), 1):
        info = created[sha]
        ev = events[info["seq"]]
        rows.append({"document": f"D{n:04d}", "sha256": sha, "role": info["role"], "recorded_utc": ev["time_utc"],
                     "description": info["params"].get("original_name") or info["params"].get("title") or info["role"],
                     "file": f"objects/{sha}"})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]) if rows else ["document"], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return ({"format": "geoworkosint/tribunal-index/v1", "note": "Generic electronic-bundle index. Check it against the tribunal's "
             "practice direction or e-bundle protocol (numbering, pagination, file naming) before filing.", "documents": rows},
            buf.getvalue())


# --------------------------------------------------------------------------- the bundle
def export_bundle(case, out_dir, *, profile: str = "standard", objects: list[str] | None = None,
                  justification: str = "", include_restricted: bool = False) -> dict:
    """Write a bundle to ``out_dir`` (which must not exist or be empty) and record the export."""
    if profile not in PROFILES:
        raise ExportError(f"profile must be one of {', '.join(PROFILES)}")
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise ExportError("the bundle directory must be new or empty")
    case.require("object.export")                  # refuse before the report and checkpoint are recorded
    if include_restricted and "case_lead" not in case.roles_of(case.signer.user_id):
        from ..dp import restricted
        if restricted(case.case_dir):
            raise PermissionError("only a case lead may export objects restricted for data protection")
    rep = record_case_report(case, justification="report for an export bundle")
    case.checkpoint()
    events = load_events(case.case_dir)
    created, gone = _created(events), _tombstoned(events)
    live = {s for s in created if s not in gone}
    if objects is not None:
        unknown = [s for s in objects if s not in live]
        if unknown:
            raise ExportError(f"not live objects of this case: {', '.join(s[:12] for s in unknown)}")
        chosen = set(objects)
    elif profile == "disclosure":
        chosen = set(live)
    else:
        chosen = set(rep["relied_on"])
    # claims and reviews always travel, withdrawn and rejected ones included (P9): the reasoning is disclosed whole
    chosen |= {rep["markdown_sha256"], rep["html_sha256"]} | {s for s in live if created[s]["role"] in ("claim", "review")}
    from ..dp import restricted
    held_back = restricted(case.case_dir) & chosen
    if held_back and not include_restricted:
        chosen -= held_back             # restricted originals (data protection) stay behind; their redacted copies travel
    included = sorted(chosen)
    exported = [{"sha256": s, "role": "exported"} for s in included]
    case.require("object.export", inputs=exported)   # e.g. restricted objects asked for by someone not a case lead
    existed = out.exists()

    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, bytes] = {}
    files["ledger/events.jsonl"] = b"".join(canonicalize(e) + b"\n" for e in events)
    cp = next(e for e in reversed(events) if e["type"] == "checkpoint")
    size, root = cp["params"]["tree_size"], cp["params"]["root"]
    leaves = [bytes.fromhex(e["event_hash"]) for e in events[:size]]
    proofs = []
    for sha in included:
        seq = created[sha]["seq"]
        proofs.append({"sha256": sha, "event_seq": seq, "event_hash": events[seq]["event_hash"], "tree_size": size, "root": root,
                       "proof": [p.hex() for p in inclusion_proof(seq, leaves)]})
    files["ledger/proofs.json"] = _j({"checkpoint_seq": cp["seq"], "tree_size": size, "root": root, "proofs": proofs})
    keys = [{"seq": e["seq"], "type": e["type"], "user_id": e["params"].get("user_id"), "display_name": e["params"].get("display_name"),
             "public_key": e["params"].get("public_key"),
             "key_id": e["params"].get("key_id") or (key_id_for(e["params"]["public_key"]) if e["params"].get("public_key") else None),
             "time_utc": e["time_utc"]}
            for e in events if e["type"] in ("case.create", "key.create", "key.revoke")]
    files["ledger/keys.json"] = _j(keys)
    files["ledger/anchors.json"] = _j([{"seq": e["seq"], **e["params"]} for e in events if e["type"] == "anchor"])
    for sha in included:
        files[f"objects/{sha}"] = case.vault.read_verified(sha)
    files["report/report.md"] = rep["markdown"].encode("utf-8")
    files["report/report.html"] = rep["html"].encode("utf-8")
    d = method_card_dir()
    for name, info in method_cards().items():
        if info["sha256"] and d:
            files[f"method_cards/{name}"] = (d / name).read_bytes()
    vdir = Path(__import__("geoworkosint_verifier").__file__).parent
    for p in sorted(vdir.glob("*.py")):
        files[f"verifier/geoworkosint_verifier/{p.name}"] = p.read_bytes()
    files["verifier/README.md"] = VERIFIER_README.encode("utf-8")
    files["ATTRIBUTIONS.md"] = attributions(created, included).encode("utf-8")
    sched = None
    if profile == "disclosure":
        sched = disclosure_schedule(case, events, set(included))
        files["disclosure/schedule.json"] = _j(sched)
        files["disclosure/schedule.md"] = _schedule_md(sched).encode("utf-8")
    elif profile == "my_s90a":
        files["s90a/supporting-statement.md"] = s90a_statement(case, events).encode("utf-8")
    elif profile == "tribunal":
        idx, idx_csv = tribunal_index(events, included)
        files["tribunal/index.json"] = _j(idx)
        files["tribunal/index.csv"] = idx_csv.encode("utf-8")
    withheld = sorted(live - set(included))
    manifest = {"format": BUNDLE_FORMAT, "profile": profile, "case_id": case.case_id, "written_by": f"GeoWork OSINT {__version__}",
                "ledger": {"events": len(events), "head_seq": events[-1]["seq"], "head_hash": events[-1]["event_hash"],
                           "checkpoint_seq": cp["seq"], "tree_size": size, "root": root},
                "report": {"markdown_sha256": rep["markdown_sha256"], "html_sha256": rep["html_sha256"]},
                "objects": {"included": included, "withheld": withheld, "tombstoned": sorted(gone)},
                "files": {k: _sha(v) for k, v in sorted(files.items())}}
    if sched is not None:
        manifest["disclosure_counts"] = sched["counts"]
    mbytes = _j(manifest)
    for rel, data in files.items():
        p = out.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (out / "manifest.json").write_bytes(mbytes)
    try:
        ev = case._append("object.export", inputs=exported,
                          params={"bundle_format": BUNDLE_FORMAT, "profile": profile, "manifest_sha256": _sha(mbytes),
                                  "ledger_head_seq": events[-1]["seq"], "withheld": len(withheld)},
                          justification=justification or f"export bundle ({profile})")
    except BaseException:
        import shutil                               # never leave an unrecorded bundle behind
        if existed:
            for child in out.iterdir():
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        else:
            shutil.rmtree(out, ignore_errors=True)
        raise
    return {"path": str(out), "manifest": manifest, "manifest_sha256": _sha(mbytes), "event": ev}


def _j(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8") + b"\n"


def zip_bundle(bundle_dir, zip_path) -> str:
    return shutil.make_archive(str(Path(zip_path).with_suffix("")), "zip", str(bundle_dir))


VERIFIER_README = """# Checking this bundle

You need Python 3.11 or later and the `cryptography` package. Nothing else from GeoWork OSINT is needed.

    python -m pip install cryptography
    cd verifier
    python -m geoworkosint_verifier --bundle ..

The verifier checks that:

1. every file listed in `manifest.json` is present and unaltered;
2. the ledger's hash chain is unbroken and every event is signed by a key in force at the time;
3. each supplied object matches its hash and was recorded in the ledger (with an inclusion proof against the
   checkpoint named in the manifest);
4. every claim marked final was approved by a person other than its author.

Objects listed as withheld are named in the ledger but not supplied; their absence is reported, not treated as an
error. If the ledger carries time-stamps (anchors), give the time-stamping authority's root certificate, obtained
from the authority itself rather than from this bundle, so that they can be checked:

    python -m geoworkosint_verifier --bundle .. --tsa-root AUTHORITY_ROOT.pem

The verifier's exit status is 0 for PASS, 2 for WARN and 1 for FAIL.
"""
