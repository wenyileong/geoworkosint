"""Phase 7: satellite positions from orbital elements (Skyfield and SGP4, wrapped with stated frames).

Covers: T-ORBIT-001
"""

from __future__ import annotations

import numpy as np
import pytest
from skyfield.api import wgs84

from geoworkosint.geo.orbit import (OrbitError, ecef, elevation, epoch_unix, itrs_states, make_elements, range_rate,
                                    satellite)
from geoworkosint.geo.sun import _sky, _utc

L1, L2 = make_elements(1, 1780000000.0)


def test_invented_elements_are_valid_and_reproducible():
    """Covers: T-ORBIT-001"""
    assert (L1, L2) == make_elements(1, 1780000000.0)
    assert len(L1) == len(L2) == 69 and L1.startswith("1 9") and L2.startswith("2 9")
    assert abs(epoch_unix(L1, L2) - 1780000000.0) < 1e-3
    b1, b2 = make_elements(1, 1780000000.0, mean_anomaly_offset_deg=-2.0, number_offset=1)
    assert b2[17:43] == L2[17:43] and b2[43:51] != L2[43:51]          # same plane and shape, another mean anomaly


@pytest.mark.parametrize("lat,lon", [(3.139, 101.6869), (-33.9, 18.4), (51.5, -0.1)])
def test_range_and_range_rate_match_skyfield_topocentric(lat, lon):
    """Covers: T-ORBIT-001"""
    sat = satellite(L1, L2)
    grid = np.arange(1780000000.0, 1780000000.0 + 86400, 30.0)
    p, _ = itrs_states(sat, grid)
    el = elevation(p, lat, lon)
    k = int(np.argmax(el))
    ts = grid[max(0, k - 10):k + 10]
    p, v = itrs_states(sat, ts)
    rg, rr = range_rate(p, v, ecef(np.array([lat]), np.array([lon])))
    top = wgs84.latlon(lat, lon, 0.0)
    alt, _, dist, _, _, rrate = (sat - top).at(_utc(_sky()[0], ts)).frame_latlon_and_rates(top)
    assert np.max(np.abs(rr[0] - rrate.m_per_s)) < 1e-6
    assert np.max(np.abs(rg[0] - dist.m)) < 1e-3
    # elevation above the ellipsoid's tangent plane against Skyfield's geodetic altitude
    assert np.max(np.abs(elevation(p, lat, lon) - alt.degrees)) < 1e-6


def test_ecef_from_proj():
    """Covers: T-ORBIT-001"""
    assert np.allclose(ecef(np.array([0.0]), np.array([0.0]))[0], [6378137.0, 0, 0], atol=1e-6)
    assert np.allclose(ecef(np.array([90.0]), np.array([0.0]))[0], [0, 0, 6356752.314245], atol=1e-3)


def test_bad_elements_are_refused():
    """Covers: T-ORBIT-001"""
    bad_sum = L1[:68] + str((int(L1[68]) + 1) % 10)
    for args, code in (((bad_sum, L2), "elements_checksum"), ((L1[:60], L2), "elements_invalid"), ((L2, L1), "elements_invalid")):
        with pytest.raises(OrbitError) as exc:
            satellite(*args)
        assert exc.value.code == code
