"""Positions with their reference frame stated, and the boundary between numbers and records.

Computation uses binary floating point; records never do (CONTRIBUTING, rule 8). ``decimal_str`` is the
one place where a computed number becomes a record value, at a stated number of decimal places.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

#: Geodetic latitude and longitude on WGS84, degrees.
WGS84_2D = "EPSG:4326"
#: Geodetic latitude, longitude (degrees) and ellipsoidal height (metres) on WGS84.
WGS84_3D = "EPSG:4979"


class FrameError(ValueError):
    """A value is in a reference frame the function does not accept, or is not a valid position."""


@dataclass(frozen=True)
class GeoPoint:
    """A point on or above the WGS84 ellipsoid.

    ``lat_deg`` and ``lon_deg`` are geodetic degrees (north and east positive); ``h_m`` is the height
    above the ellipsoid in metres (not above sea level). ``crs`` records the frame and must be one of
    ``WGS84_2D`` or ``WGS84_3D``; points in other frames are converted with ``LocalFrame`` or pyproj
    before they reach this type.
    """

    lat_deg: float
    lon_deg: float
    h_m: float = 0.0
    crs: str = WGS84_3D

    def __post_init__(self) -> None:
        if self.crs not in (WGS84_2D, WGS84_3D):
            raise FrameError(f"unsupported frame {self.crs!r}; convert to WGS84 first")
        for name in ("lat_deg", "lon_deg", "h_m"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise FrameError(f"{name} must be a finite number, not {v!r}")
        for name in ("lat_deg", "lon_deg", "h_m"):  # numpy scalars become plain floats (their repr differs)
            object.__setattr__(self, name, float(getattr(self, name)))
        if not -90.0 <= self.lat_deg <= 90.0:
            raise FrameError(f"latitude {self.lat_deg} is outside [-90, 90]")
        if not -180.0 <= self.lon_deg <= 180.0:
            raise FrameError(f"longitude {self.lon_deg} is outside [-180, 180]")
        if self.crs == WGS84_2D and self.h_m != 0.0:
            raise FrameError("a two-dimensional point has no height")

    @classmethod
    def from_record(cls, value: dict) -> "GeoPoint":
        """From record values (decimal strings ``lat_deg``, ``lon_deg`` and optional ``h_m``)."""
        try:
            lat = float(Decimal(value["lat_deg"]))
            lon = float(Decimal(value["lon_deg"]))
            h = float(Decimal(value["h_m"])) if "h_m" in value else 0.0
        except (KeyError, ArithmeticError, TypeError, ValueError) as exc:
            raise FrameError(f"not a position record: {exc}") from None
        return cls(lat, lon, h, WGS84_3D if "h_m" in value else WGS84_2D)

    def to_record(self, places: int = 9) -> dict[str, str]:
        """Record values at ``places`` decimal places of a degree (9 places is about 0.1 mm)."""
        out = {"lat_deg": decimal_str(self.lat_deg, places), "lon_deg": decimal_str(self.lon_deg, places)}
        if self.crs == WGS84_3D:
            out["h_m"] = decimal_str(self.h_m, 3)
        return out


def decimal_str(value: float, places: int) -> str:
    """A finite number as a decimal string rounded half-even to ``places`` places, trailing zeros removed.

    Rounding goes through ``repr`` (the shortest string that reads back as the same float), so the result
    does not depend on the platform's printing of floats.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FrameError(f"not a finite number: {value!r}")
    if not 0 <= places <= 15:
        raise ValueError("places must be between 0 and 15")
    d = Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text
