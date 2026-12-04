"""Phase 1: audit ledger, keys, checkpoints, anchors and tamper detection."""

from __future__ import annotations

import copy
import sqlite3

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import db_path, jsonl_path, load_events, raw_rows, rewrite_both, rewrite_db
from geoworkosint import schemas
from geoworkosint.case import Case, CaseIntegrityError
from geoworkosint.keys import Signer
from geoworkosint.ledger import LedgerError
from geoworkosint_verifier.events import compute_event_hash, signing_message
from geoworkosint_verifier.merkle import tree_hash
from geoworkosint_verifier.verify import verify_case
from local_tsa import OPENSSL, FailingTSA, LocalTSA

needs_openssl = pytest.mark.skipif(OPENSSL is None, reason="openssl command not available")


def _resign(ev: dict, signer: Signer) -> dict:
    ev = dict(ev)
    ev["event_hash"] = compute_event_hash(ev)
    ev["signature"] = signer.sign(signing_message(ev["event_hash"]))
    return ev


def _rechain(events: list[dict], signer: Signer, start: int = 0) -> list[dict]:
    """Recompute hashes and signatures from ``start`` onwards, as a key holder could."""
    out = [dict(e) for e in events]
    for i in range(start, len(out)):
        if i > 0:
            out[i]["prev_hash"] = out[i - 1]["event_hash"]
        out[i] = _resign(out[i], signer)
    return out


# -------------------------------------------------------------- recording actions

def test_each_action_is_one_contiguous_event(populated):
    """Covers: T-LEDGER-001"""
    events = list(populated.store.events())
    assert [e["seq"] for e in events] == list(range(len(events)))
    assert [e["type"] for e in events] == ["case.create", "ingest", "ingest", "view", "derive", "checkpoint", "note"]
    assert events[0]["prev_hash"] == "0" * 64
    for prev, ev in zip(events, events[1:]):
        assert ev["prev_hash"] == prev["event_hash"]


def test_every_written_event_is_schema_valid(populated):
    """Covers: T-LEDGER-002"""
    populated.change_config("display.blur_graphic", True, False, "Reviewer requested unblurred view")
    populated.record_incident("clock_anomaly", "System clock adjusted by operator")
    for ev in populated.store.events():
        schemas.validate("ledger-event", ev)


def test_invalid_event_is_not_written(case):
    """Covers: T-LEDGER-002"""
    from jsonschema import ValidationError

    before = case.store.head()
    with pytest.raises(ValidationError):
        case.revoke_key("ed25519:" + "a" * 64, "because", "x")  # reason outside the enum
    assert case.store.head() == before


def test_floats_cannot_enter_the_ledger(case):
    """Covers: T-LEDGER-002"""
    from geoworkosint_verifier.canonical import CanonicalisationError

    before = case.store.head()
    with pytest.raises(CanonicalisationError):
        case.change_config("grid.resolution_m", "50", 12.5, "float should be refused")
    assert case.store.head() == before


def test_mirror_matches_database(populated):
    """Covers: T-LEDGER-002"""
    lines = jsonl_path(populated.case_dir).read_text(encoding="utf-8").splitlines()
    assert lines == [body for _, _, body in raw_rows(populated.case_dir)]


# ---------------------------------------------------------------- tamper detection

def test_edit_in_database_detected(populated):
    """Covers: T-LEDGER-003"""
    rows = raw_rows(populated.case_dir)
    seq, h, body = rows[1]
    rows[1] = (seq, h, body.replace('"test import"', '"edited text"'))
    rewrite_db(populated.case_dir, rows)
    codes = verify_case(populated.case_dir).codes("FAIL")
    assert {"hash-mismatch", "mirror-divergence"} <= codes


def test_consistent_edit_in_both_stores_detected(populated):
    """Covers: T-LEDGER-003"""
    events = load_events(populated.case_dir)
    events[1]["justification"] = "edited text"
    rewrite_both(populated.case_dir, events)
    assert "hash-mismatch" in verify_case(populated.case_dir).codes("FAIL")


