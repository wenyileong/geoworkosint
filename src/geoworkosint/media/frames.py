"""Frame navigation and frame extraction (MEDIA-01), and blurred previews (MEDIA-06, SAFE-01).

All decoding is done by ffprobe and ffmpeg as separate programs on a working copy (``extract.workers``),
never in this process. Stills are one-frame media.

* ``frame_index`` lists every video frame with its presentation time (decimal seconds) and whether it is
  a key frame, from ffprobe.
* ``extract_frame`` returns one frame as PNG, chosen by frame number (frame-accurate: ffmpeg decodes up
  to it rather than seeking).
* ``preview`` returns a scaled PNG, blurred unless ``reveal`` is set. Previews are for display only and are
  never stored as evidence.
* ``record_frame`` stores a frame as a derivative of the media in a case; ``reveal`` logs a ``view`` with
  the purpose "reveal", so seeing unblurred material is on the record.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from ..extract.tools import ToolInfo, discover
from ..extract.workers import run_isolated

MAX_PREVIEW_WIDTH = 1600
BLUR = "boxblur=luma_radius=min(h\\,w)/25:luma_power=2"


class MediaError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def ffprobe() -> ToolInfo:
    tool = discover("ffprobe", "ffprobe", ("-version",))
    if tool is None:
        raise MediaError("tool_missing", "ffprobe is not installed")
    return tool


def ffmpeg() -> ToolInfo:
    tool = discover("ffmpeg", "ffmpeg", ("-version",))
    if tool is None:
        raise MediaError("tool_missing", "ffmpeg is not installed")
    return tool


def _dec(text) -> str | None:
    try:
        d = Decimal(str(text))
        if not d.is_finite():
            return None
        t = format(d.normalize(), "f")
        return "0" if t in ("-0", "") else t
    except (InvalidOperation, ValueError):
        return None


INDEX_ARGS = ["-v", "error", "-select_streams", "v:0", "-show_entries",
              "frame=key_frame,pts_time,best_effort_timestamp_time,width,height:stream=width,height,r_frame_rate,nb_frames",
              "-of", "json"]


def frame_index(data: bytes, name: str) -> dict:
    """Every frame of the first video stream: ``{"frames": [{"n", "time_s", "key"}], "width", "height"}``."""
    tool = ffprobe()
    res = run_isolated(lambda p: [tool.path, *INDEX_ARGS, "-show_frames", p], data, name)
    if res.outcome != "ok":
        raise MediaError("media_unreadable", f"ffprobe could not read the file ({res.outcome})")
    try:
        doc = json.loads(res.stdout)
    except json.JSONDecodeError:
        raise MediaError("media_unreadable", "ffprobe output was not JSON") from None
    frames = []
    for n, f in enumerate(doc.get("frames") or []):
        t = f.get("pts_time", f.get("best_effort_timestamp_time"))
        frames.append({"n": n, "time_s": _dec(t) if t is not None else None, "key": bool(f.get("key_frame"))})
    streams = doc.get("streams") or [{}]
    if not frames:
        raise MediaError("no_video", "the file has no video frames")
    return {"frames": frames, "width": streams[0].get("width"), "height": streams[0].get("height"),
            "frame_rate": streams[0].get("r_frame_rate"), "tool": tool.record(INDEX_ARGS + ["-show_frames"])}


def _ffmpeg_png(data: bytes, name: str, filters: str) -> tuple[bytes, list[str], ToolInfo]:
    tool = ffmpeg()
    args = ["-v", "error", "-nostdin", "-i", "{input}", "-vf", filters, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"]
    res = run_isolated(lambda p: [tool.path, *[p if a == "{input}" else a for a in args]], data, name)
    if res.outcome != "ok" or not res.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise MediaError("frame_unavailable", f"ffmpeg could not produce the frame ({res.outcome})")
    return res.stdout, args, tool


def _check_frame(n) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < 10_000_000:
        raise MediaError("frame_invalid", "frame must be a whole number from 0")
    return n


def extract_frame(data: bytes, name: str, frame: int = 0) -> tuple[bytes, dict]:
    """Frame number ``frame`` (from 0) as PNG at full resolution, and the tool record."""
    n = _check_frame(frame)
    png, args, tool = _ffmpeg_png(data, name, f"select=eq(n\\,{n})")
    return png, tool.record(args)


def preview(data: bytes, name: str, frame: int = 0, *, reveal: bool = False, width: int = 960) -> bytes:
    """A display copy of a frame: scaled to ``width`` pixels and blurred unless ``reveal``."""
    n = _check_frame(frame)
    width = max(64, min(int(width), MAX_PREVIEW_WIDTH))
    chain = f"select=eq(n\\,{n}),scale='min({width}\\,iw)':-2"
    if not reveal:
        chain += "," + BLUR
    return _ffmpeg_png(data, name, chain)[0]


def record_frame(case, media_sha256: str, frame: int = 0, *, justification: str = "") -> dict:
    """Store frame ``frame`` of a media object as a derivative (role ``frame``) with its time."""
    data = case.read_for_analysis(media_sha256, f"frame extraction (frame {frame})")
    index = frame_index(data, "media.bin")
    if frame >= len(index["frames"]):
        raise MediaError("frame_invalid", f"the media has {len(index['frames'])} frames")
    png, tool = extract_frame(data, "media.bin", frame)
    info = index["frames"][frame]
    params = {"frame": frame, "time_s": info["time_s"], "key_frame": info["key"], "frames_total": len(index["frames"]),
              "width": index["width"], "height": index["height"]}
    ev = case.derive_many([media_sha256], [(png, "frame")], tool, params=params,
                          justification=justification or "frame extracted for measurement")
    return {"frame_sha256": ev["outputs"][0]["sha256"], "params": params, "event": ev}


def reveal(case, sha256: str, reason: str) -> bytes:
    """Unblurred bytes of an object, after logging the reveal as a view with its reason."""
    if not isinstance(reason, str) or not reason.strip():
        raise MediaError("reason_missing", "a reason is required to reveal material")
    return case.read_for_analysis(sha256, f"reveal: {reason.strip()[:300]}")
