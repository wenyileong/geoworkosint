"""A short summary of one model run (Phase 5). The full report generator, with its reproducibility
appendix, review and export, is Phase 8 (REPORT-01); this summary is what the exit-gate case needs: what
went in, what each module did, what came out, what was flagged, and how to check it.

The summary is written from the ledger and the stored records only, so anyone holding the case can
regenerate it and compare: it is deterministic for a given case and model run.
"""

from __future__ import annotations

import json
from collections import Counter

from . import __version__
from .infer.record import RecordError, trace_model_run

LEVEL_NAMES = {"0.5": "50 per cent", "0.95": "95 per cent", "0.99": "99 per cent"}


def _km2(m2: str) -> str:
    return f"{float(m2) / 1e6:.4f} km²"


def summary(case, model_run_sha256: str) -> str:
    """Markdown summary of the model run stored as ``model_run_sha256`` in ``case``."""
    from .inventory import load_events
    events = load_events(case.case_dir)
    ev = next((e for e in events if any(o["sha256"] == model_run_sha256 and o["role"] == "model_run" for o in e.get("outputs") or [])), None)
    if ev is None:
        raise RecordError("no model run with that hash in this case")
    blobs = {o["role"]: o["sha256"] for o in ev["outputs"] if o["role"] in ("model_run", "constraint_set", "observation_set", "diagnostics")}
    read = lambda role: json.loads(case.read_for_analysis(blobs[role], "summary of a model run"))  # noqa: E731
    run, cons, obs = read("model_run"), read("constraint_set"), read("observation_set")
    diag = read("diagnostics") if "diagnostics" in blobs else {}
    by_id = {o["id"]: o for o in obs}
    trace = trace_model_run(case.case_dir, model_run_sha256)
    prm = ev.get("params") or {}
    lines = [f"# Model run {run['id']}", "",
             f"Case `{case.case_id}`, ledger event {ev.get('seq')} (`{ev.get('event_id')}`), recorded {ev.get('time_utc', '')}.",
             f"Engine {run['engine_version']}; summary written by GeoWork OSINT {__version__}.", "",
             "## Inputs", "", "| Object (SHA-256) | Produced by | Kind | Name or title |", "|---|---|---|---|"]
    for i in trace["inputs"]:
        lines.append(f"| `{i['sha256'][:16]}…` | {i.get('produced_by') or ''} | {i.get('kind', 'derivative')} | "
                     f"{i.get('title') or i.get('original_name') or ''} |")
    lines += ["", "## Constraints", "", "| Module | Version | Observations | Parameters |", "|---|---|---|---|"]
    for c in cons:
        kinds = Counter(by_id[i]["kind"] for i in c["observations"])
        params = ", ".join(f"{k} = {v}" for k, v in sorted(c["params"].items()) if k != "dem_sha256")
        lines.append(f"| {c['module']} | {c['module_version']} | " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) + f" | {params} |")
    prior = run["prior"]
    lines += ["", f"Prior: {json.dumps(prior, sort_keys=True, ensure_ascii=False)}.", "",
              "## Result", "", f"Adaptive grid, finest cell {run['grid']['resolution_m']} m.", "",
              "| Credible region | Area |", "|---|---|"]
    for r in prm.get("regions", []):
        lines.append(f"| {LEVEL_NAMES.get(r['level'], r['level'])} | {_km2(r['area_m2'])} |")
    lines += ["", "The regions are the smallest sets of cells holding that share of the probability under the stated model;"
              " the single most likely cell is a summary, not a finding."]
    flags = list(diag.get("flags") or [])
    lines += ["", "## Checks", "", ("Flagged for a person to look at: " + ", ".join(flags) + ".") if flags else
              "No diagnostic flags (conflicts, suspected forgeries or gross bearings) were raised."]
    for row in diag.get("leave_one_out") or []:
        lines.append(f"- Leaving out {row['constraint']}: overlap with the full result {row['overlap']}, most likely cell moves {row['map_shift_m']} m.")
    lines += ["", "## Reproducing this run", "",
              f"- Posterior SHA-256: `{run['posterior_sha256']}`"]
    lines += [f"- {LEVEL_NAMES.get(r['level'], r['level'])} region SHA-256: `{r['region_sha256']}`" for r in run["credible_regions"]]
    lines += ["- Re-running the same constraints with this engine version gives the same hashes; the standalone verifier checks the ledger.",
              "", "_Synthetic or real, the analysis rests on the stated uncertainties; see the method cards of each module._", ""]
    return "\n".join(lines)


def record_summary(case, model_run_sha256: str, *, justification: str = "") -> dict:
    """Store the summary as a derivative of the model run (role ``report``)."""
    text = summary(case, model_run_sha256).encode("utf-8")
    ev = case.derive_many([model_run_sha256], [(text, "report")],
                          {"name": "geoworkosint.report.summary", "version": __version__, "binary_sha256": None, "args": []},
                          params={"format": "markdown", "scope": "model_run_summary"},
                          justification=justification or "summary of a model run")
    return {"report_sha256": ev["outputs"][0]["sha256"], "text": text.decode("utf-8"), "event": ev}
