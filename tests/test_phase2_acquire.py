"""Phase 2d: acquisition of web pages and platform media, against a local test server."""

from __future__ import annotations

import gzip
import http.server
import shutil
import threading
from pathlib import Path

import pytest

from geoworkosint.acquire import AcquisitionError, PlatformMetadata, capture_web, download_platform
from geoworkosint.inventory import build_inventory
from geoworkosint_verifier.verify import verify_case
from media_fixtures import FFMPEG, plain_jpeg, tagged_mp4

LOCAL_ENV = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


@pytest.fixture()
def server(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "page.html").write_bytes(b"<html><body><h1>Synthetic page</h1></body></html>")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_web_capture_records_warc_and_body(case, server, monkeypatch):
    """Covers: T-ACQ-001"""
    for k, v in LOCAL_ENV.items():
        monkeypatch.setenv(k, v)
    root, base = server
    cap = capture_web(case, base + "/page.html")
    assert cap.status == 200
    assert case.vault.read_verified(cap.body_sha256) == (root / "page.html").read_bytes()
    warc = gzip.decompress(case.vault.read_verified(cap.warc_sha256))
    assert b"WARC/1" in warc and b"Synthetic page" in warc and b"GET /page.html" in warc
    ingest = next(e for e in case.store.events() if e["type"] == "ingest")
    assert ingest["params"]["method"] == "web_capture" and ingest["params"]["source_url"] == base + "/page.html"
    assert ingest["tool"]["name"] == "warcio" and ingest["tool"]["binary_sha256"]
    inv = build_inventory(case.case_dir)
    assert inv[cap.body_sha256].parents == [cap.warc_sha256]
    assert verify_case(case.case_dir).outcome == "PASS"


def test_error_pages_are_captured_too(case, server, monkeypatch):
    """Covers: T-ACQ-001"""
    for k, v in LOCAL_ENV.items():
        monkeypatch.setenv(k, v)
    _, base = server
    cap = capture_web(case, base + "/missing.html")
    assert cap.status == 404


def test_non_http_urls_refused(case):
    """Covers: T-ACQ-001"""
    for url in ("file:///etc/passwd", "ftp://example.org/x"):
        with pytest.raises(AcquisitionError):
            capture_web(case, url)


@pytest.mark.skipif(shutil.which("yt-dlp") is None or FFMPEG is None, reason="yt-dlp or ffmpeg not installed")
def test_yt_dlp_download_records_media_tool_and_platform_metadata(case, server, tmp_path):
    """Covers: T-ACQ-001"""
    root, base = server
    tagged_mp4(root, "clip.mp4")
    result = download_platform(case, base + "/clip.mp4", "yt-dlp", env_overrides=LOCAL_ENV)
    assert len(result.media) == 1
    sha = result.media[0]
    assert case.vault.read_verified(sha) == (root / "clip.mp4").read_bytes()
    ingest = next(e for e in case.store.events() if e["type"] == "ingest")
    assert ingest["params"]["method"] == "platform_download" and ingest["tool"]["name"] == "yt-dlp"
    assert ingest["tool"]["binary_sha256"] and base + "/clip.mp4" in ingest["tool"]["args"]
    assertions = result.metadata_outcomes[0].assertions
    assert all(a["reliability_class"] == "platform_supplied" for a in assertions)
    assert "platform.item_id" in {a["canonical_key"] for a in assertions}
    assert verify_case(case.case_dir).outcome == "PASS"


@pytest.mark.skipif(shutil.which("gallery-dl") is None, reason="gallery-dl not installed")
def test_gallery_dl_download(case, server):
    """Covers: T-ACQ-001"""
    root, base = server
    plain_jpeg(root / "photo.jpg")
    result = download_platform(case, base + "/photo.jpg", "gallery-dl", env_overrides=LOCAL_ENV)
    assert len(result.media) == 1
    assert case.vault.read_verified(result.media[0]) == (root / "photo.jpg").read_bytes()
    assert verify_case(case.case_dir).outcome == "PASS"


@pytest.mark.skipif(shutil.which("yt-dlp") is None, reason="yt-dlp not installed")
def test_failed_download_is_recorded(case, server):
    """Covers: T-ACQ-001"""
    _, base = server
    with pytest.raises(AcquisitionError):
        download_platform(case, base + "/nothing-here.mp4", "yt-dlp", env_overrides=LOCAL_ENV, timeout_s=60)
    last = list(case.store.events())[-1]
    assert last["type"] == "incident" and "yt-dlp failed" in last["params"]["detail"]


def test_platform_metadata_normaliser():
    """Covers: T-ACQ-001"""
    raw = b'{"id": "abc123", "title": "Synthetic clip", "uploader": "tester", "timestamp": 1773451267, "upload_date": "20260314", "webpage_url": "https://example.org/v/abc123"}'
    parts = {p.canonical_key: p for p in PlatformMetadata("yt-dlp").normalise(raw)}
    assert parts["platform.upload_datetime"].value == "2026-03-14T01:21:07Z"
    assert parts["platform.upload_date"].value == "2026-03-14" and "date_only" in parts["platform.upload_date"].flags
    assert parts["platform.uploader"].value == "tester"
    assert all(p.reliability_class == "platform_supplied" for p in parts.values())
    g = {p.canonical_key: p for p in PlatformMetadata("gallery-dl").normalise(
        b'{"id": 7, "author": {"name": "someone"}, "date": "2026-03-14 01:21:07"}')}
    assert g["platform.uploader"].value == "someone"
    assert "platform_date_semantics_vary" in g["platform.upload_datetime"].flags
