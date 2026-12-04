"""MediaInfo adapter (BSD-2-Clause; run as a separate program for isolation)."""

from __future__ import annotations

from typing import Any

from ..base import (Partial, exif_datetime, loads_decimal, parse_hemisphere_pairs, parse_iso6709, raw_text,
                    to_decimal_str, utc_iso)
from ..tools import ToolInfo, discover
from ..workers import WorkerResult, run_isolated

ARGS = ["--Output=JSON", "--Full"]
STRUCT, DEVICE = "container_structural", "embedded_device"


def _date(value: str) -> tuple[str, str, str] | None:
    """MediaInfo dates: '2026-03-14 01:21:07 UTC' (UTC) or without zone (unknown)."""
    v = value.strip()
    if v.endswith(" UTC") or v.startswith("UTC "):
        iso = utc_iso(v.replace("UTC ", "").replace(" UTC", ""))
        return (iso, "utc_datetime", "utc") if iso else None
    local = exif_datetime(v)
    return (local, "local_datetime_without_offset", "unknown") if local else None


#: Field names MediaInfo versions have used for an ISO 6709 location, most specific first.
LOCATION_FIELDS = ("xyz", "Recorded_Location", "Location", "location", "com_apple_quicktime_location_ISO6709")


def _find_location(track: dict[str, Any]) -> tuple[str, str, tuple[str, str, str | None]] | None:
    """Locate an ISO 6709 string in a General track, whichever field this MediaInfo version uses."""
    extra = track.get("extra") if isinstance(track.get("extra"), dict) else {}
    candidates = [(f, track.get(f)) for f in LOCATION_FIELDS] + [(f"extra.{f}", extra.get(f)) for f in LOCATION_FIELDS]
    candidates += [(k, v) for k, v in track.items() if k not in LOCATION_FIELDS]
    candidates += [(f"extra.{k}", v) for k, v in extra.items() if k not in LOCATION_FIELDS]
    for field, value in candidates:
        if isinstance(value, str):
            parsed = parse_iso6709(value)
            if parsed:
                return field, value, parsed
    return None


class MediaInfoAdapter:
    name = "mediainfo"

    def tool(self) -> ToolInfo | None:
        return discover("mediainfo", "mediainfo", ("--Version",))

    def args(self) -> list[str]:
        return list(ARGS)

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        tool = self.tool()
        assert tool is not None
        return run_isolated(lambda p: [tool.path, *ARGS, p], data, original_name)

    def normalise(self, raw: bytes) -> list[Partial]:
        doc = loads_decimal(raw)
        tracks: list[dict[str, Any]] = doc.get("media", {}).get("track", []) if isinstance(doc.get("media"), dict) else []
        out: list[Partial] = []
        for idx, t in enumerate(tracks):
            kind = t.get("@type")
            p = f"track[{idx}:{kind}]"
            if kind == "General":
                if "Duration" in t and to_decimal_str(t["Duration"]) is not None:
                    out.append(Partial("media.duration_s", t["Duration"], f"{p}.Duration", raw_text(t["Duration"]), STRUCT))
                if "Format" in t:
                    out.append(Partial("media.container", t["Format"], f"{p}.Format", raw_text(t["Format"]), STRUCT))
                if "Encoded_Date" in t:
                    d = _date(raw_text(t["Encoded_Date"]))
                    if d:
                        out.append(Partial("media.encoded_datetime", d[0], f"{p}.Encoded_Date", raw_text(t["Encoded_Date"]),
                                           DEVICE, value_type=d[1], timezone_status=d[2], flags=["container_time"]))
                if "Recorded_Date" in t:
                    d = _date(raw_text(t["Recorded_Date"]))
                    if d:
                        flags = [] if d[2] == "utc" else ["timezone_ambiguous"]
                        out.append(Partial("capture.datetime", d[0], f"{p}.Recorded_Date", raw_text(t["Recorded_Date"]),
                                           DEVICE, value_type=d[1], timezone_status=d[2], flags=flags))
                readable = t.get("Recorded_Location")
                pairs = parse_hemisphere_pairs(readable) if isinstance(readable, str) else []
                if pairs:  # MediaInfo 26 writes readable positions, possibly one per location atom
                    tag = f"{p}.Recorded_Location"
                    for i, (lat, lon) in enumerate(pairs):
                        flags = [] if i == 0 else ["secondary_location_record"]
                        out.append(Partial("capture.gps.latitude", lat, tag, readable, DEVICE, flags=flags))
                        out.append(Partial("capture.gps.longitude", lon, tag, readable, DEVICE, flags=flags))
                found = None if pairs else _find_location(t)
                if found:
                    field, loc, parsed = found
                    tag = f"{p}.{field}"
                    out.append(Partial("capture.gps.location_iso6709", loc, tag, loc, DEVICE))
                    out.append(Partial("capture.gps.latitude", parsed[0], tag, loc, DEVICE))
                    out.append(Partial("capture.gps.longitude", parsed[1], tag, loc, DEVICE))
                    if parsed[2] is not None:
                        out.append(Partial("capture.gps.altitude", parsed[2], tag, loc, DEVICE))
            elif kind == "Video":
                if "Format" in t:
                    out.append(Partial("media.video_codec", t["Format"], f"{p}.Format", raw_text(t["Format"]), STRUCT))
                for k, key in (("Width", "media.width_px"), ("Height", "media.height_px")):
                    v = to_decimal_str(t.get(k)) if k in t else None
                    if v is not None and v.isdigit():
                        out.append(Partial(key, int(v), f"{p}.{k}", raw_text(t[k]), STRUCT))
                for k, key in (("FrameRate", "media.frame_rate"), ("Rotation", "media.rotation_deg")):
                    if k in t and to_decimal_str(t[k]) is not None:
                        out.append(Partial(key, t[k], f"{p}.{k}", raw_text(t[k]), STRUCT))
            elif kind == "Audio" and "Format" in t:
                out.append(Partial("media.audio_codec", t["Format"], f"{p}.Format", raw_text(t["Format"]), STRUCT))
            elif kind == "Image":
                for k, key in (("Width", "media.width_px"), ("Height", "media.height_px")):
                    v = to_decimal_str(t.get(k)) if k in t else None
                    if v is not None and v.isdigit():
                        out.append(Partial(key, int(v), f"{p}.{k}", raw_text(t[k]), STRUCT))
        return out
