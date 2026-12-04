"""Phase 3: geodesy wrappers (GeographicLib and pyproj) with explicit frames.

Covers: T-GEO-001, T-GEO-002, T-GEO-003
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from geoworkosint.geo import (WGS84_2D, FrameError, GeoPoint, LocalFrame, LocalGrid, angle_difference, decimal_str,
                              direct, inverse, inverse_many, normalise_azimuth)

lat = st.floats(min_value=-89.0, max_value=89.0, allow_nan=False)
lon = st.floats(min_value=-179.999, max_value=179.999, allow_nan=False)
azi = st.floats(min_value=0.0, max_value=359.999, allow_nan=False)
dist = st.floats(min_value=1.0, max_value=200_000.0, allow_nan=False)


# --------------------------------------------------------------------------- T-GEO-001: frames and boundaries
def test_points_refuse_other_frames_and_invalid_values():
    """Covers: T-GEO-001"""
    with pytest.raises(FrameError):
        GeoPoint(1, 2, crs="EPSG:3857")
    for bad in (float("nan"), float("inf"), True, "3"):
        with pytest.raises(FrameError):
            GeoPoint(bad, 0)
    with pytest.raises(FrameError):
        GeoPoint(91, 0)
    with pytest.raises(FrameError):
        GeoPoint(0, 181)
    with pytest.raises(FrameError):
        GeoPoint(0, 0, 5.0, WGS84_2D)


def test_records_hold_decimal_strings_never_floats():
    """Covers: T-GEO-001"""
    p = GeoPoint(3.1390000001, -101.25, 12.3456)
    rec = p.to_record()
    assert rec == {"lat_deg": "3.139", "lon_deg": "-101.25", "h_m": "12.346"}
    assert all(isinstance(v, str) for v in rec.values())
    back = GeoPoint.from_record(rec)
    assert abs(back.lat_deg - p.lat_deg) < 1e-9 and back.crs == p.crs
    assert GeoPoint.from_record({"lat_deg": "1", "lon_deg": "2"}).crs == WGS84_2D
    with pytest.raises(FrameError):
        GeoPoint.from_record({"lat_deg": "x", "lon_deg": "2"})


@given(st.floats(allow_nan=False, allow_infinity=False, min_value=-1e9, max_value=1e9), st.integers(0, 12))
def test_decimal_str_is_canonical(value, places):
    """Covers: T-GEO-001"""
    s = decimal_str(value, places)
    assert "e" not in s.lower() and s != "-0"
    assert not ("." in s and s.endswith("0"))
    assert abs(float(s) - value) <= 0.5 * 10 ** -places + 1e-9 * max(1.0, abs(value))
    assert decimal_str(float(s), places) == s


def test_decimal_str_refuses_non_finite():
    """Covers: T-GEO-001"""
    for bad in (float("nan"), float("inf"), True):
        with pytest.raises(FrameError):
            decimal_str(bad, 3)


@given(st.floats(allow_nan=False, allow_infinity=False, min_value=-1e6, max_value=1e6))
def test_azimuth_wrapping(a):
    """Covers: T-GEO-001"""
    n = normalise_azimuth(a)
    assert 0.0 <= n < 360.0
    d = angle_difference(a, 0.0)
    assert -180.0 < d <= 180.0
    assert abs(angle_difference(n, a)) < 1e-6
    assert angle_difference(10.0, 350.0) == pytest.approx(20.0)
    assert angle_difference(350.0, 10.0) == pytest.approx(-20.0)


# --------------------------------------------------------------------------- T-GEO-002: geodesics
@settings(max_examples=200)
@given(lat, lon, azi, dist)
def test_direct_then_inverse_round_trip(la, lo, az, s):
    """Covers: T-GEO-002"""
    p = GeoPoint(la, lo)
    q, _ = direct(p, az, s)
    line = inverse(p, q)
    assert line.distance_m == pytest.approx(s, rel=1e-9, abs=1e-6)
    assert abs(angle_difference(line.azimuth1_deg, az)) < 1e-6


@settings(max_examples=200)
@given(lat, lon, lat, lon)
def test_geographiclib_and_proj_agree(la1, lo1, la2, lo2):
    """Two implementations of Karney's algorithms (GeographicLib in Python, PROJ in C) must agree."""
    p, q = GeoPoint(la1, lo1), GeoPoint(la2, lo2)
    line = inverse(p, q)
    az, d = inverse_many(la1, lo1, la2, lo2)
    assert float(d) == pytest.approx(line.distance_m, rel=1e-9, abs=1e-5)
    if line.distance_m > 1.0:
        assert abs(angle_difference(float(az), line.azimuth1_deg)) < 1e-6


