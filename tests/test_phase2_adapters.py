"""Phase 2b: extractor adapters against synthetic files with known metadata."""

from __future__ import annotations

import pytest

from geoworkosint.extract.adapters.exiftool import ExifToolAdapter
from geoworkosint.extract.adapters.ffprobe import FFprobeAdapter
from geoworkosint.extract.adapters.library import C2PAAdapter, PikePdfAdapter, pdf_date
from geoworkosint.extract.adapters.mediainfo import MediaInfoAdapter
from geoworkosint.extract.runner import extract
from geoworkosint_verifier.verify import verify_case
from media_fixtures import (
    EXIFTOOL, FFPROBE, JPEG_TRUTH, MEDIAINFO, VIDEO_TRUTH, c2pa_signed_jpeg, plain_jpeg, tagged_jpeg, tagged_mp4,
    tagged_pdf,
)

needs_exiftool = pytest.mark.skipif(EXIFTOOL is None, reason="exiftool not installed")
needs_ffprobe = pytest.mark.skipif(FFPROBE is None, reason="ffprobe not installed")
needs_mediainfo = pytest.mark.skipif(MEDIAINFO is None, reason="mediainfo not installed")


def _ingest(case, path):
    return case.ingest(path)["outputs"][0]["sha256"]


def _values(assertions):
    out = {}
    for a in assertions:
        out.setdefault(a["canonical_key"], []).append(a)
    return out


# ------------------------------------------------------------------ ExifTool

