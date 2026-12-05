"""The Sun's apparent position, from Skyfield (no solar mathematics here: CONTRIBUTING, rule 3).

Frames: positions are WGS84 degrees; times are UTC instants given as Unix seconds (decimal strings in
records); azimuth is degrees clockwise from true north, elevation degrees above the horizon.

The ephemeris is JPL DE421 (valid 1900 to 2050) as shipped by the ``skyfield-data`` package, and the time
scale uses Skyfield's built-in tables, so nothing is downloaded. For many locations at once, Skyfield's
geocentric apparent position of the Sun is rotated into each location's horizon frame with Skyfield's own
``rotation_at``; this leaves out topocentric parallax (at most 8.8 arcseconds). Standard atmospheric
refraction (Skyfield's ``refraction``, 10 degrees Celsius, 1010 mbar) is added above -1 degree elevation.
"""

from __future__ import annotations

import os
import warnings
from functools import lru_cache

import numpy as np

TEMPERATURE_C = 10.0
PRESSURE_MBAR = 1010.0
VALID_FROM, VALID_TO = -2208988800, 2524608000      # 1900-01-01 and 2050-01-01 (DE421 coverage, with margin)


@lru_cache(maxsize=1)
def _sky():
    import skyfield_data
    from skyfield.api import load
    from skyfield.jpllib import SpiceKernel
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        eph = SpiceKernel(os.path.join(skyfield_data.get_skyfield_data_path(), "de421.bsp"))
        ts = load.timescale(builtin=True)
    return ts, eph["earth"], eph["sun"]


def versions() -> dict:
    from importlib.metadata import version
    return {"skyfield": version("skyfield"), "skyfield-data": version("skyfield-data"), "ephemeris": "de421"}


def sun_directions(unix_s) -> tuple[object, np.ndarray]:
    """Skyfield times and the Sun's geocentric apparent direction (unit vectors, 3 x K)."""
    ts, earth, sun = _sky()
    u = np.atleast_1d(np.asarray(unix_s, dtype=float))
    if np.any(u < VALID_FROM) or np.any(u > VALID_TO):
        raise ValueError("time outside the ephemeris range (1900 to 2050)")
    t = _utc(ts, u)
    v = earth.at(t).observe(sun).apparent().position.au
    v = np.asarray(v).reshape(3, -1)
    return t, v / np.linalg.norm(v, axis=0)


def _utc(ts, u: np.ndarray):
    # Unix seconds are UTC seconds without leap seconds; Skyfield's utc() handles the leap-second table.
    days, secs = np.divmod(u, 86400.0)
    return ts.utc(1970, 1, 1 + days, 0, 0, secs)


def sun_altaz(lat_deg, lon_deg, unix_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Apparent elevation (with refraction) and azimuth of the Sun at many places at one instant."""
    from skyfield.api import wgs84
    from skyfield.earthlib import refraction
    t, v = sun_directions([unix_s])
    lat = np.atleast_1d(np.asarray(lat_deg, dtype=float))
    lon = np.atleast_1d(np.asarray(lon_deg, dtype=float))
    R = np.asarray(wgs84.latlon(lat, lon).rotation_at(t[0]))
    if R.ndim == 2:
        R = R[:, :, None]
    h = np.einsum("ij...,j->i...", R, v[:, 0])
    alt = np.degrees(np.arctan2(h[2], np.hypot(h[0], h[1])))
    az = np.degrees(np.arctan2(h[1], h[0])) % 360.0
    above = alt > -1.0
    corr = np.zeros_like(alt)
    if np.any(above):
        corr[above] = refraction(alt[above], TEMPERATURE_C, PRESSURE_MBAR)
    return (alt + corr).reshape(np.shape(lat_deg) or (1,)), az.reshape(np.shape(lat_deg) or (1,))