def test_non_canonical_storage_detected(populated):
    """Covers: T-LEDGER-003"""
    rows = raw_rows(populated.case_dir)
    seq, h, body = rows[2]
    rows[2] = (seq, h, body.replace('{"schema"', '{ "schema"', 1) if '{"schema"' in body else body.replace("{", "{ ", 1))
    rewrite_db(populated.case_dir, rows)
    assert "not-canonical" in verify_case(populated.case_dir).codes("FAIL")


def test_deleted_event_detected(populated):
    """Covers: T-LEDGER-004"""
    events = load_events(populated.case_dir)
    del events[3]
    rewrite_both(populated.case_dir, events)
    assert {"seq-gap", "chain-break"} & verify_case(populated.case_dir).codes("FAIL")


def test_reordered_events_detected(populated):
    """Covers: T-LEDGER-004"""
    events = load_events(populated.case_dir)
    events[1], events[2] = events[2], events[1]
    rewrite_both(populated.case_dir, events)
    assert {"seq-gap", "chain-break"} <= verify_case(populated.case_dir).codes("FAIL")
    for i, e in enumerate(events):  # renumbering the moved events breaks their hashes instead
        e["seq"] = i
    rewrite_both(populated.case_dir, events)
    assert {"chain-break", "hash-mismatch"} <= verify_case(populated.case_dir).codes("FAIL")


def test_truncation_after_witness_detected(populated):
    """Truncation is only detectable against something held outside the case.

    Covers: T-LEDGER-004
    """
    hashes = populated.store.hashes()
    witness = (len(hashes), tree_hash([bytes.fromhex(h) for h in hashes]).hex())
    events = load_events(populated.case_dir)[:-2]
    rewrite_both(populated.case_dir, events)
    plain = verify_case(populated.case_dir)
    assert "FAIL" != plain.outcome  # the shortened log is internally consistent
    assert "witness-truncated" in verify_case(populated.case_dir, witnesses=[witness]).codes("FAIL")


def test_rewrite_by_key_holder_detected_by_witness(populated, signer):
    """Someone holding the genuine key can re-sign a rewritten history; only an
    external witness (or anchor) exposes it.

    Covers: T-LEDGER-004
    """
    hashes = populated.store.hashes()
    witness = (len(hashes), tree_hash([bytes.fromhex(h) for h in hashes]).hex())
    events = load_events(populated.case_dir)
    events[1]["justification"] = "rewritten"
    events = _rechain(events, signer, start=1)
    # fix up the checkpoint so the forged log is internally perfect
    cp = next(i for i, e in enumerate(events) if e["type"] == "checkpoint")
    events[cp]["params"]["root"] = tree_hash([bytes.fromhex(e["event_hash"]) for e in events[:cp]]).hex()
    events = _rechain(events, signer, start=cp)
    rewrite_both(populated.case_dir, events)
    assert verify_case(populated.case_dir).outcome != "FAIL"
    assert "witness-mismatch" in verify_case(populated.case_dir, witnesses=[witness]).codes("FAIL")


MUTABLE_PATHS = [
    ("justification",), ("time_utc",), ("type",), ("params",), ("actor", "user_id"),
    ("outputs",), ("inputs",), ("case_id",), ("event_id",), ("environment", "os"), ("tool",), ("seq",),
]


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.data())
def test_any_single_field_change_is_detected(populated, data):
    """Property: changing any field of any event, consistently in both stores and
    without the signing key, never passes verification.

    Covers: T-LEDGER-005
    """
    original = load_events(populated.case_dir)
    try:
        events = copy.deepcopy(original)
        i = data.draw(st.integers(0, len(events) - 1), label="event")
        path = data.draw(st.sampled_from(MUTABLE_PATHS), label="field")
        target = events[i]
        for key in path[:-1]:
            target = target[key]
        old = target[path[-1]]
        replacements = {
            str: lambda v: v + "x" if not v.startswith("2") else v.replace("2", "3", 1),
            int: lambda v: v + 1,
            dict: lambda v: {**v, "injected": "1"},
            list: lambda v: v + [{"sha256": "f" * 64, "role": "x"}],
            type(None): lambda v: {"name": "x", "version": "1", "binary_sha256": None, "args": []},
        }
        target[path[-1]] = replacements[type(old)](old)
        rewrite_both(populated.case_dir, events)
        assert verify_case(populated.case_dir).outcome == "FAIL"
    finally:
        rewrite_both(populated.case_dir, original)


