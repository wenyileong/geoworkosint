"""ffprobe adapter (FFmpeg; Tier B: run only as a separate program)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from ..base import Partial, loads_decimal, parse_iso6709, raw_text, to_decimal_str, utc_iso
from ..tools import ToolInfo, discover
from ..workers import WorkerResult, run_isolated

ARGS = ["-v", "error", "-print_format", "json", "-show_format", "-show_streams", "-show_chapters"]
STRUCT, DEVICE = "container_structural", "embedded_device"


def _ratio(text: str) -> str | None:
    try:
        num, den = (Decimal(x) for x in text.split("/"))
        if den == 0 or num == 0:
            return None
        with localcontext() as ctx:
            ctx.prec = 12
            return to_decimal_str(num / den)
    except (InvalidOperation, ValueError):
        return None


class FFprobeAdapter:
    name = "ffprobe"

    def tool(self) -> ToolInfo | None:
        return discover("ffprobe", "ffprobe", ("-version",))

    def args(self) -> list[str]:
        return list(ARGS)

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        tool = self.tool()
        assert tool is not None
        return run_isolated(lambda p: [tool.path, *ARGS, p], data, original_name)

    def normalise(self, raw: bytes) -> list[Partial]:
        doc = loads_decimal(raw)
        out: list[Partial] = []
        fmt: dict[str, Any] = doc.get("format", {})
        if "duration" in fmt and to_decimal_str(fmt["duration"]) is not None:
            out.append(Partial("media.duration_s", fmt["duration"], "format.duration", raw_text(fmt["duration"]), STRUCT))
        if "format_name" in fmt:
            out.append(Partial("media.container", fmt["format_name"], "format.format_name", raw_text(fmt["format_name"]), STRUCT))
        tags = fmt.get("tags", {})
        ct = tags.get("creation_time")
        if isinstance(ct, str) and ct.endswith("Z") and utc_iso(ct[:-1]):
            out.append(Partial("media.encoded_datetime", utc_iso(ct[:-1]), "format.tags.creation_time", ct, DEVICE,
                               timezone_status="utc", flags=["container_time"]))
        loc = tags.get("location") or tags.get("com.apple.quicktime.location.ISO6709")
        if isinstance(loc, str):
            out.append(Partial("capture.gps.location_iso6709", loc, "format.tags.location", loc, DEVICE))
            parsed = parse_iso6709(loc)
            if parsed:
                lat, lon, alt = parsed
                out.append(Partial("capture.gps.latitude", lat, "format.tags.location", loc, DEVICE))
                out.append(Partial("capture.gps.longitude", lon, "format.tags.location", loc, DEVICE))
                if alt is not None:
                    out.append(Partial("capture.gps.altitude", alt, "format.tags.location", loc, DEVICE))
        for i, stream in enumerate(doc.get("streams", [])):
            kind = stream.get("codec_type")
            prefix = f"streams[{i}]"
            if kind == "video":
                if "codec_name" in stream:
                    out.append(Partial("media.video_codec", stream["codec_name"], f"{prefix}.codec_name", raw_text(stream["codec_name"]), STRUCT))
                for k, key in (("width", "media.width_px"), ("height", "media.height_px")):
                    if isinstance(stream.get(k), int):
                        out.append(Partial(key, stream[k], f"{prefix}.{k}", raw_text(stream[k]), STRUCT))
                fr = _ratio(str(stream.get("r_frame_rate", "")))
                if fr:
                    out.append(Partial("media.frame_rate", fr, f"{prefix}.r_frame_rate", raw_text(stream["r_frame_rate"]), STRUCT))
                rotation = None
                for sd in stream.get("side_data_list", []) or []:
                    if "rotation" in sd:
                        rotation = (sd["rotation"], f"{prefix}.side_data_list.rotation")
                if rotation is None and "rotate" in stream.get("tags", {}):
                    rotation = (stream["tags"]["rotate"], f"{prefix}.tags.rotate")
                if rotation and to_decimal_str(rotation[0]) is not None:
                    out.append(Partial("media.rotation_deg", rotation[0], rotation[1], raw_text(rotation[0]), STRUCT))
            elif kind == "audio" and "codec_name" in stream:
                out.append(Partial("media.audio_codec", stream["codec_name"], f"{prefix}.codec_name", raw_text(stream["codec_name"]), STRUCT))
        return out
