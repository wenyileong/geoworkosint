"""The claims map (REASON-01): evidence, through derivatives and observations, to model runs, claims and
reviews, every node and link taken from the ledger.

Nodes are objects; links are ledger events (an event's inputs lead to its outputs). A model run's event
produces several records (observations, constraints, posterior, regions, diagnostics); they are shown as
one node, the run, listing what it holds. Objects read only for viewing are not links. By default the map
is limited to what claims rest on and what rests on claims; ``everything=True`` shows every object.
"""

from __future__ import annotations

from collections import defaultdict

from ..inventory import load_events

ACTION_WORDS = {"claim.create": "created", "claim.draft": "revised", "claim.under_review": "sent for review",
                "claim.final": "made final", "claim.withdrawn": "withdrawn", "review.approved": "approval",
                "review.changes_requested": "challenge", "review.rejected": "rejection", "review.response": "author's answer"}
RUN_MEMBERS = ("observation_set", "constraint_set", "posterior", "credible_region", "diagnostics")


def _kind(role: str, etype: str) -> str:
    if etype == "ingest":
        return "evidence"
    return {"model_run": "model_run", "claim": "claim", "review": "review", "measurement_set": "measurement",
            "frame": "derivative", "report": "report"}.get(role, "derivative")


def claims_map(case_dir, *, everything: bool = False) -> dict:
    events = load_events(case_dir)
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    member_of: dict[str, str] = {}
    tombstoned = {i["sha256"] for ev in events if ev.get("type") == "tombstone" for i in ev.get("inputs") or []}
    for ev in events:
        et = ev.get("type")
        if et not in ("ingest", "derive"):
            continue
        outs = ev.get("outputs") or []
        run = next((o for o in outs if o.get("role") == "model_run"), None)
        p = ev.get("params") or {}
        if run is not None:
            nodes[run["sha256"]] = {"id": run["sha256"], "kind": "model_run", "role": "model_run", "event_id": ev["event_id"], "seq": ev["seq"],
                                    "label": "model run", "members": {o["role"]: o["sha256"] for o in outs if o["role"] != "model_run"},
                                    "modules": p.get("modules") or [], "regions": p.get("regions", []),
                                    "run_id": p.get("model_run_id"), "flags": p.get("flags", [])}
            for o in outs:
                if o["role"] != "model_run":
                    member_of[o["sha256"]] = run["sha256"]
            targets = [run]
        else:
            targets = outs
            for o in outs:
                label = p.get("original_name") if et == "ingest" else ACTION_WORDS.get(p.get("action"), p.get("action") or o.get("role"))
                n = {"id": o["sha256"], "kind": _kind(o.get("role", ""), et), "role": o.get("role"), "event_id": ev["event_id"],
                     "seq": ev["seq"], "label": str(label or o.get("role"))}
                if o.get("role") == "claim":
                    n.update({"status": p.get("status"), "band": p.get("confidence_band"), "claim_id": p.get("claim_id")})
                if o.get("role") == "review":
                    n.update({"outcome": p.get("outcome"), "review_id": p.get("review_id")})
                nodes[o["sha256"]] = n
        for i in ev.get("inputs") or []:
            src = member_of.get(i["sha256"], i["sha256"])
            for t in targets:
                if src != t["sha256"]:
                    edges.append({"from": src, "to": t["sha256"], "event_id": ev["event_id"], "seq": ev["seq"],
                                  "kind": "supersedes" if nodes.get(src, {}).get("kind") == nodes.get(t["sha256"], {}).get("kind") == "claim" else "derives"})
    for sha in tombstoned:
        if sha in nodes:
            nodes[sha]["tombstoned"] = True
    if not everything:
        up, down = defaultdict(set), defaultdict(set)
        for e in edges:
            up[e["to"]].add(e["from"])
            down[e["from"]].add(e["to"])
        keep = set()
        stack = [n for n, v in nodes.items() if v["kind"] in ("claim", "review")]
        while stack:
            n = stack.pop()
            if n in keep:
                continue
            keep.add(n)
            stack.extend(up[n] | {d for d in down[n] if nodes.get(d, {}).get("kind") in ("claim", "review", "report")})
        nodes = {k: v for k, v in nodes.items() if k in keep}
        edges = [e for e in edges if e["from"] in nodes and e["to"] in nodes]
    # columns for drawing: longest path from a source
    depth = {n: 0 for n in nodes}
    for _ in range(len(nodes)):
        changed = False
        for e in edges:
            if e["from"] in depth and e["to"] in depth and depth[e["to"]] < depth[e["from"]] + 1:
                depth[e["to"]] = depth[e["from"]] + 1
                changed = True
        if not changed:
            break
    for n, d in depth.items():
        nodes[n]["column"] = d
    ordered = sorted(nodes.values(), key=lambda v: (v["column"], v["seq"]))
    return {"nodes": ordered, "edges": edges}