# ------------------------------------------------------------------ signatures and keys

def test_signature_by_outsider_detected(populated):
    """Covers: T-LEDGER-006"""
    outsider = Signer.generate("u_leong")
    events = load_events(populated.case_dir)
    events[2]["actor"]["key_id"] = outsider.key_id
    events = _rechain(events, outsider, start=2)
    rewrite_both(populated.case_dir, events)
    assert "unknown-key" in verify_case(populated.case_dir).codes("FAIL")


def test_forged_signature_detected(populated):
    """Covers: T-LEDGER-006"""
    events = load_events(populated.case_dir)
    sig = events[3]["signature"]
    events[3]["signature"] = ("0" if sig[0] != "0" else "1") + sig[1:]
    rewrite_both(populated.case_dir, events)
    assert "bad-signature" in verify_case(populated.case_dir).codes("FAIL")


def test_actor_name_must_match_key_owner(populated, signer):
    """Covers: T-LEDGER-006"""
    events = load_events(populated.case_dir)
    events[2]["actor"]["user_id"] = "u_someone_else"
    events = _rechain(events, signer, start=2)
    rewrite_both(populated.case_dir, events)
    assert "actor-mismatch" in verify_case(populated.case_dir).codes("FAIL")


def test_signature_not_reusable_across_domains(signer):
    """Covers: T-LEDGER-006"""
    from geoworkosint_verifier.events import verify_signature

    h = "ab" * 32
    sig = signer.sign(bytes.fromhex(h))  # signed without the domain prefix
    assert not verify_signature(signer.public_key_hex, signing_message(h), sig)


def test_second_user_key_lifecycle(populated, signer, tmp_path):
    """Covers: T-LEDGER-007"""
    reviewer = Signer.generate("u_reviewer")
    populated.add_key(reviewer.public_key_hex, "u_reviewer", "A Reviewer", "Second reviewer joins")
    populated.close()
    with Case.open(populated.case_dir, reviewer) as c2:
        c2.note("reviewer was here")
        c2.revoke_key(reviewer.key_id, "user_left", "Reviewer left the investigation")
    with pytest.raises(PermissionError):
        Case.open(populated.case_dir, reviewer)
    report = verify_case(populated.case_dir)
    assert report.outcome != "FAIL", [str(f) for f in report.findings]
    assert report.facts["keys_introduced"] == 2 and report.facts["keys_active"] == 1


def test_revoked_key_cannot_sign_later_events(populated, signer):
    """Covers: T-LEDGER-007"""
    reviewer = Signer.generate("u_reviewer")
    populated.add_key(reviewer.public_key_hex, "u_reviewer", "A Reviewer", "joins")
    populated.revoke_key(reviewer.key_id, "compromised", "laptop stolen")
    populated.note("after revocation")
    events = load_events(populated.case_dir)
    last = events[-1]
    last["actor"] = {"user_id": "u_reviewer", "key_id": reviewer.key_id}
    events[-1] = _resign(last, reviewer)
    rewrite_both(populated.case_dir, events)
    assert "key-inactive" in verify_case(populated.case_dir).codes("FAIL")


def test_key_cannot_sign_before_introduction(populated):
    """Covers: T-LEDGER-007"""
    reviewer = Signer.generate("u_reviewer")
    populated.add_key(reviewer.public_key_hex, "u_reviewer", "A Reviewer", "joins")
    events = load_events(populated.case_dir)
    k = len(events) - 1  # the key.create event itself
    events[k]["actor"] = {"user_id": "u_reviewer", "key_id": reviewer.key_id}
    events[k] = _resign(events[k], reviewer)
    rewrite_both(populated.case_dir, events)
    assert {"unknown-key", "key-inactive"} & verify_case(populated.case_dir).codes("FAIL")


