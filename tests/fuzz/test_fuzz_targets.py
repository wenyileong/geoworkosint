"""Fuzz targets (work package 9.8): every parser that reads untrusted input either returns a valid result or
raises its own documented error, and altered evidence is never reported as intact.

Covers: T-GOV-008

Targets: strict JSON loading and canonical form; the standalone verifier over altered ledgers and bundles;
transparency receipts; backup headers; track files (CSV and GPX); and case bundle import. Run quickly on every
push and for longer each night (``.github/workflows/fuzz.yml``).
"""

from __future__ import annotations

import json
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from geoworkosint_verifier.canonical import canonicalize
from geoworkosint_verifier.events import strict_loads
from geoworkosint_verifier.verify import FAIL, PASS, verify_bundle, verify_case

json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2 ** 53) + 1, 2 ** 53 - 1) | st.text(max_size=20),
    lambda kids: st.lists(kids, max_size=4) | st.dictionaries(st.text(max_size=8), kids, max_size=4),
    max_leaves=20)


# --------------------------------------------------------------------------- JSON
@given(st.text(max_size=200))
@example('{"a": 1, "a": 2}')
@example("NaN")
@example('{"a": 1e400}')
def test_strict_loads_returns_or_raises_valueerror(text):
    """Covers: T-GOV-008"""
    try:
        strict_loads(text)
    except ValueError:
        pass


@given(json_values)
def test_canonical_form_is_stable(value):
    """Covers: T-GOV-008"""
    once = canonicalize(value)
    assert canonicalize(strict_loads(once.decode("utf-8"))) == once


# --------------------------------------------------------------------------- verifier over altered ledgers
@pytest.fixture(scope="module")
def built_case(tmp_path_factory):
    from geoworkosint.case import Case
    from geoworkosint.keys import Signer
    root = tmp_path_factory.mktemp("fuzzcase")
    src = root / "e.txt"
    src.write_text("fuzz evidence", encoding="utf-8")
    c = Case.create(root / "case", "Fuzz", Signer.generate("u_f"), "F")
    c.ingest(src)
    c.close()
    return root / "case"


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_verifier_never_passes_an_altered_ledger(built_case, tmp_path_factory, data):
    """Covers: T-GOV-008"""
    work = tmp_path_factory.mktemp("alt") / "case"
    shutil.copytree(built_case, work)
    for p in work.rglob("*"):
        p.chmod(0o700 if p.is_dir() else 0o600)
    (work / "ledger" / "ledger.sqlite").unlink()          # make the mirror the only record
    mirror = work / "ledger" / "ledger.jsonl"
    original = mirror.read_bytes()
    lines = original.split(b"\n")[:-1]
    i = data.draw(st.integers(0, len(lines) - 1), label="line")
    line = bytearray(lines[i])
    pos = data.draw(st.integers(0, len(line) - 1), label="byte")
    new = data.draw(st.integers(0, 255).filter(lambda b: b not in (line[pos], 0x0A)), label="value")
    line[pos] = new
    lines[i] = bytes(line)
    mirror.write_bytes(b"\n".join(lines) + b"\n")
    report = verify_case(work)                            # must not raise
    assert report.outcome != PASS


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(junk=st.binary(max_size=300))
def test_verifier_survives_garbage_ledgers(tmp_path_factory, junk):
    """Covers: T-GOV-008"""
    case = tmp_path_factory.mktemp("junk") / "case"
    (case / "ledger").mkdir(parents=True)
    (case / "ledger" / "ledger.jsonl").write_bytes(junk)
    assert verify_case(case).outcome == FAIL


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(manifest=json_values | st.text(max_size=100))
def test_bundle_verifier_survives_arbitrary_manifests(tmp_path_factory, manifest):
    """Covers: T-GOV-008"""
    b = tmp_path_factory.mktemp("bundle")
    (b / "manifest.json").write_text(manifest if isinstance(manifest, str) else json.dumps(manifest), encoding="utf-8")
    assert verify_bundle(b).outcome == FAIL


