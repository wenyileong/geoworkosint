"""Canonical JSON serialisation (RFC 8785 subset without floating-point numbers).

Hashed records never contain floats, so the number-formatting part of RFC 8785
is not needed. What remains:

* object members sorted by the UTF-16 code units of their names;
* no insignificant whitespace;
* strings escaped as ECMAScript ``JSON.stringify`` does: ``\\"``, ``\\\\``,
  ``\\b \\f \\n \\r \\t``, other control characters as lower-case ``\\u00xx``,
  everything else (including non-ASCII and ``/``) written literally;
* output encoded as UTF-8.

Anything outside this subset raises :class:`CanonicalisationError` rather than
being silently converted, because a silent conversion would make two different
records hash alike or one record hash differently on two machines.
"""

from __future__ import annotations

from typing import Any

#: RFC 8785 numbers are IEEE 754 doubles; integers beyond this lose precision.
MAX_SAFE_INTEGER = 2**53 - 1


class CanonicalisationError(ValueError):
    """The value cannot be canonicalised under the project's rules."""


_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


def _string(s: str, path: str) -> str:
    out = ['"']
    for ch in s:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:
            raise CanonicalisationError(f"{path}: lone surrogate U+{code:04X} is not valid Unicode")
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif code < 0x20:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _utf16_key(name: str) -> bytes:
    return name.encode("utf-16-be")


def _encode(value: Any, path: str, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise CanonicalisationError(f"{path}: integer {value} is outside the safe range")
        out.append(str(int(value)))
    elif isinstance(value, float):
        raise CanonicalisationError(f"{path}: floating-point numbers are not allowed in hashed records; use a decimal string")
    elif isinstance(value, str):
        out.append(_string(value, path))
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            _encode(item, f"{path}[{i}]", out)
        out.append("]")
    elif isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise CanonicalisationError(f"{path}: object key {key!r} is not a string")
        out.append("{")
        for i, key in enumerate(sorted(value, key=_utf16_key)):
            if i:
                out.append(",")
            out.append(_string(key, path))
            out.append(":")
            _encode(value[key], f"{path}.{key}", out)
        out.append("}")
    else:
        raise CanonicalisationError(f"{path}: unsupported type {type(value).__name__}")


def canonicalize(value: Any) -> bytes:
    """Return the canonical UTF-8 encoding of ``value``."""
    out: list[str] = []
    _encode(value, "$", out)
    return "".join(out).encode("utf-8")
