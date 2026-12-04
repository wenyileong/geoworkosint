"""Apache Tika adapter (Apache-2.0), talking to a Tika server on this machine.

Evidence is only ever sent to a server on the loopback interface; any other
address is refused, so the adapter cannot leak material to a remote service.
Start the server with ``java -jar tika-server-standard.jar`` (default port 9998)
and set ``GWO_TIKA_URL`` if it listens elsewhere on this machine. Set
``GWO_TIKA_JAR`` to the jar's path so its hash is recorded.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..base import Partial, exif_datetime, loads_decimal, offset_of, raw_text
from ..tools import ToolInfo
from ..workers import WorkerResult

DEFAULT_URL = "http://127.0.0.1:9998"
SOFTWARE, STRUCT = "embedded_software", "container_structural"


def _is_loopback(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class TikaAdapter:
    name = "tika"

    def __init__(self, url: str | None = None, timeout_s: int = 120) -> None:
        self.url = (url or os.environ.get("GWO_TIKA_URL") or DEFAULT_URL).rstrip("/")
        if not _is_loopback(self.url):
            raise ValueError("the Tika server must run on this machine (loopback address only)")
        self.timeout_s = timeout_s

    def _opener(self) -> urllib.request.OpenerDirector:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route via a proxy

    def tool(self) -> ToolInfo | None:
        try:
            with self._opener().open(self.url + "/version", timeout=5) as resp:
                version = resp.read().decode("utf-8", "replace").strip()
        except (OSError, urllib.error.URLError):
            return None
        jar = os.environ.get("GWO_TIKA_JAR")
        digest = hashlib.sha256(Path(jar).read_bytes()).hexdigest() if jar and Path(jar).is_file() else None
        return ToolInfo("tika-server", self.url, version[:64] or "unknown", digest)

    def args(self) -> list[str]:
        return ["PUT", "/rmeta/ignore"]

    def run(self, data: bytes, original_name: str) -> WorkerResult:
        req = urllib.request.Request(self.url + "/rmeta/ignore", data=data, method="PUT",
                                     headers={"Accept": "application/json",
                                              # Without this, urllib labels the body as a web form and Tika
                                              # trusts the label, parsing nothing. Octet-stream makes Tika
                                              # detect the real type from the content.
                                              "Content-Type": "application/octet-stream"})
        start = time.monotonic()
        try:
            with self._opener().open(req, timeout=self.timeout_s) as resp:
                body = resp.read()
            return WorkerResult("ok", 0, body, b"", int((time.monotonic() - start) * 1000), "local_service+loopback_only")
        except urllib.error.HTTPError as exc:
            return WorkerResult("error", exc.code, b"", exc.read()[:100000], int((time.monotonic() - start) * 1000),
                                "local_service+loopback_only")
        except (OSError, urllib.error.URLError) as exc:
            outcome = "timeout" if "timed out" in str(exc) else "error"
            return WorkerResult(outcome, None, b"", str(exc).encode(), int((time.monotonic() - start) * 1000),
                                "local_service+loopback_only")

    def normalise(self, raw: bytes) -> list[Partial]:
        docs = loads_decimal(raw)
        if not isinstance(docs, list) or not docs or not isinstance(docs[0], dict):
            raise ValueError("unexpected Tika /rmeta response")
        meta: dict[str, Any] = docs[0]
        out: list[Partial] = []

        def first(key: str) -> str | None:
            v = meta.get(key)
            if isinstance(v, list):
                v = v[0] if v else None
            return raw_text(v) if v is not None else None

        for key, canon, cls in (("Content-Type", "file.mime_type", STRUCT), ("dc:title", "document.title", SOFTWARE),
                                ("dc:creator", "document.author", SOFTWARE), ("xmp:CreatorTool", "document.creator_tool", SOFTWARE),
                                ("pdf:producer", "document.producer", SOFTWARE)):
            v = first(key)
            if v:
                flags = ["software_tag_present"] if canon in ("document.creator_tool", "document.producer") else []
                out.append(Partial(canon, v.split(";")[0].strip() if canon == "file.mime_type" else v, key, v, cls, flags=flags))
        for key, canon in (("dcterms:created", "document.created"), ("dcterms:modified", "document.modified")):
            v = first(key)
            if v:
                local, off = exif_datetime(v), offset_of(v)
                if local and off:
                    out.append(Partial(canon, local.split(".")[0] + off, key, v, SOFTWARE,
                                       value_type="datetime_with_offset", timezone_status="offset_known"))
                elif local:
                    out.append(Partial(canon, local, key, v, SOFTWARE, value_type="local_datetime_without_offset",
                                       timezone_status="unknown", flags=["timezone_ambiguous"]))
        pages = first("xmpTPg:NPages")
        if pages and pages.isdigit():
            out.append(Partial("document.page_count", int(pages), "xmpTPg:NPages", pages, STRUCT))
        return out
