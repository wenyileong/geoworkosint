"""ExifTool adapter (Tier B: run only as a separate program, never imported or bundled)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ..base import Partial, exif_datetime, loads_decimal, offset_of, raw_text, to_decimal_str, utc_iso
from ..tools import ToolInfo, discover
from ..workers import WorkerResult, run_isolated

ARGS = ["-j", "-G1", "-a", "-u", "-n", "-ee", "-api", "LargeFileSupport=1"]

DEVICE, SOFTWARE, STRUCT = "embedded_device", "embedded_software", "container_structural"

SIMPLE = {
    # raw tag -> (canonical key, reliability class)
    "IFD0:Make": ("device.make", DEVICE),
    "IFD0:Model": ("device.model", DEVICE),
    "ExifIFD:SerialNumber": ("device.serial", DEVICE),
    "ExifIFD:BodySerialNumber": ("device.serial", DEVICE),
    "ExifIFD:FocalLength": ("lens.focal_length_mm", DEVICE),
    "ExifIFD:FocalLengthIn35mmFormat": ("lens.focal_length_35mm_mm", DEVICE),
    "IFD0:Software": ("software.name", SOFTWARE),
    "XMP-xmp:CreatorTool": ("software.name", SOFTWARE),
    "File:FileType": ("file.type", STRUCT),
    "File:MIMEType": ("file.mime_type", STRUCT),
    "File:ImageWidth": ("media.width_px", STRUCT),
    "File:ImageHeight": ("media.height_px", STRUCT),
    "QuickTime:Duration": ("media.duration_s", STRUCT),
    "Composite:Rotation": ("media.rotation_deg", STRUCT),
}


class ExifToolAdapter:
    name = "exiftool"

    def tool(self) -> ToolInfo | None:
        return discover("exiftool", "exiftool", ("-ver",))

    def args(self) -> list[str]:
        return list(ARGS)

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        tool = self.tool()
        assert tool is not None
        return run_isolated(lambda p: [tool.path, *ARGS, p], data, original_name)

    def normalise(self, raw: bytes) -> list[Partial]:
        docs = loads_decimal(raw)
        if not isinstance(docs, list) or len(docs) != 1 or not isinstance(docs[0], dict):
            raise ValueError("unexpected ExifTool JSON shape")
        return normalise_tags(docs[0])


def _num(value: Any) -> str | None:
    return to_decimal_str(value)


def normalise_tags(tags: dict[str, Any]) -> list[Partial]:
    out: list[Partial] = []
    # System:* describes the temporary working copy, not the evidence; it is deliberately ignored.
    for tag, (key, cls) in SIMPLE.items():
        if tag in tags:
            value = tags[tag]
            flags = ["software_tag_present"] if key == "software.name" else []
            if key in ("media.width_px", "media.height_px"):
                if not isinstance(value, int):
                    continue
            out.append(Partial(key, value, tag, raw_text(value), cls, flags=flags))

    # Capture date-time: EXIF original, with its offset when recorded.
    if "ExifIFD:DateTimeOriginal" in tags:
        raw = raw_text(tags["ExifIFD:DateTimeOriginal"])
        local = exif_datetime(raw)
        off = tags.get("ExifIFD:OffsetTimeOriginal")
        off_s = offset_of(raw_text(off)) if off is not None else None
        if local and off_s:
            out.append(Partial("capture.datetime", local + off_s, "ExifIFD:DateTimeOriginal+OffsetTimeOriginal",
                               f"{raw} {raw_text(off)}", DEVICE, value_type="datetime_with_offset",
                               timezone_status="offset_known"))
        elif local:
            out.append(Partial("capture.datetime", local, "ExifIFD:DateTimeOriginal", raw, DEVICE,
                               value_type="local_datetime_without_offset", timezone_status="unknown",
                               flags=["timezone_ambiguous"]))
        else:
            out.append(Partial("capture.datetime", None, "ExifIFD:DateTimeOriginal", raw, DEVICE,
                               value_type="other", flags=["invalid_or_placeholder_value"]))
    if "ExifIFD:OffsetTimeOriginal" in tags:
        out.append(Partial("capture.datetime_offset", raw_text(tags["ExifIFD:OffsetTimeOriginal"]),
                           "ExifIFD:OffsetTimeOriginal", raw_text(tags["ExifIFD:OffsetTimeOriginal"]), DEVICE))
    for tag in ("XMP-exif:DateTimeOriginal", "XMP-photoshop:DateCreated"):
        if tag in tags:
            raw = raw_text(tags[tag])
            local, off = exif_datetime(raw), offset_of(raw)
            if local:
                out.append(Partial("capture.datetime", local + (off or ""), tag, raw, SOFTWARE,
                                   value_type="datetime_with_offset" if off else "local_datetime_without_offset",
                                   timezone_status="offset_known" if off else "unknown",
                                   flags=[] if off else ["timezone_ambiguous"]))
    if "QuickTime:CreateDate" in tags:
        raw = raw_text(tags["QuickTime:CreateDate"])
        local = exif_datetime(raw)
        if local:
            # The QuickTime specification says UTC, but many devices write local time.
            out.append(Partial("capture.datetime", local, "QuickTime:CreateDate", raw, DEVICE,
                               value_type="local_datetime_without_offset", timezone_status="unknown",
                               flags=["quicktime_utc_by_specification", "timezone_ambiguous"]))
    if "Keys:CreationDate" in tags:
        raw = raw_text(tags["Keys:CreationDate"])
        local, off = exif_datetime(raw), offset_of(raw)
        if local and off:
            out.append(Partial("capture.datetime", local + off, "Keys:CreationDate", raw, DEVICE,
                               value_type="datetime_with_offset", timezone_status="offset_known"))

    # Position: Composite tags carry the sign from the reference tags.
    lat, lon = tags.get("Composite:GPSLatitude"), tags.get("Composite:GPSLongitude")
    if lat is not None and lon is not None and _num(lat) and _num(lon):
        flags = []
        if Decimal(_num(lat)) == 0 and Decimal(_num(lon)) == 0:
            flags.append("null_island")
        if not (-90 <= Decimal(_num(lat)) <= 90 and -180 <= Decimal(_num(lon)) <= 180):
            flags.append("out_of_range")
        source = "Composite:GPSLatitude"
        out.append(Partial("capture.gps.latitude", lat, source, raw_text(lat), DEVICE, flags=flags))
        out.append(Partial("capture.gps.longitude", lon, "Composite:GPSLongitude", raw_text(lon), DEVICE, flags=flags))
        alt = tags.get("Composite:GPSAltitude")
        if alt is not None and _num(alt) is not None:
            out.append(Partial("capture.gps.altitude", alt, "Composite:GPSAltitude", raw_text(alt), DEVICE))
    if "Composite:GPSDateTime" in tags:
        raw = raw_text(tags["Composite:GPSDateTime"])
        iso = utc_iso(raw.rstrip("Z")) if raw.endswith("Z") else None
        if iso:
            out.append(Partial("capture.gps.datetime", iso, "Composite:GPSDateTime", raw, DEVICE,
                               timezone_status="utc"))
    if "Keys:Location" in tags or "Keys:GPSCoordinates" in tags:
        tag = "Keys:Location" if "Keys:Location" in tags else "Keys:GPSCoordinates"
        out.append(Partial("capture.gps.location_iso6709", raw_text(tags[tag]), tag, raw_text(tags[tag]), DEVICE))
    if "GPS:GPSImgDirection" in tags and _num(tags["GPS:GPSImgDirection"]) is not None:
        ref = raw_text(tags.get("GPS:GPSImgDirectionRef", ""))
        out.append(Partial("capture.heading", tags["GPS:GPSImgDirection"], "GPS:GPSImgDirection",
                           raw_text(tags["GPS:GPSImgDirection"]), DEVICE))
        out.append(Partial("capture.heading_reference",
                           {"T": "true_north", "M": "magnetic_north"}.get(ref, "unknown"),
                           "GPS:GPSImgDirectionRef", ref, DEVICE))

    history = tags.get("XMP-xmpMM:HistoryAction")
    if history is not None:
        for action in history if isinstance(history, list) else [history]:
            out.append(Partial("software.history_action", raw_text(action), "XMP-xmpMM:HistoryAction",
                               raw_text(action), SOFTWARE, flags=["edit_history_present"]))
    return out
