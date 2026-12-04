"""Common pieces for extractor adapters: the adapter interface, the canonical key
vocabulary and helpers that turn raw tool output into partial assertions."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from .tools import ToolInfo
from .workers import WorkerResult

#: Canonical metadata keys: key -> value_type. Every normaliser must use only these.
VOCABULARY: dict[str, str] = {
    "capture.datetime": "local_datetime_without_offset",   # value_type may be overridden per assertion
    "capture.datetime_offset": "text",
    "capture.gps.latitude": "latitude",
    "capture.gps.longitude": "longitude",
    "capture.gps.altitude": "altitude_m",
    "capture.gps.datetime": "utc_datetime",
    "capture.gps.location_iso6709": "text",
    "capture.heading": "decimal",
    "capture.heading_reference": "text",
    "device.make": "text",
    "device.model": "text",
    "device.serial": "text",
    "lens.focal_length_mm": "decimal",
    "lens.focal_length_35mm_mm": "decimal",
    "software.name": "text",
    "software.history_action": "text",
    "document.title": "text",
    "document.author": "text",
    "document.created": "datetime_with_offset",
    "document.modified": "datetime_with_offset",
    "document.producer": "text",
    "document.creator_tool": "text",
    "document.page_count": "integer",
    "document.encrypted": "boolean",
    "media.duration_s": "duration_s",
    "media.container": "text",
    "media.video_codec": "text",
    "media.audio_codec": "text",
    "media.width_px": "integer",
    "media.height_px": "integer",
    "media.rotation_deg": "decimal",
    "media.frame_rate": "decimal",
    "media.encoded_datetime": "utc_datetime",
    "file.type": "text",
    "file.mime_type": "text",
    "provenance.c2pa.present": "boolean",
    "provenance.c2pa.validation_state": "text",
    "provenance.c2pa.claim_generator": "text",
    "provenance.c2pa.signer": "text",
    "provenance.c2pa.action": "text",
    "platform.upload_datetime": "utc_datetime",
    "platform.upload_date": "text",
    "platform.uploader": "text",
    "platform.title": "text",
    "platform.url": "text",
    "platform.item_id": "text",
    "platform.description": "text",
}

VALUE_TYPES = {"text", "integer", "decimal", "boolean", "utc_datetime", "local_datetime_without_offset",
               "datetime_with_offset", "latitude", "longitude", "altitude_m", "duration_s", "other"}
DECIMAL_TYPES = {"decimal", "latitude", "longitude", "altitude_m", "duration_s"}


@dataclass
class Partial:
    """An assertion before ids and event links are attached."""
    canonical_key: str
    value: Any
    raw_tag: str
    raw_value: str
    reliability_class: str
    value_type: str | None = None
    timezone_status: str = "not_applicable"
    flags: list[str] = field(default_factory=list)


class Adapter(Protocol):
    name: str

    def tool(self) -> ToolInfo | None: ...

    def args(self) -> list[str]: ...

    def run(self, data: bytes, original_name: str) -> WorkerResult: ...

    def normalise(self, raw: bytes) -> list[Partial]: ...


# ------------------------------------------------------------------ helpers

def loads_decimal(raw: bytes | str) -> Any:
    """Parse JSON keeping every number exact (as Decimal or int), never float."""
    return json.loads(raw, parse_float=Decimal)


def to_decimal_str(value: Any) -> str | None:
    """A JSON-safe decimal string for a number or numeric string, or None."""
    if isinstance(value, bool):
        return None
    try:
        d = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return text


def raw_text(value: Any) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)[:65536]
    return str(value)[:65536]


def parse_iso6709(text: str) -> tuple[str, str, str | None] | None:
    """Parse ISO 6709 strings such as '+51.5074-000.1278+012.5/' into decimal strings."""
    import re

    m = re.match(r"^([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?(?:CRS[^/]*)?/?$", text.strip())
    if not m:
        return None
    lat, lon, alt = m.group(1), m.group(2), m.group(3)
    lat_s, lon_s = to_decimal_str(lat), to_decimal_str(lon)
    if lat_s is None or lon_s is None or not (-90 <= Decimal(lat_s) <= 90) or not (-180 <= Decimal(lon_s) <= 180):
        return None
    return lat_s, lon_s, to_decimal_str(alt) if alt else None


def exif_datetime(text: str) -> str | None:
    """'2026:03:14 09:21:07' (EXIF/QuickTime style) -> '2026-03-14T09:21:07'; None if empty or invalid."""
    import re
    from datetime import datetime

    m = re.match(r"^(\d{4})[:-](\d{2})[:-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(\.\d+)?", text.strip())
    if not m:
        return None
    y, mo, d, h, mi, s, frac = m.groups()
    try:
        datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
    except ValueError:
        return None  # includes the all-zero placeholder '0000:00:00 00:00:00'
    frac = (frac or "").rstrip("0")
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}" + (frac if frac not in ("", ".") else "")


def offset_of(text: str) -> str | None:
    """The trailing UTC offset of a timestamp ('+08:00', 'Z' -> '+00:00'), or None."""
    import re

    t = text.strip()
    if t.endswith("Z") or t.upper().endswith(" UTC"):
        return "+00:00"
    m = re.search(r"([+-])(\d{2}):?(\d{2})$", t)
    if m and int(m.group(2)) <= 14 and int(m.group(3)) < 60:
        return f"{m.group(1)}{m.group(2)}:{m.group(3)}"
    return None


def utc_iso(text: str) -> str | None:
    """A timestamp known to be UTC -> 'YYYY-MM-DDTHH:MM:SS[.fff]Z'."""
    base = exif_datetime(text.replace(" UTC", ""))
    return f"{base}Z" if base else None


def parse_hemisphere_pairs(text: str) -> list[tuple[str, str]]:
    """Parse readable positions such as '3.1390°N 101.6869°E / 3.138992°N 101.686890°E'.

    Returns every (latitude, longitude) pair found, as signed decimal strings.
    """
    import re

    pairs = []
    for part in text.split("/"):
        m = re.match(r"^\s*(\d{1,2}(?:\.\d+)?)\s*°?\s*([NS])[\s,]+(\d{1,3}(?:\.\d+)?)\s*°?\s*([EW])\s*$", part)
        if not m:
            continue
        lat, ns, lon, ew = m.groups()
        lat_s = to_decimal_str(("-" if ns == "S" else "") + lat)
        lon_s = to_decimal_str(("-" if ew == "W" else "") + lon)
        if lat_s is None or lon_s is None or Decimal(lat) > 90 or Decimal(lon) > 180:
            continue
        pairs.append((lat_s, lon_s))
    return pairs
