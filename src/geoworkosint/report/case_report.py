"""The case report (REPORT-01): narrative, figures, claims map and a reproducibility appendix.

The report is written from the ledger and the stored records only, through the vault's verified reads
(which do not add events), so two reports of the same ledger state are byte-identical. It is built as a
list of blocks and rendered twice: Markdown (for review and diffing) and a self-contained HTML page (no
scripts, no remote resources; figures are inline SVG).

Contents:

1. the case, its people and keys, and the confidence scale in force (REASON-02);
2. the claims: current wording, band, basis, status and the full review history (REVIEW-01); withdrawn
   claims are listed as abandoned hypotheses (P9);
3. each model run: inputs, modules, credible regions, flags, and a figure of the posterior;
4. the claims map as a figure (REASON-01);
5. the reproducibility appendix: hashes of every object relied on, software and module versions,
   parameters, method-card hashes, whether each run was reproduced, the ledger head, checkpoints and
   anchors, and the commands that check all of it;
6. a disclosure note (what the case holds that the report does not rely on).
"""

from __future__ import annotations

import hashlib
import html
import json
import platform
from collections import Counter
from decimal import Decimal
from pathlib import Path

import numpy as np

from .. import __version__
from ..infer.record import trace_model_run
from ..inventory import key_users, load_events
from ..reason import scale
from ..reason.claims import _history
from ..reason.claims import claims as list_claims
from ..reason.map import claims_map
from ..reason.review import reviews_of
from ..vault import Vault

REPORT_FORMAT = "geoworkosint/case-report/v1"
LEVEL_NAMES = {"0.5": "50 per cent", "0.95": "95 per cent", "0.99": "99 per cent"}
STATUS_WORDS = {"draft": "draft", "under_review": "under review", "final": "final", "withdrawn": "withdrawn"}
# A single blue ramp (light to dark) for posterior density; readable in print and greyscale.
RAMP = ("#eef4fb", "#cfe0f3", "#a6c6e8", "#78a7da", "#4c86c8", "#2a66ad", "#164a8a", "#0b3166")


