"""Geodesics on the WGS84 ellipsoid.

Frames: input positions are WGS84 geodetic degrees (heights ignored); azimuths are degrees clockwise from
true north, returned in [0, 360); distances are metres along the ellipsoid. ``inverse`` and ``direct`` use
GeographicLib; ``inverse_many`` uses PROJ (through ``pyproj.Geod``) on arrays.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from geographiclib.geodesic import Geodesic
from pyproj import Geod

from .angles import normalise_azimuth
from .frames import WGS84_2D, GeoPoint

_GL = Geodesic.WGS84
_PROJ = Geod(ellps="WGS84")


@dataclass(frozen=True)
class GeodesicLine:
    """The geodesic from point 1 to point 2."""

    distance_m: float
    azimuth1_deg: float   # direction of travel at point 1, from true north at point 1
    azimuth2_deg: float   # direction of travel at point 2 (continuing past it), from true north at point 2


def inverse(p1: GeoPoint, p2: GeoPoint) -> GeodesicLine:
    """Distance and azimuths between two points (GeographicLib)."""
    g = _GL.Inverse(p1.lat_deg, p1.lon_deg, p2.lat_deg, p2.lon_deg)
    return GeodesicLine(g["s12"], normalise_azimuth(g["azi1"]), normalise_azimuth(g["azi2"]))


def direct(p1: GeoPoint, azimuth_deg: float, distance_m: float) -> tuple[GeoPoint, float]:
    """The point reached from ``p1`` along ``azimuth_deg`` (true north) after ``distance_m`` metres,
    and the azimuth of travel there (GeographicLib). The point returned is two-dimensional."""
    g = _GL.Direct(p1.lat_deg, p1.lon_deg, azimuth_deg, distance_m)
    lon = ((g["lon2"] + 180.0) % 360.0) - 180.0
    return GeoPoint(g["lat2"], lon, crs=WGS84_2D), normalise_azimuth(g["azi2"])


def inverse_many(lat1, lon1, lat2, lon2) -> tuple[np.ndarray, np.ndarray]:
    """Azimuth from each point 1 towards each point 2 (degrees from true north at point 1, [0, 360))
    and the distance in metres, for arrays that broadcast together (PROJ)."""
    lat1, lon1, lat2, lon2 = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (lat1, lon1, lat2, lon2)))
    az12, _az21, dist = _PROJ.inv(lon1.ravel(), lat1.ravel(), lon2.ravel(), lat2.ravel())
    shape = lat1.shape
    return normalise_azimuth(np.asarray(az12).reshape(shape)), np.asarray(dist).reshape(shape)
