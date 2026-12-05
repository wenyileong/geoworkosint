"""Satellite positions from orbital elements (WP 7.1), from Skyfield and its SGP4 propagator (``sgp4``);
no orbital mathematics here (CONTRIBUTING, rule 3).

Frames. Satellite states are Skyfield's ITRS (Earth-fixed, rotating) positions in metres and velocities in
metres per second, so a place on the ground is at rest in the same frame; ground places are converted to
Earth-centred Earth-fixed coordinates by PROJ (EPSG:4979 to EPSG:4978). Times are UTC instants as Unix
seconds. Orbital elements are two-line element sets (TLE), validated by ``sgp4`` (including checksums).

Range rate. For a receiver on the satellite and a transmitter at rest on the ground, the rate of change of
the distance between them is the satellite's ITRS velocity projected on the line of sight (the ground
place does not move in ITRS). This is the projection of library-given vectors, checked in the tests
against Skyfield's own topocentric ``frame_latlon_and_rates``. Light travel time is neglected: for a
receiver on a low satellite it moves the line of sight by a few metres in a thousand kilometres, changing
the range rate by under 0.1 m/s.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

from .sun import _sky, _utc

C_M_S = 299_792_458.0


class OrbitError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def versions() -> dict:
    from importlib.metadata import version
    return {"skyfield": version("skyfield"), "sgp4": version("sgp4"), "propagator": "SGP4 (sgp4 package)"}


@lru_cache(maxsize=64)
def satellite(line1: str, line2: str):
    """A Skyfield ``EarthSatellite`` from a two-line element set (refused if malformed)."""
    from sgp4.api import Satrec
    from skyfield.api import EarthSatellite
    ts = _sky()[0]
    l1, l2 = str(line1).rstrip(), str(line2).rstrip()
    if len(l1) != 69 or len(l2) != 69 or not l1.startswith("1 ") or not l2.startswith("2 "):
        raise OrbitError("elements_invalid", "a two-line element set has two lines of 69 characters, starting 1 and 2")
    for line in (l1, l2):
        total = sum(int(c) if c.isdigit() else (1 if c == "-" else 0) for c in line[:68])
        if str(total % 10) != line[68]:
            raise OrbitError("elements_checksum", "a line's checksum is wrong")
    try:
        sat = Satrec.twoline2rv(l1, l2)
    except Exception:  # noqa: BLE001 - sgp4 raises plain exceptions for bad elements
        raise OrbitError("elements_invalid", "the elements could not be read") from None
    if sat.error:
        raise OrbitError("elements_invalid", f"the elements are not valid (sgp4 error {sat.error})")
    return EarthSatellite.from_satrec(sat, ts)


def epoch_unix(line1: str, line2: str) -> float:
    """The elements' epoch as Unix seconds (UTC)."""
    return float(satellite(line1, line2).epoch.utc_datetime().timestamp())


def itrs_states(sat, unix_s) -> tuple[np.ndarray, np.ndarray]:
    """ITRS positions (m) and velocities (m/s), each 3 x K, at the Unix times ``unix_s``."""
    from skyfield.framelib import itrs
    ts = _sky()[0]
    u = np.atleast_1d(np.asarray(unix_s, dtype=float))
    pos, vel = sat.at(_utc(ts, u)).frame_xyz_and_velocity(itrs)
    p, v = np.asarray(pos.m).reshape(3, -1), np.asarray(vel.m_per_s).reshape(3, -1)
    if not (np.all(np.isfinite(p)) and np.all(np.isfinite(v))):
        raise OrbitError("propagation_failed", "the propagator gave no position at some times (decayed or invalid elements)")
    return p, v


@lru_cache(maxsize=1)
def _ecef_transformer():
    from pyproj import Transformer
    return Transformer.from_crs("EPSG:4979", "EPSG:4978", always_xy=True)


def ecef(lat_deg, lon_deg, h_m=0.0) -> np.ndarray:
    """Earth-centred Earth-fixed coordinates (m) of WGS84 places, shape (..., 3)."""
    lat, lon = np.asarray(lat_deg, dtype=float), np.asarray(lon_deg, dtype=float)
    h = np.broadcast_to(np.asarray(h_m, dtype=float), lat.shape)
    x, y, z = _ecef_transformer().transform(lon, lat, h)
    return np.stack([np.asarray(x, dtype=float), np.asarray(y, dtype=float), np.asarray(z, dtype=float)], axis=-1)


def range_rate(sat_pos: np.ndarray, sat_vel: np.ndarray, ground: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Range (m) and range rate (m/s) between ground places (N x 3) and satellite states (3 x K): N x K each."""
    los = sat_pos.T[None, :, :] - ground[:, None, :]                  # N x K x 3
    rng = np.linalg.norm(los, axis=2)
    rr = np.einsum("nkc,kc->nk", los, sat_vel.T) / rng
    return rng, rr


def elevation(sat_pos: np.ndarray, lat_deg: float, lon_deg: float) -> np.ndarray:
    """Elevation (degrees) of the satellite above the ellipsoid's tangent plane at one place, per time."""
    g = ecef(lat_deg, lon_deg, 0.0)
    up = ecef(lat_deg, lon_deg, 1.0) - g                                 # the ellipsoid normal, from PROJ
    los = sat_pos.T - g
    return np.degrees(np.arcsin((los @ up) / np.linalg.norm(los, axis=1)))


def make_elements(seed: int, epoch_unix_s: float, *, altitude_km=(500.0, 900.0), inclination_deg=(45.0, 98.0),
                  mean_anomaly_offset_deg: float = 0.0, number_offset: int = 0) -> tuple[str, str]:
    """An invented satellite's two-line elements (near-circular low orbit), via ``sgp4``'s own initialiser
    and exporter. For synthetic data only."""
    from sgp4.api import WGS72, Satrec
    from sgp4.exporter import export_tle
    rng = np.random.default_rng([7007, int(seed)])
    mu, re = 398600.8, 6378.135                                          # WGS72 constants used by SGP4
    a = re + rng.uniform(*altitude_km)
    n_rad_min = np.sqrt(mu / a ** 3) * 60.0
    jd = epoch_unix_s / 86400.0 + 2440587.5
    sat = Satrec()
    argp, inc, mo, raan = (rng.uniform(0, 360), rng.uniform(*inclination_deg), rng.uniform(0, 360), rng.uniform(0, 360))
    sat.sgp4init(WGS72, "i", 90000 + (int(seed) + number_offset) % 9999, jd - 2433281.5, 0.0, 0.0, 0.0, 0.0005,
                 np.radians(argp), np.radians(inc), np.radians((mo + mean_anomaly_offset_deg) % 360), n_rad_min, np.radians(raan))
    l1, l2 = export_tle(sat)
    return l1, l2
