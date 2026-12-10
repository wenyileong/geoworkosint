"""Acquisition of online material: web pages (WARC) and platform media.

Unlike extraction, acquisition needs the network, so these tools are not run
in the isolated worker. What is recorded instead is exactly how the material
was obtained: the tool, its version and program hash, the command line, the
URL and the time, all inside the ingest event.

* :func:`capture_web` records the HTTP exchange in a WARC file (warcio, Apache-2.0)
  and stores the response body as a derivative.
* :func:`download_platform` runs yt-dlp (Unlicense) or gallery-dl (GPL-2.0, run
  only as a separate program) and stores the media, the platform's own metadata
  file, and normalised ``platform_supplied`` assertions.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .case import Case, CaseError
from .extract.base import Partial, exif_datetime, loads_decimal, raw_text
from .extract.runner import ExtractionOutcome, record_result
from .extract.tools import ToolInfo, discover
from .extract.workers import WorkerResult
from .proc import NO_WINDOW

ACQUISITION_ISOLATION = "network_acquisition+separate_process"


class AcquisitionError(CaseError):
    pass


# ------------------------------------------------------------------ web pages

def _warcio_tool() -> ToolInfo:
    import warcio

    path = warcio.__file__
    version = getattr(warcio, "__version__", None)
    if not version:
        from importlib.metadata import version as v

        version = v("warcio")
    return ToolInfo("warcio", path, version, hashlib.sha256(Path(path).read_bytes()).hexdigest())


@dataclass
class WebCapture:
    warc_sha256: str
    body_sha256: str | None
    status: int | None


def capture_web(case: Case, url: str, justification: str = "", timeout_s: int = 60) -> WebCapture:
    """Fetch a URL, record the full HTTP exchange as WARC, and store the body."""
    if not url.startswith(("http://", "https://")):
        raise AcquisitionError("only http(s) URLs can be captured")
    from warcio.archiveiterator import ArchiveIterator
    from warcio.capture_http import capture_http

    tool = _warcio_tool()
    with tempfile.TemporaryDirectory(prefix="gwo-warc-") as tmp:
        warc_path = Path(tmp) / "capture.warc.gz"
        status = None
        with capture_http(str(warc_path)):
            try:
                # The URL was checked to be http or https above, so this cannot open file: or other schemes (bandit B310).
                with urllib.request.urlopen(url, timeout=timeout_s) as resp:  # nosec B310
                    resp.read()
                    status = resp.status
            except urllib.error.HTTPError as exc:  # the error page is evidence too
                exc.read()
                status = exc.code
            except OSError as exc:
                raise AcquisitionError(f"could not fetch {url}: {exc}") from exc
        ingest = case.ingest(warc_path, method="web_capture", source_url=url,
                             original_name=_warc_name(url), justification=justification or f"Web capture of {url}",
                             tool=tool.record(["capture_http", url]))
        warc_sha = ingest["outputs"][0]["sha256"]
        body = None
        with warc_path.open("rb") as fh:
            for record in ArchiveIterator(fh):
                if record.rec_type == "response":
                    body = record.content_stream().read()
                    break
    body_sha = None
    if body is not None:
        ev = case.derive([warc_sha], body, tool.record(["ArchiveIterator", "response.content_stream"]),
                         "http_response_body", justification="Response body extracted from the WARC record")
        body_sha = ev["outputs"][0]["sha256"]
    return WebCapture(warc_sha, body_sha, status)


def _warc_name(url: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-._" else "_" for c in url.split("://", 1)[-1])[:150]
    return f"{safe}.warc.gz"


# -------------------------------------------------------------- platform media

class PlatformMetadata:
    """Normaliser for a platform's own metadata file (claims by the platform)."""

    def __init__(self, name: str, args: list[str] | None = None) -> None:
        self.name = name
        self._args = list(args or [])

    def args(self) -> list[str]:
        return list(self._args)

    def normalise(self, raw: bytes) -> list[Partial]:
        doc = loads_decimal(raw)
        if not isinstance(doc, dict):
            raise ValueError("platform metadata is not a JSON object")
        out: list[Partial] = []
        cls = "platform_supplied"

        def text(field: str, key: str) -> None:
            v = doc.get(field)
            if isinstance(v, (str, int)) and str(v).strip():
                out.append(Partial(key, str(v), field, raw_text(v), cls))

        if self.name == "yt-dlp":
            text("id", "platform.item_id")
            text("title", "platform.title")
            text("uploader", "platform.uploader")
            text("webpage_url", "platform.url")
            text("description", "platform.description")
            ts = doc.get("timestamp")
            if isinstance(ts, int):
                iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
                out.append(Partial("platform.upload_datetime", iso, "timestamp", str(ts), cls, timezone_status="utc"))
            ud = doc.get("upload_date")
            if isinstance(ud, str) and len(ud) == 8 and ud.isdigit():
                out.append(Partial("platform.upload_date", f"{ud[:4]}-{ud[4:6]}-{ud[6:]}", "upload_date", ud, cls,
                                   flags=["date_only"]))
        else:  # gallery-dl: fields vary by site
            text("id", "platform.item_id")
            for field in ("title", "content", "description"):
                text(field, "platform.title" if field == "title" else "platform.description")
            for field in ("author", "uploader", "user", "username"):
                v = doc.get(field)
                if isinstance(v, dict):
                    v = v.get("name") or v.get("username")
                if isinstance(v, str) and v:
                    out.append(Partial("platform.uploader", v, field, raw_text(v), cls))
                    break
            d = doc.get("date")
            if isinstance(d, str) and exif_datetime(d):
                out.append(Partial("platform.upload_datetime", exif_datetime(d) + "Z", "date", d, cls,
                                   timezone_status="utc", flags=["platform_date_semantics_vary"]))
        return out


