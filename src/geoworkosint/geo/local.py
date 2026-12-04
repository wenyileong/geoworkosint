"""A local east-north-up frame, through PROJ's ``cart`` and ``topocentric`` operations.

Frame: east, north and up in metres, with the origin at a stated WGS84 point and axes tangent to the
WGS84 ellipsoid there (north towards true north). Up is along the ellipsoid normal, not the plumb line.
"""

from __future__ import annotations

import numpy as np
from pyproj import Transformer

from .frames import WGS84_3D, GeoPoint


class LocalFrame:
    def __init__(self, origin: GeoPoint):
        self.origin = origin
        pipeline = ("+proj=pipeline +step +proj=axisswap +order=2,1 "
                    "+step +proj=unitconvert +xy_in=deg +xy_out=rad "
                    "+step +proj=cart +ellps=WGS84 "
                    f"+step +proj=topocentric +ellps=WGS84 +lat_0={float(origin.lat_deg)!r} +lon_0={float(origin.lon_deg)!r} "
                    f"+h_0={float(origin.h_m)!r}")
        self._t = Transformer.from_pipeline(pipeline)

    def describe(self) -> dict:
        return {"frame": "ENU", "units": "metre", "origin": self.origin.to_record(), "ellipsoid": "WGS84"}

    def to_enu(self, lat_deg, lon_deg, h_m=0.0):
        """East, north, up (metres) of WGS84 positions (scalars or arrays)."""
        lat, lon, h = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (lat_deg, lon_deg, h_m)))
        e, n, u = self._t.transform(lat, lon, h)
        return np.asarray(e), np.asarray(n), np.asarray(u)

    def to_geodetic(self, e_m, n_m, u_m=0.0):
        """WGS84 latitude, longitude (degrees) and ellipsoidal height (metres) of local positions."""
        e, n, u = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (e_m, n_m, u_m)))
        lat, lon, h = self._t.transform(e, n, u, direction="INVERSE")
        return np.asarray(lat), np.asarray(lon), np.asarray(h)

    def point(self, e_m: float, n_m: float, u_m: float = 0.0) -> GeoPoint:
        lat, lon, h = self.to_geodetic(e_m, n_m, u_m)
        return GeoPoint(float(lat), float(lon), float(h), WGS84_3D)
