"""Angle bookkeeping for azimuths in degrees. These are wrap-arounds, not geodesy."""

from __future__ import annotations

import numpy as np


def normalise_azimuth(deg):
    """An azimuth (or array of them) in degrees, wrapped into [0, 360)."""
    out = np.mod(np.asarray(deg, dtype=float), 360.0)
    out = np.where(out >= 360.0, 0.0, out)  # np.mod can return 360.0 for tiny negative inputs
    return float(out) if np.ndim(out) == 0 else out


def angle_difference(a, b):
    """``a - b`` in degrees, wrapped into (-180, 180]. Works on scalars and arrays."""
    d = np.mod(np.asarray(a, dtype=float) - np.asarray(b, dtype=float) + 180.0, 360.0) - 180.0
    d = np.where(d == -180.0, 180.0, d)
    return float(d) if np.ndim(d) == 0 else d