def test_known_geodesic_values():
    """Reference values from GeographicLib's documented example (JFK to LHR)."""
    jfk, lhr = GeoPoint(40.6, -73.8), GeoPoint(51.6, -0.5)
    line = inverse(jfk, lhr)
    assert line.distance_m == pytest.approx(5_551_759.400, abs=0.001)
    assert line.azimuth1_deg == pytest.approx(51.198882, abs=1e-6)
    # One degree of latitude along a meridian at the equator is about 110.574 km on WGS84.
    assert inverse(GeoPoint(0, 0), GeoPoint(1, 0)).distance_m == pytest.approx(110_574.4, abs=0.5)
    # Azimuths are from true north and run clockwise.
    assert inverse(GeoPoint(0, 0), GeoPoint(0, 1)).azimuth1_deg == pytest.approx(90.0)
    assert inverse(GeoPoint(0, 0), GeoPoint(-1, 0)).azimuth1_deg == pytest.approx(180.0)


def test_inverse_many_broadcasts():
    """Covers: T-GEO-002"""
    az, d = inverse_many(np.zeros((2, 3)), np.zeros((2, 3)), 1.0, np.array([0.0, 1.0, -1.0]))
    assert az.shape == d.shape == (2, 3)
    assert az[0, 0] == pytest.approx(0.0) and az[0, 2] > 180


# --------------------------------------------------------------------------- T-GEO-003: local frame and grid
@settings(max_examples=100)
@given(lat, lon, st.floats(-20_000, 20_000), st.floats(-20_000, 20_000), st.floats(-500, 3000))
def test_local_frame_round_trip(la, lo, e, n, u):
    """Covers: T-GEO-003"""
    frame = LocalFrame(GeoPoint(la, lo))
    lat2, lon2, h2 = frame.to_geodetic(e, n, u)
    e2, n2, u2 = frame.to_enu(lat2, lon2, h2)
    assert float(e2) == pytest.approx(e, abs=1e-6) and float(n2) == pytest.approx(n, abs=1e-6)
    assert float(u2) == pytest.approx(u, abs=1e-6)


def test_local_frame_axes_point_east_and_true_north():
    """Covers: T-GEO-003"""
    o = GeoPoint(3.139, 101.6869)
    frame = LocalFrame(o)
    north, _ = direct(o, 0.0, 1000.0)
    east, _ = direct(o, 90.0, 1000.0)
    e, n, _ = frame.to_enu(north.lat_deg, north.lon_deg)
    assert float(n) == pytest.approx(1000.0, abs=0.01) and abs(float(e)) < 0.01
    e, n, _ = frame.to_enu(east.lat_deg, east.lon_deg)
    assert float(e) == pytest.approx(1000.0, abs=0.1) and abs(float(n)) < 0.1


def test_grid_layout_and_cell_lookup():
    """Covers: T-GEO-003"""
    c = GeoPoint(51.5, -0.12)
    g = LocalGrid(c, 1000.0, 100.0)
    assert g.shape == (21, 21) and g.cell_area_m2 == 10_000.0
    lat, lon = g.latlon()
    assert lat.shape == g.shape and lat[10, 10] == pytest.approx(c.lat_deg) and lat[20, 10] > lat[0, 10]
    assert lon[10, 20] > lon[10, 0]
    assert g.nearest_cell(c) == (10, 10)
    p, _ = direct(c, 90.0, 520.0)
    assert g.nearest_cell(p) == (10, 15)
    far, _ = direct(c, 0.0, 5000.0)
    assert g.nearest_cell(far) is None
    assert g.digest() == LocalGrid(c, 1000.0, 100.0).digest() != LocalGrid(c, 1000.0, 50.0).digest()
    with pytest.raises(ValueError):
        LocalGrid(c, 10.0, 100.0)
    with pytest.raises(ValueError):
        LocalGrid(c, 1e6, 1.0)
    assert all(isinstance(v, (str, int, dict)) for v in g.describe().values())
    assert not np.isnan(lat).any()
