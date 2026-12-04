"""Running an extractor on a case object and recording everything it produced.

One extraction produces two ledger events:

1. ``derive`` (extraction): parent = the evidence; outputs = the extractor's raw
   output (byte for byte) and an extraction-run record.
2. ``derive`` (normalisation): parents = the raw output and the run record;
   output = an assertion set, each assertion naming the raw tag and raw value
   it came from.

Raw output is never edited. Records are canonical JSON validated against the
project schemas before anything is written.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from geoworkosint_verifier.canonical import canonicalize

from .. import __version__, schemas
from ..case import Case, CaseError, new_event_id
from .base import DECIMAL_TYPES, VALUE_TYPES, VOCABULARY, Adapter, Partial, to_decimal_str

ASSERTION_SET_SCHEMA = "geoworkosint.assertion-set/1"


class ToolUnavailable(CaseError):
    pass


@dataclass
class ExtractionOutcome:
    run: dict[str, Any]
    run_sha256: str
    raw_sha256: str
    assertions: list[dict[str, Any]]
    assertion_set_sha256: str | None


def _rid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _original_name(case: Case, sha: str) -> str:
    from ..inventory import build_inventory

    rec = build_inventory(case.case_dir, check_integrity=False).get(sha)
    return rec.names[0] if rec and rec.names else ""


def build_assertion(partial: Partial, *, case_id: str, event_id: str, evidence_sha: str, run_id: str) -> dict[str, Any]:
    if partial.canonical_key not in VOCABULARY:
        raise ValueError(f"normaliser used an unknown key {partial.canonical_key!r}")
    value_type = partial.value_type or VOCABULARY[partial.canonical_key]
    if value_type not in VALUE_TYPES:
        raise ValueError(f"unknown value type {value_type!r}")
    value = partial.value
    if value_type in DECIMAL_TYPES:
        value = to_decimal_str(value)
        if value is None:
            raise ValueError(f"{partial.canonical_key}: not a decimal: {partial.value!r}")
    elif value_type == "integer":
        if isinstance(value, bool) or not (isinstance(value, int) or (to_decimal_str(value) or "x").lstrip("-").isdigit()):
            raise ValueError(f"{partial.canonical_key}: not an integer: {value!r}")
        value = int(to_decimal_str(value)) if not isinstance(value, int) else value
    elif value_type == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{partial.canonical_key}: not a boolean: {value!r}")
    elif value is not None:
        if isinstance(value, float):
            raise ValueError(f"{partial.canonical_key}: float values are not allowed")
        value = str(value)
    record = {
        "id": _rid("ma"),
        "case_id": case_id,
        "created_event_id": event_id,
        "supersedes": None,
        "evidence_sha256": evidence_sha,
        "canonical_key": partial.canonical_key,
        "value": value,
        "value_type": value_type,
        "timezone_status": partial.timezone_status,
        "source": {"extraction_run_id": run_id, "raw_tag": partial.raw_tag[:300] or "?",
                   "raw_value": partial.raw_value[:65536]},
        "reliability_class": partial.reliability_class,
        "flags": sorted(set(partial.flags)),
    }
    schemas.validate("metadata-assertion", record)
    return record


def extract(case: Case, evidence_sha: str, adapter: Adapter, justification: str = "") -> ExtractionOutcome:
    tool = adapter.tool()
    if tool is None:
        raise ToolUnavailable(f"{adapter.name} is not installed (or not found on PATH)")
    data = case._verified(evidence_sha, f"extract with {adapter.name}")
    result = adapter.run(data, _original_name(case, evidence_sha))
    return record_result(case, evidence_sha, adapter, tool, result, justification)


def record_result(case: Case, evidence_sha: str, adapter: Adapter, tool, result, justification: str = "") -> ExtractionOutcome:
    """Record an extractor's result (raw output, run record, normalised assertions) against an object."""

    if result.outcome == "ok":
        raw = result.stdout
    else:
        raw = canonicalize({
            "schema": "geoworkosint.extractor-failure/1",
            "outcome": result.outcome,
            "returncode": result.returncode,
            "stderr": result.stderr.decode("utf-8", "replace")[:100000],
        })
    raw_sha = hashlib.sha256(raw).hexdigest()
    tool_record = tool.record(adapter.args())

    event_id = new_event_id()
    run = {
        "id": _rid("xr"),
        "case_id": case.case_id,
        "created_event_id": event_id,
        "supersedes": None,
        "evidence_sha256": evidence_sha,
        "tool": tool_record,
        "raw_output_sha256": raw_sha,
        "outcome": result.outcome,
        "isolation": result.isolation,
    }
    schemas.validate("extraction-run", run)
    run_bytes = canonicalize(run)
    case.derive_many(
        [evidence_sha],
        [(raw, "raw_extractor_output"), (run_bytes, "extraction_run")],
        tool=tool_record,
        params={"extractor": adapter.name, "outcome": result.outcome, "isolation": result.isolation,
                "duration_ms": result.duration_ms},
        justification=justification or f"Metadata extraction with {adapter.name}",
        event_id=event_id,
    )
    run_sha = hashlib.sha256(run_bytes).hexdigest()
    if result.outcome != "ok":
        return ExtractionOutcome(run, run_sha, raw_sha, [], None)

    try:
        partials = adapter.normalise(raw)
        norm_event = new_event_id()
        assertions = [build_assertion(p, case_id=case.case_id, event_id=norm_event, evidence_sha=evidence_sha,
                                      run_id=run["id"]) for p in partials]
    except Exception as exc:  # a normaliser fault must be visible, not silent
        case.record_incident("software_fault", f"Normaliser for {adapter.name} failed on run {run['id']}: {exc}"[:4000])
        return ExtractionOutcome(run, run_sha, raw_sha, [], None)
    doc = {
        "schema": ASSERTION_SET_SCHEMA,
        "extraction_run_id": run["id"],
        "evidence_sha256": evidence_sha,
        "assertions": assertions,
    }
    doc_bytes = canonicalize(doc)
    case.derive_many(
        [raw_sha, run_sha],
        [(doc_bytes, "metadata_assertions")],
        tool={"name": f"geoworkosint.normalise.{adapter.name}", "version": __version__, "binary_sha256": None, "args": []},
        params={"assertions": len(assertions)},
        justification=f"Normalised {adapter.name} output",
        event_id=norm_event,
    )
    return ExtractionOutcome(run, run_sha, raw_sha, assertions, hashlib.sha256(doc_bytes).hexdigest())
