"""Phase 0: schema tests."""

from __future__ import annotations

import copy
import json

import pytest
from jsonschema import Draft202012Validator

from geoworkosint import schemas

MUTATIONS = json.loads((schemas.EXAMPLES_DIR / "invalid_mutations.json").read_text(encoding="utf-8"))


def _example(stem: str):
    return json.loads((schemas.EXAMPLES_DIR / f"{stem}.valid.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", schemas.SCHEMA_NAMES)
def test_schema_is_valid_draft_2020_12(name):
    """Covers: T-GOV-005"""
    Draft202012Validator.check_schema(schemas.load_schema(name))


@pytest.mark.parametrize("path", sorted(schemas.EXAMPLES_DIR.glob("*.valid.json")), ids=lambda p: p.name)
def test_valid_examples_validate(path):
    """Covers: T-GOV-005"""
    stem = path.name[: -len(".valid.json")]
    instance = json.loads(path.read_text(encoding="utf-8"))
    assert schemas.errors(schemas.schema_for_example(stem), instance) == []


def test_every_schema_has_an_example():
    """Covers: T-GOV-005"""
    stems = {p.name[: -len(".valid.json")] for p in schemas.EXAMPLES_DIR.glob("*.valid.json")}
    covered = {schemas.schema_for_example(s) for s in stems}
    assert covered == set(schemas.SCHEMA_NAMES)


def test_schema_ids_are_unique_and_resolvable():
    """Covers: T-GOV-005"""
    ids = [schemas.load_schema(n)["$id"] for n in (*schemas.SCHEMA_NAMES, "common")]
    assert len(ids) == len(set(ids))
    for i in ids:
        assert schemas.registry().get_or_retrieve(i).value is not None


def _apply(instance, op, path, value):
    target = instance
    for key in path[:-1]:
        target = target[key]
    if op == "set":
        target[path[-1]] = value
    elif op == "del":
        del target[path[-1]]
    else:  # pragma: no cover - guards the fixture file itself
        raise AssertionError(f"unknown op {op}")


@pytest.mark.parametrize("m", MUTATIONS, ids=[m["description"] for m in MUTATIONS])
def test_invalid_mutations_fail_for_the_intended_reason(m):
    """Each mutation starts from an example that is valid, so a failure can only
    come from the mutation. Where the fixture states a keyword and path, at least
    one error (or a sub-error of a oneOf/anyOf) must match both.

    Covers: T-GOV-006
    """
    base = _example(m["example"])
    name = schemas.schema_for_example(m["example"])
    assert schemas.errors(name, base) == [], "base example must be valid"
    mutated = copy.deepcopy(base)
    _apply(mutated, m["op"], m["path"], m["value"])
    errs = schemas.errors(name, mutated)
    assert errs, f"mutation '{m['description']}' was accepted"

    def flatten(errors):
        for e in errors:
            yield e
            yield from flatten(e.context or [])

    all_errors = list(flatten(errs))
    if m["error_path"] is not None:
        prefix = m["error_path"]
        matching = [e for e in all_errors if list(e.absolute_path)[: len(prefix)] == prefix]
        assert matching, f"no error at path {prefix}: {[ (list(e.absolute_path), e.validator) for e in all_errors]}"
        if m["keyword"] is not None:
            assert any(e.validator == m["keyword"] for e in matching), (
                f"expected keyword {m['keyword']} at {prefix}, got {[e.validator for e in matching]}"
            )


def test_mutation_fixture_covers_every_schema_with_constraints():
    """Covers: T-GOV-006"""
    mutated_schemas = {schemas.schema_for_example(m["example"]) for m in MUTATIONS}
    assert set(schemas.SCHEMA_NAMES) - mutated_schemas == set()


def test_floats_are_rejected_wherever_numbers_appear_in_examples():
    """Hashed records must not contain floats. Replace every integer in every
    example with a float and check the schema rejects the result.

    Covers: T-GOV-006
    """

    def integer_paths(obj, path=()):
        if isinstance(obj, bool):
            return
        if isinstance(obj, int):
            yield path
        elif isinstance(obj, dict):
            for k, v in obj.items():
                yield from integer_paths(v, (*path, k))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                yield from integer_paths(v, (*path, i))

    checked = 0
    for path in sorted(schemas.EXAMPLES_DIR.glob("*.valid.json")):
        stem = path.name[: -len(".valid.json")]
        base = json.loads(path.read_text(encoding="utf-8"))
        name = schemas.schema_for_example(stem)
        for ipath in list(integer_paths(base)):
            mutated = copy.deepcopy(base)
            _apply(mutated, "set", list(ipath), float(_get(base, ipath)) + 0.5)
            assert schemas.errors(name, mutated), f"{path.name}: float accepted at {ipath}"
            checked += 1
    assert checked >= 5


def _get(obj, path):
    for k in path:
        obj = obj[k]
    return obj