# --------------------------------------------------------------------------- receipts
@given(receipt=json_values, statement=st.binary(max_size=40))
def test_receipt_checker_never_raises(receipt, statement):
    """Covers: T-GOV-008"""
    from geoworkosint_verifier.receipts import check_receipt
    status, reason = check_receipt(receipt, statement, {"x" * 16: "00" * 32})
    assert status in ("ok", "unchecked", "bad") and isinstance(reason, str)
    assert status != "ok"


# --------------------------------------------------------------------------- backup headers
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(tail=st.binary(max_size=200))
@example(b"[]\n")
@example(b"\xff\n")
@example(b'{"format": 1}\n')
def test_backup_header_reader(tmp_path_factory, tail):
    """Covers: T-GOV-008"""
    from geoworkosint.backup import MAGIC, BackupError, read_header
    p = tmp_path_factory.mktemp("bk") / "x.gwbackup"
    p.write_bytes(MAGIC + tail)
    try:
        h = read_header(p)
    except BackupError:
        return
    assert isinstance(h, dict)


# --------------------------------------------------------------------------- track files
@given(st.text(max_size=300))
@example("time,lat,lon\n2026-01-01T00:00:00Z,NaN,0\n")
@example("time,lat,lon\n2026-01-01T00:00:00Z,91,0\n")
@example("time,lat,lon\n2026-01-01T00:00:00Z,0,Infinity\n")
@example("time,lat,lon\n2026-01-01T00:00:00Z,0,0,extra\n")
@example("time,lat,lon\n2026-01-01T00:00:00Z,0,0\n")
def test_track_csv_reader(text):
    """Covers: T-GOV-008"""
    from geoworkosint.modules.m6_tracks import track_points_from_csv
    try:
        pts = track_points_from_csv(text, "trk", "10")
    except ValueError:
        return
    for p in pts:
        lat, lon = Decimal(p["value"]["lat_deg"]), Decimal(p["value"]["lon_deg"])
        assert lat.is_finite() and lon.is_finite() and -90 <= lat <= 90 and -180 <= lon <= 180
        assert Decimal(p["value"]["time_s"]).is_finite()
        assert Decimal(p["uncertainty"]["sigma"]) > 0


@given(st.binary(max_size=300) | st.text(max_size=300).map(lambda s: s.encode("utf-8")))
@example(b"<gpx><trk><trkseg><trkpt lat='95' lon='0'><time>2026-01-01T00:00:00Z</time></trkpt></trkseg></trk></gpx>")
@example(b"<!DOCTYPE x [<!ENTITY a 'aaaaaaaaaa'>]><gpx>&a;</gpx>")
def test_track_gpx_reader(data):
    """Covers: T-GOV-008"""
    pytest.importorskip("gpxpy")
    from geoworkosint.modules.m6_tracks import track_points_from_gpx
    try:
        pts = track_points_from_gpx(data, "trk", "10")
    except ValueError:
        return
    for p in pts:
        lat, lon = Decimal(p["value"]["lat_deg"]), Decimal(p["value"]["lon_deg"])
        assert -90 <= lat <= 90 and -180 <= lon <= 180


# --------------------------------------------------------------------------- bundle import
@pytest.mark.filterwarnings("ignore:Duplicate name:UserWarning")      # duplicate entries are part of the attack
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=30)
@given(entries=st.lists(st.tuples(st.sampled_from(["manifest.json", "case/ledger/ledger.jsonl", "../evil.txt", "/abs.txt",
                                                    "case/vault/objects/ab/x", "case/../../x"]),
                                  st.binary(max_size=80)), max_size=4))
def test_case_import_refuses_altered_bundles(tmp_path_factory, entries):
    """Covers: T-GOV-008"""
    from geoworkosint.case import CaseError
    root = tmp_path_factory.mktemp("imp")
    z = root / "b.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    from geoworkosint.custody import import_bundle
    with pytest.raises((CaseError, ValueError, zipfile.BadZipFile)):
        import_bundle(z, root / "dest")
    assert not (root.parent / "evil.txt").exists() and not Path("/abs.txt").exists()
