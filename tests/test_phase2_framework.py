"""Phase 2a: isolated workers, extraction records and normaliser plumbing.

A stand-in "extractor" written in Python exercises the framework without
depending on any real tool being installed.
"""

from __future__ import annotations

import hashlib
import json
import sys
import textwrap
from pathlib import Path

import pytest

from geoworkosint import schemas
from geoworkosint.extract.base import Partial, VOCABULARY, parse_iso6709, to_decimal_str
from geoworkosint.extract.runner import ToolUnavailable, extract
from geoworkosint.extract.tools import ToolInfo
from geoworkosint.extract.workers import BLACKHOLE_PROXY, run_isolated, safe_suffix
from geoworkosint_verifier.events import strict_loads
from geoworkosint_verifier.verify import verify_case


def _script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "fake_tool.py"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


class FakeAdapter:
    """Prints a small JSON document describing its input."""

    name = "fake"

    def __init__(self, script: Path, partials=None):
        self.script = script
        self._partials = partials

    def tool(self):
        return ToolInfo("fake", sys.executable, "1.0", hashlib.sha256(self.script.read_bytes()).hexdigest())

    def args(self):
        return [str(self.script)]

    def run(self, data, original_name):
        return run_isolated(lambda p: [sys.executable, str(self.script), p], data, original_name, timeout_s=20)

    def normalise(self, raw):
        if self._partials is not None:
            return self._partials(raw)
        doc = json.loads(raw)
        return [
            Partial("file.type", doc["suffix"], "Fake:Suffix", doc["suffix"], "container_structural"),
            Partial("media.duration_s", doc["size"], "Fake:Size", str(doc["size"]), "container_structural"),
        ]


ECHO = """
import json, os, sys
p = sys.argv[1]
print(json.dumps({"size": os.path.getsize(p), "suffix": os.path.splitext(p)[1],
                  "proxy": os.environ.get("HTTPS_PROXY"), "cwd_is_parent": os.path.dirname(p) == os.getcwd()}))
"""


# ------------------------------------------------------------------- workers

def test_worker_runs_on_a_working_copy_with_scrubbed_environment(tmp_path):
    """Covers: T-EXTRACT-001"""
    script = _script(tmp_path, ECHO)
    res = run_isolated(lambda p: [sys.executable, str(script), p], b"12345", "photo.JPG")
    assert res.outcome == "ok"
    doc = json.loads(res.stdout)
    assert doc == {"size": 5, "suffix": ".jpg", "proxy": BLACKHOLE_PROXY, "cwd_is_parent": True}


def test_worker_detects_a_tool_that_modifies_its_input(tmp_path):
    """Covers: T-EXTRACT-001"""
    script = _script(tmp_path, "import sys\nopen(sys.argv[1], 'ab').write(b'x')\nprint('{}')\n")
    res = run_isolated(lambda p: [sys.executable, str(script), p], b"data", "a.bin")
    assert res.outcome == "integrity_failure" and res.stdout == b""


def test_worker_timeout(tmp_path):
    """Covers: T-EXTRACT-001"""
    script = _script(tmp_path, "import time\ntime.sleep(30)\n")
    res = run_isolated(lambda p: [sys.executable, str(script), p], b"data", "a.bin", timeout_s=1)
    assert res.outcome == "timeout"


def test_worker_nonzero_exit_and_missing_program(tmp_path):
    """Covers: T-EXTRACT-001"""
    script = _script(tmp_path, "import sys\nsys.stderr.write('bad input')\nsys.exit(3)\n")
    res = run_isolated(lambda p: [sys.executable, str(script), p], b"data", "a.bin")
    assert res.outcome == "error" and res.returncode == 3 and b"bad input" in res.stderr
    res2 = run_isolated(lambda p: [str(tmp_path / "no-such-program"), p], b"data", "a.bin")
    assert res2.outcome == "error"


@pytest.mark.parametrize("name,suffix", [("a.JPG", ".jpg"), ("noext", ".bin"), ("x.tar.gz", ".gz"),
                                          ("evil.j/p", ".bin"), ("a.verylongext", ".bin"), ("a.", ".bin")])
def test_working_copy_suffix_is_sanitised(name, suffix):
    """Covers: T-EXTRACT-001"""
    assert safe_suffix(name) == suffix


# ---------------------------------------------------------------- recording

def test_extraction_recorded_with_raw_output_and_run_record(populated, tmp_path):
    """Covers: T-EXTRACT-002"""
    sha = populated.shas["a"]
    out = extract(populated, sha, FakeAdapter(_script(tmp_path, ECHO)))
    events = list(populated.store.events())
    ex, norm = events[-2], events[-1]
    assert ex["type"] == "derive" and ex["inputs"] == [{"sha256": sha, "role": "parent"}]
    assert {o["role"] for o in ex["outputs"]} == {"raw_extractor_output", "extraction_run"}
    assert ex["params"]["outcome"] == "ok" and ex["tool"]["name"] == "fake"
    raw = populated.vault.read_verified(out.raw_sha256)
    assert json.loads(raw)["size"] == len(b"\xff\xd8synthetic image A")
    run = strict_loads(populated.vault.read_verified(out.run_sha256).decode("utf-8"))
    schemas.validate("extraction-run", run)
    assert run["created_event_id"] == ex["event_id"] and run["raw_output_sha256"] == out.raw_sha256
    assert norm["inputs"] == [{"sha256": out.raw_sha256, "role": "parent"}, {"sha256": out.run_sha256, "role": "parent"}]
    assert verify_case(populated.case_dir).outcome == "PASS"