def test_keys_cannot_be_reintroduced(populated):
    """Covers: T-LEDGER-007"""
    reviewer = Signer.generate("u_reviewer")
    populated.add_key(reviewer.public_key_hex, "u_reviewer", "A Reviewer", "joins")
    populated.revoke_key(reviewer.key_id, "superseded", "rotated")
    populated.add_key(reviewer.public_key_hex, "u_reviewer", "A Reviewer", "rejoins with old key")
    assert "key-create" in verify_case(populated.case_dir).codes("FAIL")


def test_open_with_unknown_key_refused(populated):
    """Covers: T-LEDGER-007"""
    populated.close()
    with pytest.raises(PermissionError):
        Case.open(populated.case_dir, Signer.generate("u_leong"))


def test_key_file_round_trip(tmp_path, signer):
    """Covers: T-LEDGER-007"""
    path = tmp_path / "key.pem"
    signer.save(path, "correct horse battery staple")
    loaded = Signer.load(path, "correct horse battery staple", "u_leong")
    assert loaded.key_id == signer.key_id
    with pytest.raises(ValueError):
        Signer.load(path, "wrong passphrase here", "u_leong")
    with pytest.raises(FileExistsError):
        signer.save(path, "correct horse battery staple")
    with pytest.raises(ValueError):
        signer.to_pem("short")


# ------------------------------------------------------------- checkpoints and anchors

@needs_openssl
def test_anchor_verified_against_trusted_root(populated):
    """Covers: T-LEDGER-008"""
    tsa = LocalTSA()
    ev = populated.anchor(tsa)
    assert ev["params"]["status"] == "ok"
    report = verify_case(populated.case_dir, tsa_roots=[tsa.root_cert])
    assert report.outcome == "PASS", [str(f) for f in report.findings]
    assert "anchor-verified" in report.codes()
    assert report.facts["anchored_events"] == ev["params"]["checkpoint_seq"]


@needs_openssl
def test_anchor_without_trusted_root_is_not_counted(populated):
    """Covers: T-LEDGER-008"""
    populated.anchor(LocalTSA())
    report = verify_case(populated.case_dir)
    assert "anchor-signature-unchecked" in report.codes("WARN")
    assert report.facts["anchored_events"] == 0


@needs_openssl
def test_anchor_from_untrusted_authority_fails(populated):
    """Covers: T-LEDGER-008"""
    populated.anchor(LocalTSA())
    other = LocalTSA()
    assert "anchor-signature" in verify_case(populated.case_dir, tsa_roots=[other.root_cert]).codes("FAIL")


@needs_openssl
def test_anchor_token_transplanted_from_another_checkpoint_fails(populated, signer):
    """Covers: T-LEDGER-008"""
    tsa = LocalTSA()
    populated.anchor(tsa)
    populated.note("more work")
    populated.anchor(tsa)
    events = load_events(populated.case_dir)
    anchors = [i for i, e in enumerate(events) if e["type"] == "anchor"]
    events[anchors[1]]["params"]["token_b64"] = events[anchors[0]]["params"]["token_b64"]
    events = _rechain(events, signer, start=anchors[1])
    rewrite_both(populated.case_dir, events)
    assert "anchor-imprint" in verify_case(populated.case_dir, tsa_roots=[tsa.root_cert]).codes("FAIL")


def test_garbage_anchor_token_fails(populated, signer):
    """Covers: T-LEDGER-008"""
    populated.anchor(FailingTSA())
    events = load_events(populated.case_dir)
    a = events[-1]
    a["params"] = {k: v for k, v in a["params"].items() if k != "error"}
    a["params"].update(status="ok", token_b64="bm90IGEgdG9rZW4=")
    events[-1] = _resign(a, signer)
    rewrite_both(populated.case_dir, events)
    assert "anchor-token" in verify_case(populated.case_dir).codes("FAIL")


