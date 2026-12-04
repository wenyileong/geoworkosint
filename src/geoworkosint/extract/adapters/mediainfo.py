"""MediaInfo adapter (BSD-2-Clause; run as a separate program for isolation)."""

from __future__ import annotations

from typing import Any

from ..base import Partial, exif_datetime, loads_decimal, parse_iso6709, raw_text, to_decimal_str, utc_iso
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
                extra = t.get("extra") or {}
                loc = next((v for v in (t.get("xyz"), t.get("Recorded_Location"), t.get("Location"),
                                        extra.get("location"), extra.get("xyz"),
                                        extra.get("com_apple_quicktime_location_ISO6709"))
                            if isinstance(v, str) and v.strip()), None)
                if isinstance(loc, str):
                    out.append(Partial("capture.gps.location_iso6709", loc, f"{p}.location", loc, DEVICE))
                    parsed = parse_iso6709(loc)
                    if parsed:
                        out.append(Partial("capture.gps.latitude", parsed[0], f"{p}.location", loc, DEVICE))
                        out.append(Partial("capture.gps.longitude", parsed[1], f"{p}.location", loc, DEVICE))
                        if parsed[2] is not None:
                            out.append(Partial("capture.gps.altitude", parsed[2], f"{p}.location", loc, DEVICE))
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
