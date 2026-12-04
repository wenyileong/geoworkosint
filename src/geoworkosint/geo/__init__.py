"""Thin wrappers over GeographicLib and pyproj with explicit reference frames.

No geodesy is implemented here (CONTRIBUTING, rule 3). Every function states its frames:

* positions are geodetic latitude and longitude on the WGS84 ellipsoid (EPSG:4326 for two dimensions,
  EPSG:4979 with ellipsoidal height in metres);
* azimuths are degrees clockwise from **true north** at the point named, in [0, 360);
* distances are metres along the geodesic on the WGS84 ellipsoid (heights are not used);
* local coordinates are east, north and up in metres, in a topocentric frame tangent to the WGS84
  ellipsoid at a stated origin (PROJ ``topocentric``).

Scalar geodesics come from GeographicLib; arrays use PROJ's geodesic routines through ``pyproj.Geod``.
Both implement Karney's algorithms, and the tests check that they agree.
"""

from .angles import angle_difference, normalise_azimuth
from .frames import WGS84_2D, WGS84_3D, FrameError, GeoPoint, decimal_str
from .geodesic import direct, inverse, inverse_many
from .local import LocalFrame
from .grid import LocalGrid

__all__ = [
    "WGS84_2D", "WGS84_3D", "FrameError", "GeoPoint", "decimal_str",
    "angle_difference", "normalise_azimuth",
    "direct", "inverse", "inverse_many",
    "LocalFrame", "LocalGrid",
]