@dataclass
class PlatformDownload:
    media: list[str]
    metadata_outcomes: list[ExtractionOutcome]
    returncode: int


def _platform_tool(name: str) -> ToolInfo | None:
    return discover(name, name, ("--version",))


def download_platform(case: Case, url: str, tool_name: str = "yt-dlp", extra_args: list[str] | None = None,
                      env_overrides: dict[str, str] | None = None, justification: str = "",
                      timeout_s: int = 1800) -> PlatformDownload:
    """Download media with yt-dlp or gallery-dl and record media plus platform metadata."""
    if tool_name not in ("yt-dlp", "gallery-dl"):
        raise ValueError("tool_name must be 'yt-dlp' or 'gallery-dl'")
    tool = _platform_tool(tool_name)
    if tool is None:
        raise AcquisitionError(f"{tool_name} is not installed")
    with tempfile.TemporaryDirectory(prefix="gwo-dl-") as tmp:
        out_dir = Path(tmp)
        if tool_name == "yt-dlp":
            args = ["--no-playlist", "--write-info-json", "--no-progress", "--no-part", "--no-mtime",
                    "-o", "%(id)s.%(ext)s", *(extra_args or []), url]
        else:
            args = ["--write-metadata", "-D", str(out_dir), *(extra_args or []), url]
        env = dict(os.environ)
        env.update(env_overrides or {})
        start = time.monotonic()
        proc = subprocess.run([tool.path, *args], cwd=out_dir, env=env, capture_output=True, **NO_WINDOW,
                              stdin=subprocess.DEVNULL, timeout=timeout_s)
        duration = int((time.monotonic() - start) * 1000)
        if proc.returncode != 0:
            case.record_incident("other", f"{tool_name} failed for {url}: {proc.stderr.decode('utf-8', 'replace')[-1500:]}")
            raise AcquisitionError(f"{tool_name} exited with status {proc.returncode}")
        files = sorted(p for p in out_dir.rglob("*") if p.is_file())
        meta_files = {p for p in files if p.name.endswith(".info.json") or p.suffix == ".json"}
        media_files = [p for p in files if p not in meta_files]
        if not media_files:
            raise AcquisitionError(f"{tool_name} produced no media file")
        tool_record = tool.record(args)
        media_shas, outcomes = [], []
        for media in media_files:
            ev = case.ingest(media, method="platform_download", source_url=url, tool=tool_record,
                             justification=justification or f"Downloaded with {tool_name}")
            sha = ev["outputs"][0]["sha256"]
            media_shas.append(sha)
            meta = _matching_metadata(media, meta_files)
            if meta is not None:
                raw = meta.read_bytes()
                result = WorkerResult("ok", proc.returncode, raw, b"", duration, ACQUISITION_ISOLATION)
                outcomes.append(record_result(case, sha, PlatformMetadata(tool_name, args), tool, result,
                                              justification=f"Platform metadata written by {tool_name}"))
        return PlatformDownload(media_shas, outcomes, proc.returncode)


def _matching_metadata(media: Path, meta_files: set[Path]) -> Path | None:
    candidates = [media.with_suffix(".info.json"), media.with_name(media.name + ".json"),
                  media.with_name(media.stem + ".info.json")]
    for c in candidates:
        if c in meta_files:
            return c
    return next(iter(sorted(meta_files)), None) if len(meta_files) == 1 else None
