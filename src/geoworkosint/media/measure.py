"""Measurements on images that become observations with uncertainty (MEDIA-02, MEDIA-03).

The camera is a pinhole: a pixel (x, y) lies in direction (x - cx, cy - y, f) from the camera, in pixels,
with x to the right, y down and f the focal length in pixels. Lens distortion parameters are recorded but
not applied; frames should be undistorted first, and a model refuses distortion it cannot handle.

Every measurement states the uncertainty of the pixels picked (``sigma_px``) and of anything else it
uses (focal length, the image's north direction); these are propagated to the result by the derivative of
the formula (computed numerically), which is accurate while the uncertainties are small against the
quantities measured. Outputs are observation drafts (record parts) with decimal strings.

Tools:

* ``column_bearing``: horizontal angle of a pixel from the optical axis (a bearing in image axes, for M1).
* ``skyline_point``: horizontal and vertical angles of a skyline pixel for a camera of stated pitch and no
  roll (an elevation angle for M3). The pitch uncertainty is shared by every point of the skyline, so it is
  recorded with the point (``pitch_sigma_deg``) rather than added to the point's own uncertainty.
* ``segment_azimuth``: direction of a segment in an overhead image whose upward direction is a stated
  azimuth (a shadow azimuth for M2).
* ``length_ratio``: ratio of two segment lengths in the same image plane (a shadow-to-height ratio for M2).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal

from geoworkosint_verifier.canonical import canonicalize

from ..geo import decimal_str, normalise_azimuth

FORMAT = "geoworkosint/measurement-set/v1"
NA_FRAME = {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}


class MeasureError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _f(value, name: str, lo: float | None = None, hi: float | None = None) -> float:
    try:
        x = float(Decimal(str(value)))
    except Exception:
        raise MeasureError("not_a_number", f"{name} is not a number") from None
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise MeasureError("out_of_range", f"{name} is out of range")
    return x


@dataclass(frozen=True)
class Lens:
    """Pinhole camera for an image of ``width`` by ``height`` pixels."""

    width: int
    height: int
    focal_px: float
    focal_sigma_px: float = 0.0
    cx: float | None = None
    cy: float | None = None
    source: str = "stated"          # "metadata", "stated" or "estimated"
    distortion: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not (isinstance(self.width, int) and isinstance(self.height, int) and self.width > 0 and self.height > 0):
            raise MeasureError("lens_invalid", "image size must be positive whole numbers")
        if not self.focal_px > 0 or self.focal_sigma_px < 0:
            raise MeasureError("lens_invalid", "focal length must be positive and its uncertainty not negative")
        if self.source not in ("metadata", "stated", "estimated"):
            raise MeasureError("lens_invalid", "source must be metadata, stated or estimated")
        if any(float(v) != 0.0 for v in self.distortion.values()):
            raise MeasureError("distortion_unsupported", "undistort the frame first; distortion is recorded, not corrected")

    @classmethod
    def from_physical(cls, width: int, height: int, focal_mm, sensor_width_mm, *, focal_sigma_mm="0", source="metadata") -> "Lens":
        f, sw = _f(focal_mm, "focal_mm", 0.1, 5000), _f(sensor_width_mm, "sensor_width_mm", 0.1, 200)
        return cls(width, height, f * width / sw, _f(focal_sigma_mm, "focal_sigma_mm", 0) * width / sw, source=source)

    @classmethod
    def from_horizontal_fov(cls, width: int, height: int, fov_deg, *, fov_sigma_deg="0", source="estimated") -> "Lens":
        fov = math.radians(_f(fov_deg, "fov_deg", 1, 179))
        f = width / 2 / math.tan(fov / 2)
        df = width / 4 / math.sin(fov / 2) ** 2 * math.radians(_f(fov_sigma_deg, "fov_sigma_deg", 0))
        return cls(width, height, f, df, source=source)

    @property
    def centre(self) -> tuple[float, float]:
        return (self.width / 2 if self.cx is None else self.cx, self.height / 2 if self.cy is None else self.cy)

    def record(self) -> dict:
        cx, cy = self.centre
        return {"width": self.width, "height": self.height, "focal_px": decimal_str(self.focal_px, 4),
                "focal_sigma_px": decimal_str(self.focal_sigma_px, 4), "cx": decimal_str(cx, 3), "cy": decimal_str(cy, 3),
                "source": self.source, "distortion": {k: str(v) for k, v in self.distortion.items()}}

    def check_pixel(self, x: float, y: float) -> None:
        if not (0 <= x <= self.width and 0 <= y <= self.height):
            raise MeasureError("pixel_outside", "the pixel is outside the image")


def _propagate(fn, values: list[float], sigmas: list[float]) -> tuple[float, float]:
    """Value of ``fn`` and its standard deviation from independent input sigmas (central differences)."""
    v0 = fn(*values)
    var = 0.0
    for i, s in enumerate(sigmas):
        if s <= 0:
            continue
        h = max(s * 1e-3, 1e-9)
        up = list(values); dn = list(values)
        up[i] += h; dn[i] -= h
        d = (fn(*up) - fn(*dn)) / (2 * h)
        var += (d * s) ** 2
    return v0, math.sqrt(var)


def _wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def column_bearing(lens: Lens, x, y, sigma_px, point_id: str) -> dict:
    """Bearing of pixel (x, y) clockwise from the optical axis, in degrees (image axes), for M1."""
    x, y, s = _f(x, "x"), _f(y, "y"), _f(sigma_px, "sigma_px", 0.01, 1000)
    lens.check_pixel(x, y)
    cx, _ = lens.centre
    ang, sd = _propagate(lambda px, f: math.degrees(math.atan2(px - cx, f)), [x, lens.focal_px], [s, lens.focal_sigma_px])
    return {"kind": "bearing", "value": {"point_id": str(point_id)[:100], "azimuth_deg": decimal_str(normalise_azimuth(ang), 6)},
            "units": "degree", "uncertainty": {"type": "normal", "sigma": decimal_str(max(sd, 1e-6), 6)},
            "reference_frame": {"angle": "image_axes", "time": "not_applicable", "datum": "WGS84"}}


def skyline_point(lens: Lens, x, y, sigma_px, *, pitch_deg="0", pitch_sigma_deg="0", profile_id: str = "skyline") -> dict:
    """Relative azimuth and elevation of a skyline pixel for a camera of stated pitch and no roll, for M3."""
    x, y, s = _f(x, "x"), _f(y, "y"), _f(sigma_px, "sigma_px", 0.01, 1000)
    lens.check_pixel(x, y)
    pitch, psig = _f(pitch_deg, "pitch_deg", -45, 45), _f(pitch_sigma_deg, "pitch_sigma_deg", 0, 30)
    cx, cy = lens.centre

    def direction(px, py, f, p):
        # camera ray (right, up, forward), then rotated up by the pitch about the camera's right axis
        r, u, fw = px - cx, cy - py, f
        pr = math.radians(p)
        u2, fw2 = u * math.cos(pr) + fw * math.sin(pr), -u * math.sin(pr) + fw * math.cos(pr)
        return r, u2, fw2

    def azimuth(px, py, f, p):
        r, _, fw = direction(px, py, f, p)
        return math.degrees(math.atan2(r, fw))

    def elevation(px, py, f, p):
        r, u, fw = direction(px, py, f, p)
        return math.degrees(math.atan2(u, math.hypot(r, fw)))

    vals, sig = [x, y, lens.focal_px, pitch], [s, s, lens.focal_sigma_px, 0.0]
    az, az_sd = _propagate(azimuth, vals, sig)
    el, el_sd = _propagate(elevation, vals, sig)   # the pitch error is shared by all points: recorded apart
    return {"kind": "elevation_angle",
            "value": {"profile_id": str(profile_id)[:100], "azimuth_deg": decimal_str(normalise_azimuth(az), 6),
                      "azimuth_sigma_deg": decimal_str(max(az_sd, 1e-6), 6), "elevation_deg": decimal_str(el, 6),
                      "pitch_sigma_deg": decimal_str(psig, 6)},
            "units": "degree", "uncertainty": {"type": "normal", "sigma": decimal_str(max(el_sd, 1e-6), 6)},
            "reference_frame": {"angle": "image_axes", "time": "not_applicable", "datum": "WGS84"}}


def segment_azimuth(p0, p1, sigma_px, *, image_up_azimuth_deg, image_up_sigma_deg, object_id: str = "object") -> dict:
    """Azimuth of the segment from ``p0`` to ``p1`` (for a shadow: from the object's base to the shadow's
    tip) in an overhead image whose upward direction points at ``image_up_azimuth_deg`` (true north)."""
    x0, y0, x1, y1 = (_f(v, "point") for v in (*p0, *p1))
    s = _f(sigma_px, "sigma_px", 0.01, 1000)
    up, upsig = _f(image_up_azimuth_deg, "image_up_azimuth_deg", -360, 360), _f(image_up_sigma_deg, "image_up_sigma_deg", 0, 30)
    if math.hypot(x1 - x0, y1 - y0) < 3 * s:
        raise MeasureError("segment_short", "the segment is too short for its pixel uncertainty")
    az, sd = _propagate(lambda a, b, c, d, u: u + math.degrees(math.atan2(c - a, -(d - b))), [x0, y0, x1, y1, up], [s, s, s, s, upsig])
    return {"kind": "shadow_azimuth", "value": {"object_id": str(object_id)[:100], "azimuth_deg": decimal_str(normalise_azimuth(az), 6)},
            "units": "degree", "uncertainty": {"type": "normal", "sigma": decimal_str(max(sd, 1e-6), 6)},
            "reference_frame": {"angle": "true_north", "time": "not_applicable", "datum": "WGS84"}}


def length_ratio(numerator, denominator, sigma_px, *, object_id: str = "object", denominator_sigma_rel="0") -> dict:
    """Ratio of the lengths of two segments ((x0, y0, x1, y1) each) in the same image plane: for a shadow
    measured against a vertical object of known height laid out in the same plane (or a scale of that
    height), the shadow-to-height ratio. ``denominator_sigma_rel`` adds a relative uncertainty for the
    reference length itself (for example a known height known to 5 per cent: "0.05")."""
    a = [_f(v, "segment") for v in numerator]
    b = [_f(v, "segment") for v in denominator]
    if len(a) != 4 or len(b) != 4:
        raise MeasureError("segment_invalid", "segments are (x0, y0, x1, y1)")
    s = _f(sigma_px, "sigma_px", 0.01, 1000)
    rel = _f(denominator_sigma_rel, "denominator_sigma_rel", 0, 1)
    lb = math.hypot(b[2] - b[0], b[3] - b[1])
    if lb < 5 * s:
        raise MeasureError("segment_short", "the reference segment is too short for its pixel uncertainty")
    ratio, sd = _propagate(lambda *v: math.hypot(v[2] - v[0], v[3] - v[1]) / math.hypot(v[6] - v[4], v[7] - v[5]),
                           a + b, [s] * 8)
    sd = math.hypot(sd, ratio * rel)
    return {"kind": "shadow_length", "value": {"object_id": str(object_id)[:100], "ratio": decimal_str(ratio, 6)},
            "units": "ratio", "uncertainty": {"type": "normal", "sigma": decimal_str(max(sd, 1e-6), 6)},
            "reference_frame": dict(NA_FRAME, datum="WGS84")}


def measurement_set(frame_sha256: str, lens: Lens | None, items: list[dict], observations: list[dict]) -> bytes:
    """The stored record of a measuring session: what was picked, with which lens, and what it produced."""
    if len(items) != len(observations):
        raise MeasureError("set_invalid", "one observation per measured item")
    return canonicalize({"format": FORMAT, "frame_sha256": frame_sha256, "lens": lens.record() if lens else None,
                         "items": items, "observations": observations})


def record_measurements(case, frame_sha256: str, lens: Lens | None, items: list[dict], observations: list[dict],
                        *, justification: str = "") -> dict:
    """Store a measurement set as a derivative of the frame (role ``measurement_set``). The observations
    become records when a model run uses them, naming this set as their source."""
    if case.object_status(frame_sha256) != "live":
        raise MeasureError("frame_unknown", "the frame is not a live object of this case")
    blob = measurement_set(frame_sha256, lens, items, observations)
    ev = case.derive_many([frame_sha256], [(blob, "measurement_set")],
                          {"name": "geoworkosint.media.measure", "version": _version(), "binary_sha256": None, "args": []},
                          params={"action": "measure", "count": len(observations), "kinds": sorted({o["kind"] for o in observations})},
                          justification=justification or "measurements on a frame")
    return {"measurement_set_sha256": ev["outputs"][0]["sha256"], "event": ev}


def _version() -> str:
    from .. import __version__
    return __version__