@needs_exiftool
def test_exiftool_recovers_known_jpeg_metadata(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    sha = _ingest(case, tagged_jpeg(tmp_path))
    out = extract(case, sha, ExifToolAdapter())
    assert out.run["outcome"] == "ok"
    by = _values(out.assertions)
    for key, expected in JPEG_TRUTH.items():
        assert expected in [a["value"] for a in by[key]], (key, by.get(key))
    dt = next(a for a in by["capture.datetime"] if a["source"]["raw_tag"].startswith("ExifIFD"))
    assert dt["value_type"] == "datetime_with_offset" and dt["timezone_status"] == "offset_known"
    assert by["software.name"][0]["reliability_class"] == "embedded_software"
    assert "software_tag_present" in by["software.name"][0]["flags"]
    assert by["device.make"][0]["reliability_class"] == "embedded_device"
    assert out.run["tool"]["name"] == "exiftool" and out.run["tool"]["binary_sha256"]
    assert verify_case(case.case_dir).outcome == "PASS"


@needs_exiftool
def test_exiftool_ignores_working_copy_file_system_tags(case, tmp_path):
    """System:* tags describe the temporary working copy and must never become assertions.

    Covers: T-EXTRACT-005
    """
    sha = _ingest(case, tagged_jpeg(tmp_path))
    out = extract(case, sha, ExifToolAdapter())
    assert not any(a["source"]["raw_tag"].startswith("System:") for a in out.assertions)


@needs_exiftool
def test_exiftool_flags_missing_offset_and_null_island(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    path = tagged_jpeg(tmp_path, "noofs.jpg", OffsetTimeOriginal=None, GPSLatitude="0", GPSLongitude="0")
    sha = _ingest(case, path)
    by = _values(extract(case, sha, ExifToolAdapter()).assertions)
    dt = by["capture.datetime"][0]
    assert dt["value_type"] == "local_datetime_without_offset" and "timezone_ambiguous" in dt["flags"]
    assert "null_island" in by["capture.gps.latitude"][0]["flags"]


@needs_exiftool
def test_exiftool_on_file_without_metadata(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    sha = _ingest(case, plain_jpeg(tmp_path / "plain.jpg"))
    by = _values(extract(case, sha, ExifToolAdapter()).assertions)
    assert "capture.datetime" not in by and "capture.gps.latitude" not in by
    assert by["file.type"][0]["value"] == "JPEG"


@needs_exiftool
def test_exiftool_on_hostile_file(case, tmp_path):
    """Truncated or random bytes must not crash the pipeline.

    Covers: T-EXTRACT-005
    """
    import os

    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"\xff\xd8\xff\xe1" + os.urandom(2000))
    sha = _ingest(case, bad)
    out = extract(case, sha, ExifToolAdapter())
    assert out.run["outcome"] in ("ok", "error")
    assert verify_case(case.case_dir).outcome == "PASS"


# ------------------------------------------------------------ ffprobe / MediaInfo

@needs_ffprobe
def test_ffprobe_recovers_known_video_metadata(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    sha = _ingest(case, tagged_mp4(tmp_path))
    by = _values(extract(case, sha, FFprobeAdapter()).assertions)
    for key, expected in VIDEO_TRUTH.items():
        assert expected in [a["value"] for a in by[key]], (key, by.get(key))
    assert by["media.duration_s"][0]["value"].startswith("1")
    assert by["media.frame_rate"][0]["value"] == "10"
    assert "container_time" in by["media.encoded_datetime"][0]["flags"]


@needs_mediainfo
def test_mediainfo_recovers_known_video_metadata(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    sha = _ingest(case, tagged_mp4(tmp_path))
    out = extract(case, sha, MediaInfoAdapter())
    by = _values(out.assertions)
    import json

    general = json.loads(case.vault.read_verified(out.raw_sha256))["media"]["track"][0]
    print("MEDIAINFO_GENERAL", json.dumps({k: v for k, v in general.items() if "Date" not in k}, sort_keys=True))
    for key, expected in VIDEO_TRUTH.items():
        assert expected in [a["value"] for a in by.get(key, [])], (key, by.get(key), general)
    assert by["media.encoded_datetime"][0]["timezone_status"] == "utc"


# --------------------------------------------------------------------- PDF

def test_pdf_metadata_read_without_modifying_the_evidence(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    pytest.importorskip("pikepdf")
    path = tagged_pdf(tmp_path)
    original = path.read_bytes()
    sha = _ingest(case, path)
    by = _values(extract(case, sha, PikePdfAdapter()).assertions)
    assert by["document.title"][0]["value"] == "Synthetic memo"
    assert by["document.author"][0]["value"] == "Test Author"
    assert by["document.producer"][0]["value"] == "SynthPDF 1.0"
    assert by["document.created"][0]["value"] == "2026-03-14T09:21:07+08:00"
    assert by["document.modified"][0]["timezone_status"] == "unknown"
    assert by["document.page_count"][0]["value"] == 2
    assert case.vault.read_verified(sha) == original


@pytest.mark.parametrize("raw,expected", [
    ("D:20260314092107+08'00'", ("2026-03-14T09:21:07+08:00", "datetime_with_offset", "offset_known")),
    ("D:20260314092107Z", ("2026-03-14T09:21:07+00:00", "datetime_with_offset", "offset_known")),
    ("D:20260314", ("2026-03-14T00:00:00", "local_datetime_without_offset", "unknown")),
    ("D:20261340000000", None),
    ("14 March 2026", None),
])
def test_pdf_date_parsing(raw, expected):
    """Covers: T-EXTRACT-005"""
    assert pdf_date(raw) == expected


# --------------------------------------------------------------------- C2PA

def test_c2pa_manifest_read_and_validation_state_recorded(case, tmp_path):
    """Covers: T-EXTRACT-002"""
    sha = _ingest(case, c2pa_signed_jpeg(tmp_path))
    by = _values(extract(case, sha, C2PAAdapter()).assertions)
    assert by["provenance.c2pa.present"][0]["value"] is True
    assert by["provenance.c2pa.validation_state"][0]["value"] in ("Valid", "Trusted")
    assert by["provenance.c2pa.signer"][0]["value"] == "Synthetic Test Org"
    assert "c2pa.created" in [a["value"] for a in by["provenance.c2pa.action"]]
    assert by["provenance.c2pa.signer"][0]["reliability_class"] == "provenance_signed"


def test_c2pa_absent_manifest(case, tmp_path):
    """Covers: T-EXTRACT-002"""
    pytest.importorskip("c2pa")
    sha = _ingest(case, plain_jpeg(tmp_path / "plain.jpg"))
    out = extract(case, sha, C2PAAdapter())
    assert out.run["outcome"] == "ok"
    assert [(a["canonical_key"], a["value"]) for a in out.assertions] == [("provenance.c2pa.present", False)]


def test_c2pa_tampered_image_is_not_valid(case, tmp_path):
    """Changing pixels after signing must show up in the validation state.

    Covers: T-EXTRACT-002
    """
    path = c2pa_signed_jpeg(tmp_path)
    data = bytearray(path.read_bytes())
    data[-10] ^= 0xFF  # inside the image data, before the end-of-image marker
    path.write_bytes(bytes(data))
    sha = _ingest(case, path)
    out = extract(case, sha, C2PAAdapter())
    by = _values(out.assertions)
    if out.run["outcome"] == "ok" and "provenance.c2pa.validation_state" in by:
        assert by["provenance.c2pa.validation_state"][0]["value"] not in ("Valid", "Trusted")
    else:
        assert out.run["outcome"] == "error" or by["provenance.c2pa.present"][0]["value"] is False


# --------------------------------------------------------------------- Tika

def test_tika_refuses_non_local_servers():
    """Evidence must never be sent to a remote service.

    Covers: T-EXTRACT-001
    """
    from geoworkosint.extract.adapters.tika import TikaAdapter

    for url in ("http://example.org:9998", "http://10.0.0.5:9998", "https://tika.example.com"):
        with pytest.raises(ValueError):
            TikaAdapter(url)
    TikaAdapter("http://localhost:9998")
    TikaAdapter("http://[::1]:9998")


def test_tika_adapter_plumbing_with_stub_server(case, tmp_path):
    """A stand-in server checks the adapter's request and response handling.
    (The real Tika server is exercised in CI when GWO_TIKA_URL is set.)

    Covers: T-EXTRACT-005
    """
    import http.server
    import json
    import threading

    from geoworkosint.extract.adapters.tika import TikaAdapter

    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"Apache Tika 3.2.3 (stub)"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def do_PUT(self):
            received["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            received["content_type"] = self.headers.get("Content-Type")
            body = json.dumps([{"Content-Type": "application/pdf", "dc:title": "Synthetic memo",
                                "dcterms:created": "2026-03-14T01:21:07Z", "xmpTPg:NPages": "2",
                                "pdf:producer": "SynthPDF 1.0"}]).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        path = tagged_pdf(tmp_path)
        sha = _ingest(case, path)
        out = extract(case, sha, TikaAdapter(f"http://127.0.0.1:{server.server_address[1]}"))
    finally:
        server.shutdown()
    assert received["body"] == path.read_bytes()
    assert received["content_type"] == "application/octet-stream"  # never a form label Tika would trust
    by = _values(out.assertions)
    assert by["document.created"][0]["value"] == "2026-03-14T01:21:07+00:00"
    assert by["document.page_count"][0]["value"] == 2
    assert by["file.mime_type"][0]["value"] == "application/pdf"
    assert out.run["isolation"] == "local_service+loopback_only"


@pytest.mark.skipif(not __import__("os").environ.get("GWO_TIKA_URL"), reason="no local Tika server configured")
def test_tika_real_server(case, tmp_path):
    """Covers: T-EXTRACT-005"""
    from geoworkosint.extract.adapters.tika import TikaAdapter

    sha = _ingest(case, tagged_pdf(tmp_path))
    out = extract(case, sha, TikaAdapter())
    by = _values(out.assertions)
    raw = case.vault.read_verified(out.raw_sha256).decode("utf-8", "replace")
    assert out.run["outcome"] == "ok", raw[:3000]
    assert "document.title" in by, raw[:3000]
    assert by["document.title"][0]["value"] == "Synthetic memo"
    assert by["document.page_count"][0]["value"] == 2