def method_card_dir() -> Path | None:
    """The method cards: those of a source checkout (``compliance/method_cards``, the source of truth) when
    running from one, otherwise the copy installed with the package (GOV-09)."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        d = parent / "compliance" / "method_cards"
        if d.is_dir():
            return d
    d = here.parents[1] / "method_cards"
    return d if d.is_dir() else None


def method_cards() -> dict[str, dict]:
    """Method card file name -> {sha256, path} for the cards of the modules in this installation."""
    from ..modules import MODULES
    d = method_card_dir()
    names = {"inference-engine.md", "audit-ledger.md", "reasoning-and-reporting.md"}
    for cls in MODULES.values():
        card = getattr(cls, "method_card", None)
        if card:
            names.add(Path(card).name)
    out = {}
    for n in sorted(names):
        p = d / n if d else None
        out[n] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest() if p and p.is_file() else None,
                  "path": str(p) if p and p.is_file() else None}
    return out


# --------------------------------------------------------------------------- figures
def _posterior_layout(vault: Vault, events: list[dict], run_sha: str):
    from ..geo import GeoPoint
    from ..infer.grid import CellSet
    ev = next(e for e in events if any(o["sha256"] == run_sha for o in e.get("outputs") or []))
    post_sha = next(o["sha256"] for o in ev["outputs"] if o["role"] == "posterior")
    layout = json.loads(vault.read_verified(post_sha))
    g = layout["grid"]
    cells = CellSet(GeoPoint(float(g["centre"]["lat_deg"]), float(g["centre"]["lon_deg"])), float(g["half_width_m"]), int(g["base_cells"]),
                    np.asarray(layout["level"], dtype=np.int64), np.asarray(layout["i"], dtype=np.int64), np.asarray(layout["j"], dtype=np.int64))
    return cells, np.array([float(Decimal(p)) for p in layout["probability"]])


def posterior_svg(vault: Vault, events: list[dict], run_sha: str, *, size: int = 360) -> str:
    """The posterior as cells shaded by probability density (eight steps of one blue), north up, framed on
    the cells holding 99.9 per cent of the probability (with a margin), so that a tight result is visible."""
    cells, p = _posterior_layout(vault, events, run_sha)
    e, n = cells.enu()
    s = cells.size_m
    order = np.argsort(-p, kind="stable")
    core = order[: int(np.searchsorted(np.cumsum(p[order]), 0.999)) + 1]
    x0, x1 = float((e[core] - s[core] / 2).min()), float((e[core] + s[core] / 2).max())
    y0, y1 = float((n[core] - s[core] / 2).min()), float((n[core] + s[core] / 2).max())
    span = max(x1 - x0, y1 - y0, 4 * float(s.min())) * 1.4
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left, top_n = cx - span / 2, cy + span / 2
    density = p / cells.area_m2
    peak = float(density.max()) or 1.0
    steps = np.clip((np.sqrt(density / peak) * len(RAMP)).astype(int), 0, len(RAMP) - 1)
    k = size / span
    vis = (e + s / 2 > left) & (e - s / 2 < left + span) & (n + s / 2 > top_n - span) & (n - s / 2 < top_n)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size + 44}" width="{size}" height="{size + 44}" '
             f'role="img" aria-label="Posterior probability density">',
             f'<clipPath id="c{run_sha[:8]}"><rect x="0" y="0" width="{size}" height="{size}"/></clipPath>',
             f'<rect x="0" y="0" width="{size}" height="{size}" fill="{RAMP[0]}"/><g clip-path="url(#c{run_sha[:8]})">']
    for idx in np.argsort(steps, kind="stable"):
        if steps[idx] == 0 or not vis[idx]:
            continue
        x = (e[idx] - s[idx] / 2 - left) * k
        y = (top_n - n[idx] - s[idx] / 2) * k
        w = s[idx] * k
        parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{w:.2f}" fill="{RAMP[steps[idx]]}"/>')
    m = int(order[0])
    mx, my = (e[m] - left) * k, (top_n - n[m]) * k
    parts.append(f'</g><path d="M{mx - 6:.1f},{my:.1f}h12M{mx:.1f},{my - 6:.1f}v12" stroke="#c0392b" stroke-width="1.5"/>'
                 f'<rect x="0" y="0" width="{size}" height="{size}" fill="none" stroke="#888" stroke-width="0.5"/>')
    raw = span / 4
    mag = 10 ** np.floor(np.log10(raw))
    nice = float(next(v for v in (5 * mag, 2 * mag, mag) if v <= raw))
    bar = nice * k
    parts += [f'<line x1="8" y1="{size + 14}" x2="{8 + bar:.1f}" y2="{size + 14}" stroke="#333" stroke-width="2"/>',
              f'<text x="{14 + bar:.1f}" y="{size + 18}" font-family="sans-serif" font-size="11" fill="#333">{nice:,g} m</text>',
              f'<text x="8" y="{size + 36}" font-family="sans-serif" font-size="11" fill="#333">'
              f'Darker = more probable; + = most probable cell; north up.</text>', "</svg>"]
    return "".join(parts)


def map_svg(cmap: dict) -> str:
    """The claims map as columns of boxes (sources on the left) with arrows for ledger events."""
    nodes = cmap["nodes"]
    if not nodes:
        return ""
    cols: dict[int, list] = {}
    for nd in nodes:
        cols.setdefault(nd["column"], []).append(nd)
    W, H, GX, GY = 170, 44, 60, 14
    pos = {}
    for c, items in cols.items():
        for r, nd in enumerate(items):
            pos[nd["id"]] = (12 + c * (W + GX), 12 + r * (H + GY))
    width = 24 + (max(cols) + 1) * (W + GX) - GX
    height = 24 + max(len(v) for v in cols.values()) * (H + GY) - GY
    fill = {"evidence": "#f4efe3", "derivative": "#f5f5f5", "measurement": "#f5f5f5", "model_run": "#e3ecf7",
            "claim": "#e6f2e6", "review": "#fbeedd", "report": "#efe6f5"}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" style="max-width:{width}px" role="img" '
           f'aria-label="Claims map"><defs><marker id="a" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" '
           f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#666"/></marker></defs>']
    for ed in cmap["edges"]:
        (x1, y1), (x2, y2) = pos[ed["from"]], pos[ed["to"]]
        dash = ' stroke-dasharray="4 3"' if ed["kind"] == "supersedes" else ""
        out.append(f'<line x1="{x1 + W}" y1="{y1 + H / 2}" x2="{x2}" y2="{y2 + H / 2}" stroke="#666" stroke-width="1"{dash} marker-end="url(#a)"/>')
    for nd in nodes:
        x, y = pos[nd["id"]]
        extra = nd.get("status") or nd.get("outcome") or ""
        stroke = ' stroke-dasharray="3 2"' if nd.get("tombstoned") or nd.get("status") == "withdrawn" else ""
        label = html.escape(str(nd["label"])[:16])
        out.append(f'<g><title>{html.escape(nd["id"])} (event {nd["seq"]})</title>'
                   f'<rect x="{x}" y="{y}" width="{W}" height="{H}" rx="4" fill="{fill.get(nd["kind"], "#f5f5f5")}" stroke="#555"{stroke}/>'
                   f'<text x="{x + 6}" y="{y + 16}" font-family="sans-serif" font-size="11" fill="#222">{html.escape(nd["kind"].replace("_", " "))}'
                   f'{(": " + html.escape(str(extra).replace("_", " "))) if extra else ""}</text>'
                   f'<text x="{x + 6}" y="{y + 32}" font-family="monospace" font-size="10" fill="#444">{label} · {nd["id"][:8]}</text></g>')
    out.append("</svg>")
    return "".join(out)


# --------------------------------------------------------------------------- blocks and rendering
def _md(blocks: list[tuple]) -> str:
    out = []
    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3"):
            out += ["#" * int(kind[1]) + " " + b[1], ""]
        elif kind == "p":
            out += [b[1], ""]
        elif kind == "list":
            out += [f"- {i}" for i in b[1]] + [""]
        elif kind == "table":
            out += ["| " + " | ".join(b[1]) + " |", "|" + "---|" * len(b[1])]
            out += ["| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |" for row in b[2]] + [""]
        elif kind == "code":
            out += ["```", b[1], "```", ""]
        elif kind == "figure":
            out += [f"_Figure: {b[2]} (drawn in the HTML version of this report)._", ""]
    return "\n".join(out).rstrip() + "\n"


def _inline(text: str) -> str:
    """Escape, then render `code` spans."""
    parts = html.escape(text).split("`")
    return "".join(f"<code>{p}</code>" if i % 2 else p for i, p in enumerate(parts))


def _css_string(text: str) -> str:
    """``text`` as a CSS string that cannot end the string or the style element."""
    out = text.replace("\\", "\\\\").replace('"', '\\"').replace("<", "\\3c ").replace(">", "\\3e ")
    return '"' + " ".join(out.split())[:120] + '"'


def _print_css(title: str) -> str:
    """Printing (0.14, UI-18): A4, the title and page numbers in the margins, nothing split that should not be."""
    margin = "font-family:system-ui,sans-serif;font-size:8.5pt;color:#555"
    return ("@page{size:A4;margin:20mm 16mm 22mm 16mm;"
            f"@top-left{{content:{_css_string(title)};{margin}}}"
            f"@bottom-left{{content:\"GeoWork OSINT case report\";{margin}}}"
            f"@bottom-right{{content:\"Page \" counter(page) \" of \" counter(pages);{margin}}}}}"
            "@media print{body{max-width:none;margin:0;padding:0;font-size:11pt;line-height:1.4}"
            "h1,h2,h3{break-after:avoid;page-break-after:avoid}table,figure,pre,ul{break-inside:avoid}"
            "thead{display:table-header-group}tr{break-inside:avoid}figure{overflow:visible}pre{white-space:pre-wrap;overflow:visible}"
            "th{background:#f0f0f0;-webkit-print-color-adjust:exact;print-color-adjust:exact}}")


def _html(blocks: list[tuple], title: str) -> str:
    body = []
    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3"):
            body.append(f"<{kind}>{_inline(b[1])}</{kind}>")
        elif kind == "p":
            body.append(f"<p>{_inline(b[1])}</p>")
        elif kind == "list":
            body.append("<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in b[1]) + "</ul>")
        elif kind == "table":
            head = "".join(f"<th>{_inline(h)}</th>" for h in b[1])
            rows = "".join("<tr>" + "".join(f"<td>{_inline(str(c))}</td>" for c in row) + "</tr>" for row in b[2])
            body.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>")
        elif kind == "code":
            body.append(f"<pre>{html.escape(b[1])}</pre>")
        elif kind == "figure":
            body.append(f'<figure>{b[1]}<figcaption>{_inline(b[2])}</figcaption></figure>')
    css = ("body{font-family:Georgia,'Times New Roman',serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1d1d1d;line-height:1.5}"
           "h1,h2,h3{font-family:system-ui,sans-serif;line-height:1.25}table{border-collapse:collapse;margin:0.5rem 0 1rem;font-size:0.9rem}"
           "th,td{border:1px solid #bbb;padding:0.25rem 0.5rem;text-align:left;vertical-align:top}th{background:#f0f0f0}"
           "code,pre{font-family:ui-monospace,Consolas,monospace;font-size:0.85em}pre{background:#f6f6f6;padding:0.75rem;overflow-x:auto}"
           "figure{margin:1rem 0;overflow-x:auto}figcaption{font-size:0.9rem;color:#444}" + _print_css(title))
    return ("<!DOCTYPE html>\n<html lang=\"en-GB\"><head><meta charset=\"utf-8\">"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">"
            f"<title>{html.escape(title)}</title><style>{css}</style></head><body>\n" + "\n".join(body) + "\n</body></html>\n")


# --------------------------------------------------------------------------- the report
def _area(m2) -> str:
    a = float(m2)
    return f"{a / 1e6:,.3f} km²" if a >= 1e5 else f"{a:,.0f} m²"


def _short(sha: str | None) -> str:
    return f"`{sha[:16]}…`" if sha else "(none)"


def build(case, *, reproduce: bool = False) -> dict:
    """Blocks of the report, and the objects it relies on. ``reproduce`` re-runs each model run (which
    reads through the ledger and therefore adds view events); leave it off to compare two reports."""
    vault = Vault(case.case_dir)
    reproduced = {}
    if reproduce:
        from ..infer.reproduce import reproduce_model_run
        evs = load_events(case.case_dir)
        removed = {i["sha256"] for ev in evs if ev["type"] == "tombstone" for i in ev.get("inputs") or []}
        for ev in evs:
            for o in ev.get("outputs") or []:
                if o.get("role") != "model_run":
                    continue
                lost = [x for x in [*(ev.get("inputs") or []), *ev["outputs"]] if x["sha256"] in removed]
                if lost:
                    reproduced[o["sha256"]] = "not possible: records it needs were removed"
                    continue
                try:
                    reproduced[o["sha256"]] = reproduce_model_run(case, o["sha256"])["outcome"]
                except Exception as exc:  # recorded in the report rather than stopping it
                    reproduced[o["sha256"]] = f"not possible: {exc}"[:200]
    events = load_events(case.case_dir)
    removed_at = {i["sha256"]: ev["seq"] for ev in events if ev["type"] == "tombstone" for i in ev.get("inputs") or []}
    head = events[-1]
    create = events[0]
    title = (create.get("params") or {}).get("title") or case.case_id
    relied: list[str] = []
    B: list[tuple] = [("h1", f"Case report: {title}"),
                      ("p", f"Case `{case.case_id}`. This report describes the ledger up to event {head['seq']} "
                            f"(hash `{head['event_hash']}`, recorded {head['time_utc']}). Written by GeoWork OSINT {__version__}."),
                      ("p", "Every statement below is drawn from the case's signed ledger and its stored records. The appendix "
                            "lists what the reader needs to check it independently, without this software.")]

    # people
    users = key_users(case.case_dir)
    B += [("h2", "1. People and keys"),
          ("table", ["User", "Name", "Keys (live)"],
           [[f"`{u}`", v["display_name"], ", ".join(f"`{k[:12]}…`{'' if live else ' (revoked)'}" for k, live in v["keys"].items())]
            for u, v in sorted(users.items())])]

    # scale
    scale_events = [e for e in events if e["type"] == "config.change" and (e.get("params") or {}).get("key") == "confidence_scale"]
    B += [("h2", "2. Confidence scale"),
          ("p", f"Claims are stated with the words of a fixed scale (`{scale.SCALE_ID}`), each standing for a band of probability. "
                "A probability in a gap between bands is given no word. "
                + (f"The scale was recorded in this case at event {scale_events[-1]['seq']}." if scale_events
                   else "No claim has been made, so the scale has not yet been recorded in this case.")),
          ("table", ["Words", "Probability from", "to"], [[b["words"], b["from"], b["to"]] for b in scale.scale_record()["bands"]])]

    # claims
    cl = list_claims(case.case_dir)
    history = _history(case.case_dir)
    live = [c for c in cl if c["status"] != "withdrawn"]
    withdrawn = [c for c in cl if c["status"] == "withdrawn"]
    B += [("h2", "3. Claims")]
    if not cl:
        B.append(("p", "No claims have been made in this case."))
    for n, c in enumerate(live, 1):
        relied.append(c["sha256"])
        basis = c.get("basis")
        B += [("h3", f"Claim {n} ({STATUS_WORDS[c['status']]})"),
              ("p", f"{c['statement']}"),
              ("p", f"Confidence: {scale.WORDS[c['confidence_band']]}. "
                    + (f"Basis: {basis['kind'].replace('_', ' ')} of run `{basis['run']}`, probability {basis.get('probability')}."
                       if basis else "No computed basis: the band is the author's judgement across the supporting runs.")
                    + f" Supporting runs: {', '.join('`' + r + '`' for r in c['supporting_runs']) or 'none'}."),
              ("p", f"Author `{c['author']}`; {c['versions']} version(s); current version `{c['id']}`, object {_short(c['sha256'])}, "
                    f"event {c['seq']}.")]
        rows = []
        for ev, rec in history[c["lineage"]]:
            relied.append(rec["_sha256"])
            for rv in reviews_of(case.case_dir, rec["id"]):
                relied += [rv["reviewer_sha256"], rv["sha256"]]
                rows.append([f"`{rec['id'][:12]}…`", f"`{rv['reviewer']}`", rv["outcome"].replace("_", " "), rv["challenge"] or "",
                             rv.get("response") or "", str(rv["seq"])])
        if rows:
            B.append(("table", ["Claim version", "Reviewer", "Outcome", "Challenge", "Response", "Event"], rows))
        elif c["status"] != "final":
            B.append(("p", "Not yet reviewed. A claim is final only after another person has approved it."))
    if withdrawn:
        B += [("h3", "Withdrawn claims and abandoned hypotheses"),
              ("p", "These were considered and set aside. They are kept in the case and listed here so that the reasoning can be followed."),
              ("table", ["Statement", "Band", "Reason", "Event"],
               [[c["statement"], scale.WORDS[c["confidence_band"]], c.get("justification") or "", str(c["seq"])] for c in withdrawn])]

    # runs
    runs = [(ev, o) for ev in events for o in ev.get("outputs") or [] if o.get("role") == "model_run"]
    B += [("h2", "4. Model runs")]
    if not runs:
        B.append(("p", "No model runs are recorded in this case."))
    run_rows = []
    for ev, o in runs:
        roles = {x["role"]: x["sha256"] for x in ev["outputs"]}
        removed = {r: removed_at[sha] for r, sha in roles.items() if sha in removed_at}
        if "model_run" in removed:
            B += [("h3", f"Run recorded at event {ev['seq']} (removed)"),
                  ("p", f"The run's record was removed at event {removed['model_run']}; the ledger keeps its hash "
                        f"{_short(o['sha256'])}, but its content is no longer available.")]
            run_rows.append([f"event {ev['seq']}", "(removed)", "", "", reproduced.get(o["sha256"], "not possible: record removed")])
            continue
        rec = json.loads(vault.read_verified(o["sha256"]))
        relied.append(o["sha256"])

        def load(role, default):
            return json.loads(vault.read_verified(roles[role])) if role in roles and role not in removed else default
        cons = load("constraint_set", [])
        obs = {x["id"]: x for x in load("observation_set", [])}
        diag = load("diagnostics", {})
        trace = trace_model_run(case.case_dir, o["sha256"])
        prm = ev.get("params") or {}
        B += [("h3", f"Run `{rec['id']}`"),
              ("p", f"Event {ev['seq']} (`{ev['event_id']}`), engine {rec['engine_version']}, finest cell {rec['grid']['resolution_m']} m.")]
        if removed:
            B.append(("p", "Removed from the case since the run: " + "; ".join(
                f"{r.replace('_', ' ')} (event {q})" for r, q in sorted(removed.items())) + ". The hashes stay in the ledger."))
        B += [("table", ["Input (SHA-256)", "Kind", "Name or title"],
               [[_short(i["sha256"]) + (" (removed)" if i["sha256"] in removed_at else ""), i.get("kind", "derivative"),
                 i.get("title") or i.get("original_name") or ""] for i in trace["inputs"]]),
              ("table", ["Module", "Version", "Observations", "Parameters"],
               [[c["module"], c["module_version"], ", ".join(f"{k} {v}" for k, v in sorted(Counter(obs[i]["kind"] for i in c["observations"] if i in obs).items())),
                 ", ".join(f"{k} = {v}" for k, v in sorted(c["params"].items()) if not k.endswith("sha256"))] for c in cons]
               or [["(constraint record removed)", "", "", ""]]),
              ("table", ["Credible region", "Area"],
               [[LEVEL_NAMES.get(r["level"], r["level"]), _area(r["area_m2"])] for r in prm.get("regions", [])]),
              ("p", ("Flagged for a person to look at: " + ", ".join(diag.get("flags") or []) + ".") if diag.get("flags")
               else "No diagnostic flags were raised." if "diagnostics" not in removed else "The diagnostics record was removed.")]
        if "posterior" in removed:
            B.append(("p", "The posterior was removed, so no figure can be drawn."))
        else:
            B.append(("figure", posterior_svg(vault, events, o["sha256"]), f"posterior of run {rec['id']}"))
        relied += [roles[r] for r in ("constraint_set", "observation_set", "posterior", "diagnostics") if r in roles and r not in removed]
        relied += [i["sha256"] for i in trace["inputs"] if i["sha256"] not in removed_at]
        run_rows.append([f"`{rec['id']}`", _short(rec["posterior_sha256"]), rec["engine_version"],
                         ", ".join(f"{c['module']} {c['module_version']}" for c in cons),
                         reproduced.get(o["sha256"], "not checked in this report")])

    # map
    cmap = claims_map(case.case_dir)
    B += [("h2", "5. Claims map"),
          ("p", "How each claim rests on the evidence: every box is an object in the case and every arrow a signed ledger event "
                "(dashed arrows join versions of a claim; dashed boxes are withdrawn or tombstoned)."),
          ("figure", map_svg(cmap), "claims map"),
          ("table", ["Object", "Kind", "Label", "Event"], [[_short(nd["id"]), nd["kind"].replace("_", " "), nd["label"], str(nd["seq"])]
                                                            for nd in cmap["nodes"]])]

    # appendix
    cards = method_cards()
    checkpoints = [e for e in events if e["type"] == "checkpoint"]
    anchors = [e for e in events if e["type"] == "anchor"]
    relied = sorted(dict.fromkeys(relied))
    B += [("h2", "Appendix A. Reproducibility"),
          ("h3", "Software"),
          ("table", ["Component", "Version"],
           [["GeoWork OSINT", __version__], ["Python (report written with)", platform.python_version()], ["NumPy", np.__version__]]),
          ("h3", "Model runs"),
          ("table", ["Run", "Posterior SHA-256", "Engine", "Modules", "Reproduced"], run_rows or [["(none)", "", "", "", ""]]),
          ("h3", "Method cards"),
          ("table", ["Card", "SHA-256"], [[k, f"`{v['sha256']}`" if v["sha256"] else "not shipped with this installation"]
                                          for k, v in cards.items()]),
          ("h3", "Objects relied on"),
          ("p", f"{len(relied)} object(s). The full SHA-256 of each:"),
          ("code", "\n".join(relied) or "(none)"),
          ("h3", "Ledger"),
          ("list", [f"Events: {len(events)}; head event {head['seq']}, hash `{head['event_hash']}`.",
                    (f"Latest checkpoint: event {checkpoints[-1]['seq']}, tree size {checkpoints[-1]['params']['tree_size']}, root "
                     f"`{checkpoints[-1]['params']['root']}`.") if checkpoints else "No checkpoint has been recorded.",
                    (f"Anchors: {len(anchors)} ({sum(1 for a in anchors if a['params'].get('status') == 'ok')} time-stamped, "
                     f"{sum(1 for a in anchors if a['params'].get('status') != 'ok')} failed and recorded).") if anchors
                    else "No anchor has been recorded: the ledger is protected by its hash chain and signatures only."]),
          ("h3", "How to check this report"),
          ("code", "python -m pip install cryptography\n"
                   "python -m geoworkosint_verifier CASE_DIRECTORY          # a whole case\n"
                   "python -m geoworkosint_verifier --bundle BUNDLE_DIRECTORY   # an export bundle"),
          ("p", "The verifier needs only Python and the `cryptography` package. It checks the hash chain, every signature, the keys "
                "in force, checkpoints, anchors, the stored objects and the four-eyes rule for final claims. Each model run can be "
                "re-run with GeoWork OSINT itself (`reproduce_model_run`), which must give the posterior hash shown above."),
          ("h2", "Appendix B. Disclosure"),
          ("p", "The case may hold material this report does not rely on (evidence later set aside, tombstoned objects, withdrawn "
                "claims, reviews that requested changes or rejected a claim). A disclosure bundle lists all of it, with reasons, so "
                "that nothing unhelpful to the conclusions is hidden.")]
    return {"blocks": B, "relied_on": relied, "title": f"Case report: {title}", "ledger_head_seq": head["seq"],
            "ledger_head_hash": head["event_hash"], "reproduced": reproduced}


def case_report(case, *, reproduce: bool = False) -> dict:
    """The report as ``markdown`` and ``html`` text, with the objects it relies on."""
    b = build(case, reproduce=reproduce)
    return {"markdown": _md(b["blocks"]), "html": _html(b["blocks"], b["title"]), **{k: v for k, v in b.items() if k != "blocks"}}


def record_case_report(case, *, reproduce: bool = True, justification: str = "") -> dict:
    """Write the report and store both renderings (role ``report``), citing every object it relies on."""
    r = case_report(case, reproduce=reproduce)
    inputs = r["relied_on"]
    if not inputs:
        # Nothing analysed yet: the report describes the case as it stands, so it rests on every live object.
        events = load_events(case.case_dir)
        removed = {i["sha256"] for ev in events if ev["type"] == "tombstone" for i in ev.get("inputs") or []}
        from ..dp import restricted
        inputs = sorted({o["sha256"] for ev in events if ev["type"] in ("ingest", "derive")
                         for o in ev.get("outputs") or []} - removed - restricted(case.case_dir))
        r["relied_on"] = inputs
    if not inputs:
        raise ValueError("the case holds no objects, so there is nothing for a report to rest on")
    ev = case.derive_many(inputs, [(r["markdown"].encode("utf-8"), "report"), (r["html"].encode("utf-8"), "report")],
                          {"name": "geoworkosint.report", "version": __version__, "binary_sha256": None, "args": []},
                          params={"format": REPORT_FORMAT, "renderings": ["markdown", "html"], "ledger_head_seq": r["ledger_head_seq"],
                                  "ledger_head_hash": r["ledger_head_hash"], "reproduced": r["reproduced"]},
                          justification=justification or "case report")
    return {**r, "event": ev, "markdown_sha256": ev["outputs"][0]["sha256"], "html_sha256": ev["outputs"][1]["sha256"]}
