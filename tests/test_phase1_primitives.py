"""Phase 1: canonicalisation and Merkle tree primitives."""

from __future__ import annotations

import hashlib
import json

import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st

from geoworkosint_verifier.canonical import MAX_SAFE_INTEGER, CanonicalisationError, canonicalize
from geoworkosint_verifier.events import StrictJSONError, compute_event_hash, strict_loads
from geoworkosint_verifier.merkle import inclusion_proof, leaf_hash, node_hash, tree_hash, verify_inclusion

# Strings without lone surrogates (which are not valid Unicode and are rejected).
text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=20)
safe_int = st.integers(min_value=-MAX_SAFE_INTEGER, max_value=MAX_SAFE_INTEGER)
json_values = st.recursive(
    st.none() | st.booleans() | safe_int | text,
    lambda children: st.lists(children, max_size=5) | st.dictionaries(text, children, max_size=5),
    max_leaves=25,
)


# ----------------------------------------------------------------- canonicalisation

@settings(max_examples=400, deadline=None)
@given(json_values)
def test_canonicaliser_matches_independent_rfc8785_implementation(value):
    """The first-party canonicaliser agrees byte-for-byte with an independent
    RFC 8785 implementation on every float-free JSON value.

    Covers: T-LEDGER-011
    """
    assert canonicalize(value) == rfc8785.dumps(value)


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(text, json_values, max_size=8))
def test_hash_independent_of_insertion_order(d):
    """Covers: T-LEDGER-011"""
    reordered = dict(reversed(list(d.items())))
    assert canonicalize(d) == canonicalize(reordered)


def test_key_order_uses_utf16_code_units():
    """U+FB01 sorts after U+1F600 in UTF-16 (0xFB01 > 0xD83D) though not in code points.

    Covers: T-LEDGER-011
    """
    value = {"ﬁ": 1, "\U0001F600": 2, "a": 3}
    assert canonicalize(value) == '{"a":3,"\U0001F600":2,"ﬁ":1}'.encode("utf-8")
    assert canonicalize(value) == rfc8785.dumps(value)


def test_string_escaping():
    """Covers: T-LEDGER-011"""
    assert canonicalize("a\"b\\c\n\u0001/é") == b'"a\\"b\\\\c\\n\\u0001/\xc3\xa9"'


@pytest.mark.parametrize(
    "bad",
    [1.0, {"x": 0.5}, [float("nan")], MAX_SAFE_INTEGER + 1, -(MAX_SAFE_INTEGER + 1), {1: "x"}, "\ud800", b"bytes", {"s": {1, 2}}],
    ids=["float", "nested-float", "nan", "big-int", "big-negative", "int-key", "lone-surrogate", "bytes", "set"],
)
def test_canonicaliser_rejects_values_outside_the_subset(bad):
    """Covers: T-LEDGER-011"""
    with pytest.raises(CanonicalisationError):
        canonicalize(bad)


@pytest.mark.parametrize("bad", ['{"a":1.5}', '{"a":1e3}', '{"a":NaN}', '{"a":1,"a":2}'])
def test_strict_loader_rejects_floats_constants_and_duplicates(bad):
    """Covers: T-LEDGER-011"""
    with pytest.raises(StrictJSONError):
        strict_loads(bad)


def test_event_hash_excludes_only_hash_and_signature():
    """Covers: T-LEDGER-011"""
    ev = {"a": 1, "event_hash": "x", "signature": "y"}
    assert compute_event_hash(ev) == hashlib.sha256(b'{"a":1}').hexdigest()
    assert compute_event_hash({**ev, "event_hash": "z", "signature": "w"}) == compute_event_hash(ev)
    assert compute_event_hash({**ev, "a": 2}) != compute_event_hash(ev)


# ---------------------------------------------------------------------------- Merkle

def _reference_tree_hash(leaves):
    """Direct transcription of the RFC 9162 MTH definition, kept separate on purpose."""
    n = len(leaves)
    if n == 0:
        return hashlib.sha256(b"").digest()
    if n == 1:
        return hashlib.sha256(b"\x00" + leaves[0]).digest()
    k = 1 << ((n - 1).bit_length() - 1)
    return hashlib.sha256(b"\x01" + _reference_tree_hash(leaves[:k]) + _reference_tree_hash(leaves[k:])).digest()


def test_merkle_small_trees_by_hand():
    """Covers: T-LEDGER-010"""
    a, b, c = b"a", b"b", b"c"
    assert tree_hash([]) == hashlib.sha256(b"").digest()
    assert tree_hash([a]) == leaf_hash(a)
    assert tree_hash([a, b]) == node_hash(leaf_hash(a), leaf_hash(b))
    assert tree_hash([a, b, c]) == node_hash(node_hash(leaf_hash(a), leaf_hash(b)), leaf_hash(c))


@settings(max_examples=60, deadline=None)
@given(st.lists(st.binary(min_size=1, max_size=8), min_size=0, max_size=40))
def test_merkle_matches_reference_definition(leaves):
    """Covers: T-LEDGER-010"""
    assert tree_hash(leaves) == _reference_tree_hash(leaves)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.binary(min_size=1, max_size=8), min_size=1, max_size=40), st.data())
def test_inclusion_proofs_verify_and_detect_tampering(leaves, data):
    """Covers: T-LEDGER-010"""
    root = tree_hash(leaves)
    n = len(leaves)
    for i in range(n):
        proof = inclusion_proof(i, leaves)
        assert verify_inclusion(i, n, leaves[i], proof, root)
    i = data.draw(st.integers(0, n - 1))
    proof = inclusion_proof(i, leaves)
    assert not verify_inclusion(i, n, leaves[i] + b"!", proof, root)
    # A proof does not by itself bind the tree size (a path can be valid for
    # several sizes); the size is bound by the signed checkpoint that states it.
    assert not verify_inclusion(n, n, leaves[i], proof, root)
    if proof:
        j = data.draw(st.integers(0, len(proof) - 1))
        bad = list(proof)
        bad[j] = bytes(32) if bad[j] != bytes(32) else b"\x01" * 32
        assert not verify_inclusion(i, n, leaves[i], bad, root)
        assert not verify_inclusion(i, n, leaves[i], proof[:-1], root)
    if n > 1:
        other = (i + 1) % n
        if leaves[other] != leaves[i]:
            assert not verify_inclusion(other, n, leaves[i], proof, root)