def test_failed_anchor_is_recorded_and_reported(populated):
    """Covers: T-LEDGER-009"""
    ev = populated.anchor(FailingTSA())
    assert ev["params"]["status"] == "failed" and "unreachable" in ev["params"]["error"]
    report = verify_case(populated.case_dir)
    assert "anchor-failed" in report.codes("WARN")
    assert report.outcome == "WARN"


def test_checkpoint_root_covers_preceding_events(populated):
    """Covers: T-LEDGER-010"""
    events = list(populated.store.events())
    cp = next(e for e in events if e["type"] == "checkpoint")
    assert cp["params"]["tree_size"] == cp["seq"]
    assert cp["params"]["root"] == tree_hash([bytes.fromhex(e["event_hash"]) for e in events[: cp["seq"]]]).hex()


def test_forged_checkpoint_root_detected(populated, signer):
    """Covers: T-LEDGER-010"""
    events = load_events(populated.case_dir)
    cp = next(i for i, e in enumerate(events) if e["type"] == "checkpoint")
    events[cp]["params"]["root"] = "ab" * 32
    events = _rechain(events, signer, start=cp)
    rewrite_both(populated.case_dir, events)
    assert "checkpoint-root" in verify_case(populated.case_dir).codes("FAIL")


# ------------------------------------------------------- operational records (s 90A)

def test_configuration_and_incidents_recorded(populated):
    """Covers: T-LEDGER-012"""
    populated.change_config("vault.second_digest", "sha3_256", None, "Second digest disabled for test")
    populated.record_incident("software_fault", "Extractor crashed and was restarted")
    types = [e["type"] for e in populated.store.events()]
    assert types[-2:] == ["config.change", "incident"]
    assert populated.verify().outcome == "PASS"


def test_events_record_environment(populated):
    """Covers: T-LEDGER-012"""
    for ev in populated.store.events():
        env = ev["environment"]
        assert env["app_version"] and env["python"] and env["os"]


# ----------------------------------------------------------------- append-only store

def test_triggers_block_update_and_delete(populated):
    """Covers: T-LEDGER-013"""
    con = sqlite3.connect(db_path(populated.case_dir))
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute("UPDATE events SET body = 'x' WHERE seq = 1")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute("DELETE FROM events WHERE seq = 1")
    finally:
        con.close()


def test_mirror_behind_is_caught_up_and_reported(populated):
    """Covers: T-LEDGER-013"""
    path = jsonl_path(populated.case_dir)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:-2]), encoding="utf-8")
    assert "mirror-behind" in verify_case(populated.case_dir).codes("WARN")
    assert populated.store.sync_mirror() == 2
    assert verify_case(populated.case_dir).outcome == "PASS"


def test_mirror_ahead_or_partial_refused(populated):
    """Covers: T-LEDGER-013"""
    path = jsonl_path(populated.case_dir)
    original = path.read_bytes()
    path.write_bytes(original + b'{"partial":')
    with pytest.raises(LedgerError):
        populated.note("should not be mirrored")
    assert "mirror-partial-line" in verify_case(populated.case_dir).codes("FAIL")
    path.write_bytes(original + original.splitlines(keepends=True)[-1])
    with pytest.raises(LedgerError):
        populated.store.sync_mirror()
    assert "mirror-ahead" in verify_case(populated.case_dir).codes("FAIL")


def test_create_refuses_existing_ledger(populated, signer):
    """Covers: T-LEDGER-013"""
    from geoworkosint.case import CaseError

    with pytest.raises(CaseError):
        Case.create(populated.case_dir, "again", signer, "x")


def test_damaged_case_refused_unless_explicitly_allowed(populated, signer):
    """Covers: T-LEDGER-013"""
    rows = raw_rows(populated.case_dir)
    seq, h, body = rows[1]
    rows[1] = (seq, h, body.replace('"test import"', '"edited text"'))
    rewrite_db(populated.case_dir, rows)
    populated.close()
    with pytest.raises(CaseIntegrityError):
        Case.open(populated.case_dir, signer)
    with Case.open(populated.case_dir, signer, allow_damaged=True) as c:
        last = list(c.store.events())[-1]
    assert last["type"] == "incident" and "hash-mismatch" in last["params"]["detail"]
