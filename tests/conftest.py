from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from geoworkosint.case import Case  # noqa: E402
from geoworkosint.keys import Signer  # noqa: E402
from geoworkosint_verifier.canonical import canonicalize  # noqa: E402
from geoworkosint_verifier.events import strict_loads  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _private_settings(tmp_path_factory):
    """No test reads or writes the real settings folder (0.14 keeps settings there)."""
    import os
    folder = tmp_path_factory.mktemp("settings")
    old = os.environ.get("GEOWORK_SETTINGS_DIR")
    os.environ["GEOWORK_SETTINGS_DIR"] = str(folder)
    yield folder
    if old is None:
        os.environ.pop("GEOWORK_SETTINGS_DIR", None)
    else:
        os.environ["GEOWORK_SETTINGS_DIR"] = old


@pytest.fixture()
def signer() -> Signer:
    return Signer.generate("u_leong")


@pytest.fixture()
def case(tmp_path: Path, signer: Signer):
    c = Case.create(tmp_path / "case", "Synthetic test case", signer, "W Y Leong")
    yield c
    c.close()


@pytest.fixture()
def populated(case: Case, tmp_path: Path):
    """A case with two objects, a derivative, a view, a checkpoint and a note."""
    a = tmp_path / "a.jpg"
    a.write_bytes(b"\xff\xd8synthetic image A")
    b = tmp_path / "b.txt"
    b.write_bytes("synthetic note B é\U0001F600".encode("utf-8"))
    sha_a = case.ingest(a, justification="test import")["outputs"][0]["sha256"]
    sha_b = case.ingest(b, method="web_capture", source_url="https://example.org/b")["outputs"][0]["sha256"]
    case.read_for_analysis(sha_a, "inspection")
    tool = {"name": "first-party-crop", "version": "0.0.1", "binary_sha256": None, "args": ["--box", "0,0,10,10"]}
    sha_c = case.derive([sha_a], b"cropped bytes", tool, "crop")["outputs"][0]["sha256"]
    case.checkpoint()
    case.note("populated")
    case.shas = {"a": sha_a, "b": sha_b, "c": sha_c}
    return case


# ------------------------------------------------------------------ tamper helpers

def db_path(case_dir: Path) -> Path:
    return case_dir / "ledger" / "ledger.sqlite"


def jsonl_path(case_dir: Path) -> Path:
    return case_dir / "ledger" / "ledger.jsonl"


def raw_rows(case_dir: Path) -> list[tuple[int, str, str]]:
    con = sqlite3.connect(db_path(case_dir))
    try:
        return con.execute("SELECT seq, event_hash, body FROM events ORDER BY seq").fetchall()
    finally:
        con.close()


def rewrite_db(case_dir: Path, rows: list[tuple[int, str, str]]) -> None:
    """Replace the whole events table, as an attacker with file access could."""
    con = sqlite3.connect(db_path(case_dir))
    try:
        con.execute("DROP TRIGGER IF EXISTS events_no_update")
        con.execute("DROP TRIGGER IF EXISTS events_no_delete")
        con.execute("DELETE FROM events")
        con.executemany("INSERT INTO events (seq, event_hash, body) VALUES (?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()


def rewrite_both(case_dir: Path, events: list[dict]) -> None:
    """Write the given events consistently to both stores (a thorough attacker)."""
    rows = []
    bodies = []
    for position, ev in enumerate(events):
        body = canonicalize(ev).decode("utf-8")
        rows.append((position, ev["event_hash"], body))  # index column follows file order
        bodies.append(body)
    rewrite_db(case_dir, rows)
    jsonl_path(case_dir).write_bytes("".join(b + "\n" for b in bodies).encode("utf-8"))  # binary: no CRLF on Windows


def load_events(case_dir: Path) -> list[dict]:
    return [strict_loads(body) for _, _, body in raw_rows(case_dir)]


# --------------------------------------------------------------------------- browser tests
_BROWSERS = ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser",
             r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]


def installed_browser() -> str | None:
    """An installed Chrome or Edge for Playwright to drive (CI runners have Chrome), or None."""
    import shutil
    return next((p for p in _BROWSERS if Path(p).exists()), None) or shutil.which("chrome") or shutil.which("msedge")


def launch_chromium(pw, **kwargs):
    """Launch the installed Chrome or Edge, else a browser Playwright has downloaded; raises if there is neither."""
    # no sign-in, sync or other background traffic from the browser: the tests must not reach the network
    kwargs["args"] = ["--disable-background-networking", "--disable-sync", "--no-first-run", "--disable-component-update",
                      "--disable-default-apps", "--no-default-browser-check", "--disable-domain-reliability", "--no-pings",
                      "--disable-client-side-phishing-detection", "--metrics-recording-only", "--disable-breakpad",
                      "--disable-features=OptimizationHints,Translate,MediaRouter,AutofillServerCommunication,SigninInterception,"
                      "ChromeSigninIntercept,AccountConsistency,DesktopPWAsAdditionalWindowingControls",
                      "--password-store=basic", "--use-mock-keychain",
                      # and anything that still tries cannot leave this computer: only the loopback address resolves
                      "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
                      *kwargs.get("args", [])]
    exe = installed_browser()
    if exe:
        return pw.chromium.launch(executable_path=exe, **kwargs)
    return pw.chromium.launch(**kwargs)
