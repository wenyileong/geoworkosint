"""A complete synthetic case, exported: the Phase 8 exit-gate demonstration.

    python -m geoworkosint.report.demo OUTPUT_FOLDER [--profile disclosure]

It creates an invented case with two people (an author and a reviewer, each with their own key), an
acoustic scenario and its model run, a claim taken through challenge, response, revision and approval, an
abandoned hypothesis and a set-aside item, then writes the case report and an export bundle. Everything is
synthetic. The bundle can be copied to another computer and checked there with only Python and
``cryptography``:

    cd OUTPUT_FOLDER/bundle/verifier
    python -m geoworkosint_verifier --bundle ..
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import reason
from ..case import Case
from ..infer.record import record_model_run
from ..keys import Signer
from ..reason.review import finalise, respond, review
from ..sim import generate
from ..sim.calibration import infer_any
from .export import PROFILES, export_bundle


def build(out: Path | str, *, profile: str = "disclosure", seed: int = 8) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    author, reviewer = Signer.generate("u_author"), Signer.generate("u_reviewer")
    case_dir = out / "case"
    with Case.create(case_dir, "Synthetic exit-gate case (invented data)", author, "Analyst A") as c:
        c.add_key(reviewer.public_key_hex, "u_reviewer", "Analyst B", "second analyst for four-eyes review")
        sc = generate("acoustic", seed)
        src = out / "scenario.json"
        src.write_bytes(sc.to_bytes())
        s = c.ingest(src, justification="synthetic scenario (invented recorders and source)")["outputs"][0]["sha256"]
        note = out / "set-aside.txt"
        note.write_text("An invented tip that proved irrelevant.\n", encoding="utf-8")
        n = c.ingest(note, justification="tip received")["outputs"][0]["sha256"]
        c.tombstone(n, "irrelevant to the question; removed but listed for disclosure", "u_author")
        run = record_model_run(c, infer_any(sc), parents=[s])["model_run"]["id"]
        claim = reason.create_claim(c, "The sound was made within the 95 per cent credible region of the acoustic run.",
                                    "almost_certain", [run], basis={"kind": "region", "run": run, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, claim)
        alt = reason.create_claim(c, "Alternative: one recorder's clock was wrong by more than a second.", "unlikely", [run])["claim"]["id"]
        reason.withdraw(c, alt, "Abandoned: every clock offset was measured against a reference tone.")
    with Case.open(case_dir, reviewer) as c:
        ch = review(c, claim, "changes_requested", "State how the recorder positions were surveyed.")["review"]["id"]
    with Case.open(case_dir, author) as c:
        respond(c, ch, "Surveyed with survey-grade GNSS; now stated in the claim.")
        reason.revise_claim(c, claim, statement="The sound was made within the 95 per cent credible region of the acoustic run "
                                                 "(recorders surveyed with survey-grade GNSS).")
        reason.submit_for_review(c, claim)
    with Case.open(case_dir, reviewer) as c:
        review(c, claim, "approved", "")
    with Case.open(case_dir, author) as c:
        finalise(c, claim)
        c.checkpoint()
        b = export_bundle(c, out / "bundle", profile=profile)
    return {"case": str(case_dir), "bundle": b["path"], "manifest_sha256": b["manifest_sha256"], "profile": profile}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geoworkosint.report.demo", description=__doc__.split("\n\n")[0])
    ap.add_argument("out")
    ap.add_argument("--profile", choices=PROFILES, default="disclosure")
    ap.add_argument("--seed", type=int, default=8)
    a = ap.parse_args(argv)
    print(json.dumps(build(a.out, profile=a.profile, seed=a.seed), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