def test_assertions_link_back_to_raw_tags(populated, tmp_path):
    """Covers: T-EXTRACT-003"""
    out = extract(populated, populated.shas["a"], FakeAdapter(_script(tmp_path, ECHO)))
    doc = strict_loads(populated.vault.read_verified(out.assertion_set_sha256).decode("utf-8"))
    assert doc["extraction_run_id"] == out.run["id"]
    for a in doc["assertions"]:
        schemas.validate("metadata-assertion", a)
        assert a["source"]["extraction_run_id"] == out.run["id"]
        assert a["evidence_sha256"] == populated.shas["a"]
    by_key = {a["canonical_key"]: a for a in doc["assertions"]}
    assert by_key["media.duration_s"]["value"] == str(len(b"\xff\xd8synthetic image A"))
    assert by_key["file.type"]["source"]["raw_tag"] == "Fake:Suffix"


def test_failed_tool_is_recorded_without_assertions(populated, tmp_path):
    """Covers: T-EXTRACT-002"""
    script = _script(tmp_path, "import sys\nsys.stderr.write('cannot parse')\nsys.exit(1)\n")
    out = extract(populated, populated.shas["a"], FakeAdapter(script))
    assert out.run["outcome"] == "error" and out.assertions == []
    raw = strict_loads(populated.vault.read_verified(out.raw_sha256).decode("utf-8"))
    assert raw["schema"] == "geoworkosint.extractor-failure/1" and "cannot parse" in raw["stderr"]
    assert list(populated.store.events())[-1]["type"] == "derive"


def test_normaliser_fault_becomes_an_incident(populated, tmp_path):
    """Covers: T-EXTRACT-003"""
    bad = FakeAdapter(_script(tmp_path, ECHO), partials=lambda raw: [Partial("made.up_key", "x", "T", "x", "embedded_device")])
    out = extract(populated, populated.shas["a"], bad)
    assert out.assertions == []
    last = list(populated.store.events())[-1]
    assert last["type"] == "incident" and "unknown key" in last["params"]["detail"]


def test_float_from_normaliser_is_refused(populated, tmp_path):
    """Covers: T-EXTRACT-003"""
    bad = FakeAdapter(_script(tmp_path, ECHO), partials=lambda raw: [Partial("device.make", 1.5, "T", "1.5", "embedded_device")])
    out = extract(populated, populated.shas["a"], bad)
    assert out.assertions == [] and list(populated.store.events())[-1]["type"] == "incident"


def test_unavailable_tool_records_nothing(populated, tmp_path):
    """Covers: T-EXTRACT-002"""
    class Missing(FakeAdapter):
        def tool(self):
            return None

    before = populated.store.head()
    with pytest.raises(ToolUnavailable):
        extract(populated, populated.shas["a"], Missing(_script(tmp_path, ECHO)))
    assert populated.store.head() == before


def test_extraction_of_tombstoned_object_refused(populated, tmp_path):
    """Covers: T-EXTRACT-002"""
    from geoworkosint.case import CaseError

    populated.tombstone(populated.shas["b"], "Removed under data-protection request", authorised_by="u_leong")
    with pytest.raises(CaseError):
        extract(populated, populated.shas["b"], FakeAdapter(_script(tmp_path, ECHO)))


# -------------------------------------------------------------- helpers

@pytest.mark.parametrize("value,expected", [
    ("12.500", "12.5"), ("-0.0", "0"), ("1E+2", "100"), (7, "7"), ("abc", None), ("NaN", None), (True, None),
    ("51.50740000", "51.5074"),
])
def test_decimal_conversion(value, expected):
    """Covers: T-EXTRACT-003"""
    from decimal import Decimal

    assert to_decimal_str(Decimal(value) if isinstance(value, str) and value not in ("abc",) and not value.startswith("N") else value) == expected


@pytest.mark.parametrize("text,expected", [
    ("+51.5074-000.1278/", ("51.5074", "-0.1278", None)),
    ("+35.6895+139.6917+040.000/", ("35.6895", "139.6917", "40")),
    ("-33.8688+151.2093CRSWGS_84/", ("-33.8688", "151.2093", None)),
    ("+95.0+010.0/", None),
    ("garbage", None),
])
def test_iso6709_parsing(text, expected):
    """Covers: T-EXTRACT-003"""
    assert parse_iso6709(text) == expected


def test_vocabulary_value_types_are_known():
    """Covers: T-EXTRACT-003"""
    from geoworkosint.extract.base import VALUE_TYPES

    assert set(VOCABULARY.values()) <= VALUE_TYPES
    import re

    for key in VOCABULARY:
        assert re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", key), key


@pytest.mark.parametrize("text,expected", [
    ("3.1390\u00b0N 101.6869\u00b0E / 3.138992\u00b0N 101.686890\u00b0E", [("3.139", "101.6869"), ("3.138992", "101.68689")]),
    ("33.8688\u00b0S 151.2093\u00b0E", [("-33.8688", "151.2093")]),
    ("51.5\u00b0N 0.1278\u00b0W", [("51.5", "-0.1278")]),
    ("95.0\u00b0N 10.0\u00b0E", []),
    ("somewhere", []),
])
def test_readable_position_parsing(text, expected):
    """Covers: T-EXTRACT-003"""
    from geoworkosint.extract.base import parse_hemisphere_pairs

    assert parse_hemisphere_pairs(text) == expected
