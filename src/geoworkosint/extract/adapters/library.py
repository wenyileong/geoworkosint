"""Adapters for Python libraries (pikepdf, c2pa-python), run in a separate process."""

from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path
from typing import Any

from ..base import Partial, exif_datetime, loads_decimal, raw_text
from ..tools import ToolInfo
from ..workers import WorkerResult, run_isolated

WORKER = Path(__file__).resolve().parents[1] / "pyworker.py"
SOFTWARE, SIGNED, STRUCT = "embedded_software", "provenance_signed", "container_structural"


def _library_tool(module: str, core: str | None) -> ToolInfo | None:
    try:
        mod = importlib.import_module(module)
        target = importlib.import_module(core) if core else mod
    except ImportError:
        return None
    path = getattr(target, "__file__", None)
    if not path:
        return None
    h = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    version = str(getattr(mod, "__version__", None) or _dist_version(module))
    return ToolInfo(module, path, version, h)


def _dist_version(module: str) -> str:
    from importlib.metadata import PackageNotFoundError, version

    for dist in (module, module.replace("_", "-"), "c2pa-python"):
        try:
            return version(dist)
        except PackageNotFoundError:
            continue
    return "unknown"


def pdf_date(value: str) -> tuple[str, str, str] | None:
    """PDF date 'D:20260314092107+08'00'' -> (value, value_type, timezone_status)."""
    import re

    m = re.match(r"^D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(Z|[+-]\d{2}'?\d{2}'?)?", value.strip())
    if not m:
        return None
    y, mo, d, h, mi, s, tz = m.groups()
    base = exif_datetime(f"{y}:{mo or '01'}:{d or '01'} {h or '00'}:{mi or '00'}:{s or '00'}")
    if base is None:
        return None
    if tz is None:
        return base, "local_datetime_without_offset", "unknown"
    if tz == "Z":
        return base + "+00:00", "datetime_with_offset", "offset_known"
    digits = tz.replace("'", "")
    return f"{base}{digits[:3]}:{digits[3:5]}", "datetime_with_offset", "offset_known"


class PikePdfAdapter:
    name = "pikepdf"

    def tool(self) -> ToolInfo | None:
        return _library_tool("pikepdf", "pikepdf._core")

    def args(self) -> list[str]:
        return ["-I", "pyworker.py", "pdf"]

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        return run_isolated(lambda p: [sys.executable, "-I", str(WORKER), "pdf", p], data, original_name)

    def normalise(self, raw: bytes) -> list[Partial]:
        doc = loads_decimal(raw)
        info: dict[str, Any] = doc.get("docinfo", {})
        out: list[Partial] = []
        for tag, key in (("/Title", "document.title"), ("/Author", "document.author"),
                         ("/Producer", "document.producer"), ("/Creator", "document.creator_tool")):
            if tag in info and info[tag]:
                flags = ["software_tag_present"] if key in ("document.producer", "document.creator_tool") else []
                out.append(Partial(key, info[tag], f"DocInfo{tag}", raw_text(info[tag]), SOFTWARE, flags=flags))
        for tag, key in (("/CreationDate", "document.created"), ("/ModDate", "document.modified")):
            if tag in info:
                parsed = pdf_date(info[tag])
                if parsed:
                    flags = [] if parsed[2] == "offset_known" else ["timezone_ambiguous"]
                    out.append(Partial(key, parsed[0], f"DocInfo{tag}", info[tag], SOFTWARE,
                                       value_type=parsed[1], timezone_status=parsed[2], flags=flags))
                else:
                    out.append(Partial(key, None, f"DocInfo{tag}", info[tag], SOFTWARE, value_type="other",
                                       flags=["invalid_or_placeholder_value"]))
        if isinstance(doc.get("pages"), int):
            out.append(Partial("document.page_count", doc["pages"], "pages", str(doc["pages"]), STRUCT))
        if isinstance(doc.get("encrypted"), bool):
            out.append(Partial("document.encrypted", doc["encrypted"], "is_encrypted", str(doc["encrypted"]), STRUCT))
        return out


class C2PAAdapter:
    name = "c2pa"

    def tool(self) -> ToolInfo | None:
        return _library_tool("c2pa", None)

    def args(self) -> list[str]:
        return ["-I", "pyworker.py", "c2pa"]

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        return run_isolated(lambda p: [sys.executable, "-I", str(WORKER), "c2pa", p], data, original_name)

    def normalise(self, raw: bytes) -> list[Partial]:
        doc = loads_decimal(raw)
        present = bool(doc.get("present"))
        out = [Partial("provenance.c2pa.present", present, "c2pa.present", str(present).lower(), STRUCT)]
        if not present:
            return out
        state = doc.get("validation_state") or "unknown"
        out.append(Partial("provenance.c2pa.validation_state", state, "c2pa.validation_state", raw_text(state), SIGNED))
        store = doc.get("store", {})
        active = store.get("manifests", {}).get(store.get("active_manifest", ""), {})
        flags = [] if str(state).lower().startswith("valid") or str(state).lower() == "trusted" else ["c2pa_not_valid"]
        gen = active.get("claim_generator") or (active.get("claim_generator_info") or [{}])[0].get("name")
        if gen:
            out.append(Partial("provenance.c2pa.claim_generator", gen, "active_manifest.claim_generator", raw_text(gen), SIGNED, flags=flags))
        issuer = (active.get("signature_info") or {}).get("issuer")
        if issuer:
            out.append(Partial("provenance.c2pa.signer", issuer, "active_manifest.signature_info.issuer", raw_text(issuer), SIGNED, flags=flags))
        for a in active.get("assertions", []):
            if str(a.get("label", "")).startswith("c2pa.actions"):
                for act in (a.get("data") or {}).get("actions", []):
                    if act.get("action"):
                        out.append(Partial("provenance.c2pa.action", act["action"], f"{a['label']}.action",
                                           raw_text(act["action"]), SIGNED, flags=flags))
        return out
