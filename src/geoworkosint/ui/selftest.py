"""End-to-end self-test of an installed or packaged copy (``GeoWorkOSINT.exe selftest``).

It checks, in a temporary folder and without opening a window, that every part the program needs is
present and works together: schemas and interface files, a case with two people, an isolated parser
worker, a model run, a claim through four-eyes review, the case report, an export bundle checked by the
standalone verifier, and the local interface answering on 127.0.0.1. Exit status 0 means all passed.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from pathlib import Path


def run(argv: list[str] | None = None) -> int:
    from .. import __version__
    results: list[tuple[str, bool, str]] = []

    def check(name, fn):
        t = time.monotonic()
        try:
            detail = fn()
            results.append((name, True, f"{detail or ''} ({time.monotonic() - t:.1f} s)".strip()))
        except Exception as exc:  # report every failure, then fail overall
            results.append((name, False, f"{type(exc).__name__}: {exc}"))
            traceback.print_exc(limit=4)

    work = Path(tempfile.mkdtemp(prefix="gwo-selftest-"))
    state: dict = {}

    def files():
        from ..schemas import load_schema
        from .i18n import available_locales, web_dir
        for name in ("ledger-event", "claim", "review"):
            load_schema(name)
        assert (web_dir() / "index.html").is_file() and (web_dir() / "app.js").is_file()
        from ..report.case_report import method_cards
        cards = method_cards()
        missing = [k for k, v in cards.items() if v["sha256"] is None]
        return f"{len(available_locales())} languages; method cards {len(cards) - len(missing)}/{len(cards)}"

    def case():
        from ..case import Case
        from ..keys import Signer
        a, b = Signer.generate("u_selftest_a"), Signer.generate("u_selftest_b")
        c = Case.create(work / "case", "Self-test (invented data)", a, "Analyst A")
        c.add_key(b.public_key_hex, "u_selftest_b", "Analyst B", "self-test reviewer")
        state.update(case=c, a=a, b=b)
        return "created"

    def worker():
        from ..geodata.layers import import_layer
        gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "area"}, "geometry": {
            "type": "Polygon", "coordinates": [[[101.68, 3.13], [101.69, 3.13], [101.69, 3.14], [101.68, 3.14], [101.68, 3.13]]]}}]}
        p = work / "area.geojson"
        p.write_text(json.dumps(gj), encoding="utf-8")
        meta = {"title": "Self-test area", "source": "invented", "licence": "CC0-1.0", "retrieved_on": "2026-12-06",
                "positional_accuracy_m": "5"}
        r = import_layer(state["case"], p, meta)
        return f"reference layer {r['layer_sha256'][:12]} read by the isolated worker"

    def pdf_worker():
        try:
            import pikepdf
        except ImportError:
            return "pikepdf not installed: skipped"
        import io
        from ..extract.adapters.library import PikePdfAdapter
        pdf = pikepdf.new()
        pdf.add_blank_page()
        pdf.docinfo["/Title"] = "Self-test"
        buf = io.BytesIO()
        pdf.save(buf)
        r = PikePdfAdapter().run(buf.getvalue(), "selftest.pdf")
        assert r.outcome == "ok", (r.outcome, r.stderr[-300:])
        assert any(p.canonical_key == "document.title" for p in PikePdfAdapter().normalise(r.stdout))
        return "PDF metadata read by the isolated worker"

    def analysis():
        from ..infer.record import record_model_run
        from ..sim import generate
        from ..sim.calibration import infer_any
        sc = generate("acoustic", 8)
        f = work / "scenario.json"
        f.write_bytes(sc.to_bytes())
        s = state["case"].ingest(f, justification="self-test scenario")["outputs"][0]["sha256"]
        run_ = record_model_run(state["case"], infer_any(sc), parents=[s])
        state["run"] = run_["model_run"]["id"]
        return f"model run {state['run'][:16]}"

    def review():
        from .. import reason
        from ..case import Case
        from ..reason.review import finalise
        from ..reason.review import review as do_review
        c = state["case"]
        rid = state["run"]
        cid = reason.create_claim(c, "Self-test: within the 95 per cent region.", "almost_certain", [rid],
                                  basis={"kind": "region", "run": rid, "level": "0.95"})["claim"]["id"]
        reason.submit_for_review(c, cid)
        c.close()
        with Case.open(work / "case", state["b"]) as cb:
            do_review(cb, cid, "approved", "")
        c = Case.open(work / "case", state["a"])
        state["case"] = c
        finalise(c, cid)
        return reason.latest(c.case_dir, cid)["status"]

    def bundle():
        from geoworkosint_verifier.verify import verify_bundle, verify_case

        from ..report import export_bundle
        c = state["case"]
        export_bundle(c, work / "bundle", profile="disclosure")
        c.close()
        a, b = verify_case(work / "case"), verify_bundle(work / "bundle")
        assert a.outcome == "PASS" and b.outcome == "PASS", (a.outcome, b.outcome)
        return "case and bundle PASS"

    def interface():
        from .server import serve
        srv = serve(None)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # The program's own loopback server, so this cannot open file: or other schemes (bandit B310).
            page = urllib.request.urlopen(srv.url, timeout=10).read()  # nosec B310
            assert b"GeoWork" in page and b"__SESSION_TOKEN__" not in page
            # The program's own loopback server, so this cannot open file: or other schemes (bandit B310).
            about = json.loads(urllib.request.urlopen(srv.url + "api/about", timeout=10).read())  # nosec B310
            req = urllib.request.Request(srv.url + "api/cases/inspect", method="POST", data=json.dumps({"path": str(work / "case")}).encode(),
                                         headers={"Content-Type": "application/json", "X-GeoWork-Token": srv.token})
            # The program's own loopback server, so this cannot open file: or other schemes (bandit B310).
            inspect = json.loads(urllib.request.urlopen(req, timeout=60).read())  # nosec B310
            assert inspect["outcome"] == "PASS" and inspect["claims"]
            return f"{srv.url} answered (version {about.get('version')})"
        finally:
            srv.shutdown()
            srv.server_close()

    def tracks():
        from ..sim import generate
        from ..sim.calibration import infer_any
        sc = generate("tracks", 4)
        post = infer_any(sc)
        assert abs(float(post.probabilities.sum()) - 1.0) < 1e-6
        return f"M6 on a synthetic scenario: {len(sc.observations)} observations, {len(post.cells.area_m2)} cells"

    def encrypted_backup():
        from ..backup import backup_case, restore_case
        from ..case import Case
        from ..keys import Signer
        from geoworkosint_verifier.verify import PASS
        k = Signer.generate("u_selftest_c")
        src = work / "secret.txt"
        src.write_text("invented evidence for the self-test\n", encoding="utf-8")
        with Case.create(work / "enc", "Self-test encrypted case (invented data)", k, "Analyst C", vault_passphrase="self-test vault") as c:
            sha = c.ingest(src)["outputs"][0]["sha256"]
            assert b"invented evidence" not in c.vault.path_for(sha).read_bytes()     # stored encrypted
            backup_case(c, work / "enc.gwbackup", passphrase="self-test backup")
        restore_case(work / "enc.gwbackup", work / "restored", passphrase="self-test backup", vault_passphrase="self-test vault")
        with Case.open(work / "restored", k, vault_passphrase="self-test vault") as c:
            r = c.verify()                                                        # decrypts and checks every object
            assert r.outcome == PASS and "vault-encrypted" not in r.codes(), r.to_text()
            assert c.vault.read_verified(sha).startswith(b"invented evidence")
        return "vault encrypted at rest; backup restored and verified"

    def window():
        from .window import available
        return "pywebview present: --window opens a native window" if available() else "pywebview absent: --window falls back to the browser"

    print(f"GeoWork OSINT {__version__} self-test ({'packaged' if getattr(sys, 'frozen', False) else 'from source'}); working in {work}")
    for name, fn in (("data files", files), ("case and keys", case), ("isolated worker", worker), ("PDF worker", pdf_worker), ("analysis", analysis),
                     ("claim and four-eyes review", review), ("report, bundle and verifier", bundle), ("local interface", interface),
                     ("tracks (M6)", tracks), ("encryption and backup", encrypted_backup), ("native window", window)):
        if name != "case and keys" and "case" not in state and name in ("isolated worker", "analysis", "claim and four-eyes review",
                                                                         "report, bundle and verifier"):
            results.append((name, False, "skipped: no case"))
            continue
        check(name, fn)
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")
    failed = [n for n, ok, _ in results if not ok]
    print("Self-test passed." if not failed else f"Self-test FAILED: {', '.join(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
