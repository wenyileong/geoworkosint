"""Phase 2c: cross-extractor consistency checks."""

from __future__ import annotations

import itertools
from datetime import datetime, timezone

import pytest

from geoworkosint.extract.adapters.exiftool import ExifToolAdapter
from geoworkosint.extract.adapters.ffprobe import FFprobeAdapter
from geoworkosint.extract.adapters.mediainfo import MediaInfoAdapter
from geoworkosint.extract.checks import consistency_report, cross_check
from geoworkosint.extract.runner import extract
from geoworkosint_verifier.events import strict_loads
from geoworkosint_verifier.verify import verify_case
from media_fixtures import EXIFTOOL, FFPROBE, MEDIAINFO, tagged_jpeg, tagged_mp4

_ids = itertools.count()
NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


def A(key, value, *flags, vt=None):
    return {"id": f"ma_{next(_ids):032x}", "canonical_key": key, "value": value, "flags": list(flags),
            "value_type": vt or "text"}


def codes(flags):
    return sorted(f["code"] for f in flags)


def test_rounding_is_minor_but_real_differences_conflict():
    """Covers: T-EXTRACT-004"""
    assert codes(cross_check([A("capture.gps.latitude", "3.139"), A("capture.gps.latitude", "3.13899")], NOW)) == ["minor_disagreement"]
    assert codes(cross_check([A("capture.gps.latitude", "3.139"), A("capture.gps.latitude", "3.239")], NOW)) == ["conflict"]
    assert cross_check([A("capture.gps.latitude", "3.139"), A("capture.gps.latitude", "3.1390")], NOW) == []


def test_utc_versus_local_time_is_reported_as_a_zone_difference():
    """Covers: T-EXTRACT-004"""
    flags = cross_check([A("capture.datetime", "2026-03-14T09:21:07"),
                         A("capture.datetime", "2026-03-14T09:21:07+08:00")], NOW)
    assert flags == []  # same wall clock
    flags = cross_check([A("capture.datetime", "2026-03-14T01:21:07"),
                         A("capture.datetime", "2026-03-14T09:21:07+08:00")], NOW)
    assert flags == []  # naive value equals the same instant in UTC (QuickTime convention)
    flags = cross_check([A("capture.datetime", "2026-03-14T04:21:07"),
                         A("capture.datetime", "2026-03-14T09:21:07+08:00")], NOW)
    assert codes(flags) == ["timezone_offset_mismatch"]
    flags = cross_check([A("capture.datetime", "2026-03-14T04:22:07"),
                         A("capture.datetime", "2026-03-14T09:21:07+08:00")], NOW)
    assert codes(flags) == ["conflict"]


def test_absolute_times_disagreeing_conflict():
    """Covers: T-EXTRACT-004"""
    flags = cross_check([A("document.created", "2026-03-14T09:21:07+08:00"),
                         A("document.created", "2026-03-14T01:21:07+00:00")], NOW)
    assert flags == []  # the same instant written in two zones
    flags = cross_check([A("document.created", "2026-03-14T09:21:07+08:00"),
                         A("document.created", "2026-03-14T02:21:07+00:00")], NOW)
    assert codes(flags) == ["conflict"]


def test_gps_clock_mismatch_and_implausible_dates():
    """Covers: T-EXTRACT-004"""
    flags = cross_check([A("capture.gps.datetime", "2026-03-14T01:21:07Z"),
                         A("capture.datetime", "2026-03-14T09:31:07+08:00")], NOW)
    assert "gps_time_mismatch" in codes(flags)
    assert "implausible_date" in codes(cross_check([A("capture.datetime", "2031-01-01T00:00:00+00:00")], NOW))
    assert "implausible_date" in codes(cross_check([A("capture.datetime", "1970-01-01T00:00:00+00:00")], NOW))


def test_capture_after_upload_and_processing_flags():
    """Covers: T-EXTRACT-004"""
    flags = cross_check([A("platform.upload_datetime", "2026-03-14T00:00:00Z"),
                         A("capture.datetime", "2026-03-14T09:21:07+08:00"),
                         A("software.name", "EditorPro", "software_tag_present")], NOW)
    assert "captured_after_upload" in codes(flags) and "processed_by_software" in codes(flags)


def test_iso6709_strings_compared_by_position():
    """Covers: T-EXTRACT-004"""
    assert codes(cross_check([A("capture.gps.location_iso6709", "+03.1390+101.6869/"),
                              A("capture.gps.location_iso6709", "+3.139+101.6869/")], NOW)) == []
    assert codes(cross_check([A("capture.gps.location_iso6709", "+03.1390+101.6869/"),
                              A("capture.gps.location_iso6709", "+03.13899+101.68689/")], NOW)) == ["minor_disagreement"]
    assert codes(cross_check([A("capture.gps.location_iso6709", "+03.1390+101.6869/"),
                              A("capture.gps.location_iso6709", "+04.1390+101.6869/")], NOW)) == ["conflict"]


def test_text_values_compared_case_insensitively():
    """Covers: T-EXTRACT-004"""
    assert cross_check([A("device.make", "SynthCam"), A("device.make", "SYNTHCAM ")], NOW) == []
    assert codes(cross_check([A("device.make", "SynthCam"), A("device.make", "OtherCam")], NOW)) == ["conflict"]


def test_flags_name_the_assertions_they_concern():
    """Covers: T-EXTRACT-004"""
    a, b = A("capture.gps.longitude", "101.6869"), A("capture.gps.longitude", "101.9")
    flag = cross_check([a, b], NOW)[0]
    assert flag["assertion_ids"] == sorted([a["id"], b["id"]])


@pytest.mark.skipif(None in (FFPROBE, MEDIAINFO, EXIFTOOL), reason="needs exiftool, ffprobe and mediainfo")
def test_end_to_end_three_extractors_on_one_video(case, tmp_path):
    """Covers: T-EXTRACT-004"""
    sha = case.ingest(tagged_mp4(tmp_path))["outputs"][0]["sha256"]
    for adapter in (ExifToolAdapter(), FFprobeAdapter(), MediaInfoAdapter()):
        extract(case, sha, adapter)
    report = consistency_report(case, sha)
    assert len(report["assertion_sets"]) == 3
    lat = [f for f in report["flags"] if f["canonical_key"] == "capture.gps.latitude"]
    assert lat and all(f["code"] == "minor_disagreement" for f in lat)  # ExifTool rounds the ISO 6709 value
    assert not [f for f in report["flags"] if f["code"] == "conflict" and f["canonical_key"].startswith("capture.gps")]
    stored = strict_loads(case.vault.read_verified(report["sha256"]).decode("utf-8"))
    assert stored["flags"] == report["flags"]
    assert verify_case(case.case_dir).outcome == "PASS"


@pytest.mark.skipif(EXIFTOOL is None, reason="exiftool not installed")
def test_report_requires_prior_extraction(case, tmp_path):
    """Covers: T-EXTRACT-004"""
    sha = case.ingest(tagged_jpeg(tmp_path))["outputs"][0]["sha256"]
    with pytest.raises(ValueError):
        consistency_report(case, sha)
