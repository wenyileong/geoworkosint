"""Interface languages, in the same form as the International Tax Network Lab.

Strings live in ``web/locales/<tag>.json`` (BCP 47 tags such as ``en-GB``). Each file has a ``_meta``
block (``name``, ``native_name``, ``dir``, ``fallback``, ``complete``) and a flat ``strings`` map. A key may
have ``.plain`` and ``.tech`` variants for the two reading modes. Missing keys fall back along the
``fallback`` chain, ending at ``en-GB``. To add a language, copy ``en-GB.json``, translate the values
and set ``_meta``; the tests check that every key and placeholder is present.
"""

from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import Path
from typing import Any

DEFAULT_LOCALE = "en-GB"
_TAG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def web_dir() -> Path:
    return Path(str(resources.files("geoworkosint.ui").joinpath("web")))


def locales_dir() -> Path:
    return web_dir() / "locales"


def available_locales() -> list[dict[str, Any]]:
    out = []
    for path in sorted(locales_dir().glob("*.json")):
        meta = json.loads(path.read_text(encoding="utf-8")).get("_meta", {})
        out.append({"tag": path.stem, "name": meta.get("name", path.stem),
                    "native_name": meta.get("native_name", meta.get("name", path.stem)),
                    "dir": meta.get("dir", "ltr"), "complete": bool(meta.get("complete", False))})
    return out


def load_locale(tag: str) -> dict[str, Any]:
    if not _TAG_RE.match(tag or ""):
        raise KeyError(f"invalid locale tag {tag!r}")
    path = locales_dir() / f"{tag}.json"
    if not path.is_file():
        raise KeyError(f"unknown locale {tag!r}")
    return json.loads(path.read_text(encoding="utf-8"))


def resolved(tag: str) -> dict[str, Any]:
    """Strings for ``tag`` with the fallback chain applied (cycle-safe), and its metadata."""
    load_locale(tag)  # refuses an invalid or unknown tag before the chain is followed
    chain, seen, meta = [], set(), None
    current: str | None = tag
    while current and current not in seen:
        seen.add(current)
        data = load_locale(current)
        meta = meta or data.get("_meta", {})
        chain.append(data.get("strings", {}))
        current = data.get("_meta", {}).get("fallback") or (DEFAULT_LOCALE if current != DEFAULT_LOCALE else None)
    merged: dict[str, str] = {}
    for strings in reversed(chain):
        merged.update(strings)
    return {"tag": tag, "meta": meta or {}, "strings": merged}
