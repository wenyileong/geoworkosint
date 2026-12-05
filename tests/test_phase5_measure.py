"""Phase 5: lens model and measurements that become observations with uncertainty.

Covers: T-MEDIA-002, T-MEDIA-003
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from geoworkosint.media.measure import (Lens, MeasureError, column_bearing, length_ratio, record_measurements,
                                        segment_azimuth, skyline_point)
from geoworkosint.schemas import errors


def _full(draft, n=0):
    return {"id": f"obs_{n:032x}", "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
            **draft, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}


LENS = Lens(4000, 3000, 3000.0, 15.0)


# --------------------------------------------------------------------------- T-MEDIA-003: lens model
def test_lens_from_physical_and_fov_agree():
    """Covers: T-MEDIA-003"""
    a = Lens.from_physical(4000, 3000, "24", "36")           # 24 mm on a 36 mm wide sensor
    b = Lens.from_horizontal_fov(4000, 3000, str(2 * math.degrees(math.atan(18 / 24))))
    assert a.focal_px == pytest.approx(4000 * 24 / 36) and b.focal_px == pytest.approx(a.focal_px)
    assert a.source == "metadata" and b.source == "estimated"
    rec = a.record()
    assert rec["cx"] == "2000" and all(isinstance(v, str) for k, v in rec.items() if k not in ("width", "height", "distortion"))


def test_lens_refuses_bad_values_and_uncorrected_distortion():
    """Covers: T-MEDIA-003"""
    for kw in ({"focal_px": 0}, {"width": 0}, {"source": "guess"}, {"focal_sigma_px": -1}):
        with pytest.raises(MeasureError):
            Lens(**{"width": 100, "height": 100, "focal_px": 80.0, **kw})
    with pytest.raises(MeasureError) as exc:
        Lens(100, 100, 80.0, distortion={"k1": "-0.1"})
    assert exc.value.code == "distortion_unsupported"
    assert Lens(100, 100, 80.0, distortion={"k1": "0"}).record()["distortion"] == {"k1": "0"}


# --------------------------------------------------------------------------- T-MEDIA-002: measurements
@pytest.mark.parametrize("angle", [-30.0, -5.0, 0.0, 12.0, 33.0])
def test_column_bearing_inverts_the_projection(angle):
    """Covers: T-MEDIA-002"""
    x = 2000 + 3000 * math.tan(math.radians(angle))
    ob = column_bearing(LENS, x, 1500, "1", "P1")
    got = float(ob["value"]["azimuth_deg"])
    assert ((got - angle + 180) % 360) - 180 == pytest.approx(0, abs=1e-6)
    assert ob["reference_frame"]["angle"] == "image_axes" and errors("observation", _full(ob)) == []


def test_propagated_uncertainty_matches_monte_carlo():
    """Covers: T-MEDIA-002"""
    rng = np.random.default_rng(1)
    x, s = 3200.0, 2.0
    ob = column_bearing(LENS, x, 1500, s, "P")
    xs = x + rng.normal(0, s, 20000)
    fs = 3000.0 + rng.normal(0, 15.0, 20000)
    mc = np.degrees(np.arctan2(xs - 2000, fs)).std()
    assert float(ob["uncertainty"]["sigma"]) == pytest.approx(mc, rel=0.05)


def test_skyline_point_for_a_level_and_a_pitched_camera():
    """Covers: T-MEDIA-002"""
    # a point 10 degrees right and 2 degrees up of a level camera
    az, el = math.radians(10), math.radians(2)
    r, u, f = math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)
    x, y = 2000 + 3000 * r / f, 1500 - 3000 * u / f
    ob = skyline_point(LENS, x, y, "1", profile_id="ridge")
    assert float(ob["value"]["azimuth_deg"]) == pytest.approx(10, abs=1e-6)
    assert float(ob["value"]["elevation_deg"]) == pytest.approx(2, abs=1e-6)
    # the same pixel seen by a camera pitched 3 degrees up is 3 degrees higher (at the image centre exactly)
    centre = skyline_point(LENS, 2000, 1500, "1", pitch_deg="3", pitch_sigma_deg="0.5")
    assert float(centre["value"]["elevation_deg"]) == pytest.approx(3, abs=1e-9)
    assert float(centre["value"]["pitch_sigma_deg"]) == 0.5 and float(centre["uncertainty"]["sigma"]) < 0.05
    assert errors("observation", _full(ob)) == []


def test_segment_azimuth_in_an_overhead_image():
    """Covers: T-MEDIA-002"""
    # image top points at 30 degrees; a segment pointing straight right in the image points at 120 degrees
    ob = segment_azimuth((100, 100), (300, 100), "1", image_up_azimuth_deg="30", image_up_sigma_deg="2", object_id="pole")
    assert float(ob["value"]["azimuth_deg"]) == pytest.approx(120)
    assert float(ob["uncertainty"]["sigma"]) == pytest.approx(math.hypot(2, math.degrees(math.sqrt(2) / 200)), rel=0.02)
    down = segment_azimuth((100, 100), (100, 400), "1", image_up_azimuth_deg="0", image_up_sigma_deg="0")
    assert float(down["value"]["azimuth_deg"]) == pytest.approx(180)
    with pytest.raises(MeasureError):
        segment_azimuth((100, 100), (101, 100), "1", image_up_azimuth_deg="0", image_up_sigma_deg="1")


def test_length_ratio_with_reference_uncertainty():
    """Covers: T-MEDIA-002"""
    ob = length_ratio((0, 0, 300, 400), (0, 0, 0, 250), "0.5", denominator_sigma_rel="0.05", object_id="pole")
    assert float(ob["value"]["ratio"]) == pytest.approx(2.0)
    assert 0.1 < float(ob["uncertainty"]["sigma"]) < 0.11       # dominated by the 5 per cent on the height
    assert ob["units"] == "ratio" and errors("observation", _full(ob)) == []
    with pytest.raises(MeasureError):
        length_ratio((0, 0, 10, 0), (0, 0, 1, 0), "1")


def test_pixels_outside_the_image_and_bad_numbers_are_refused():
    """Covers: T-MEDIA-002"""
    for args in ((5000, 10, "1"), (10, -1, "1"), ("x", 10, "1"), (10, 10, "0")):
        with pytest.raises(MeasureError):
            column_bearing(LENS, *args, "P")


def test_measurement_sets_are_recorded_against_their_frame(case, tmp_path):
    """Covers: T-MEDIA-002"""
    img = tmp_path / "frame.png"
    from PIL import Image
    Image.new("RGB", (40, 30)).save(img)
    sha = case.ingest(img)["outputs"][0]["sha256"]
    items = [{"tool": "column_bearing", "x": "3200", "y": "1500", "sigma_px": "1", "point_id": "P1"}]
    obs = [column_bearing(LENS, 3200, 1500, "1", "P1")]
    out = record_measurements(case, sha, LENS, items, obs)
    stored = json.loads(case.vault.read_verified(out["measurement_set_sha256"]))
    assert stored["frame_sha256"] == sha and stored["observations"] == obs and stored["lens"]["focal_px"] == "3000"
    with pytest.raises(MeasureError):
        record_measurements(case, "0" * 64, LENS, items, obs)
    with pytest.raises(MeasureError):
        record_measurements(case, sha, LENS, items, obs + obs)
