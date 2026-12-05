"""Synchronising recordings (MEDIA-05): manual alignment and assisted cross-correlation.

A synchronisation is an observation of kind ``clock_offset``: clock b's reading minus clock a's reading at
the same instant, with an uncertainty. Cross-correlation finds the lag at which the two recordings' sound
best agrees (with PHAT weighting, which sharpens the peak for broadband sounds); the uncertainty comes
from the scatter of the lags found in separate parts of the overlap, so a peak that wanders is reported
as uncertain. A common sound reaches recorders at different times when it comes from nearby: if its
source is a known place, give it (``reference``), and M4 accounts for the travel-time difference;
otherwise the offset includes that difference and the stated uncertainty must cover it.

Cross-correlation is assisted, not automatic: a second peak almost as high as the first (``ambiguous``)
means repetitive sound and the offset must be checked by ear or by eye.
"""

from __future__ import annotations

import numpy as np
from geoworkosint_verifier.canonical import canonicalize

from ..geo import decimal_str
from .audio import AudioTrack
from .frames import MediaError

FORMAT = "geoworkosint/sync/v1"


def _xcorr(xs: np.ndarray, seg: np.ndarray, kmax: int, phat: bool = True) -> np.ndarray:
    """c[k] = sum_i xs[i] seg[i + k] for k = 0 .. kmax, by FFT (PHAT-weighted if ``phat``)."""
    nfft = 1 << int(np.ceil(np.log2(xs.size + seg.size)))
    X = np.conj(np.fft.rfft(xs, nfft)) * np.fft.rfft(seg, nfft)
    if phat:
        X = X / np.maximum(np.abs(X), 1e-12 * max(np.abs(X).max(), 1e-300))
    return np.fft.irfft(X, nfft)[: kmax + 1]


def _peak(c: np.ndarray, max_lag: int) -> tuple[float, float, float]:
    k = int(np.argmax(c))
    frac = 0.0
    if 0 < k < c.size - 1:
        y0, y1, y2 = c[k - 1], c[k], c[k + 1]
        den = y0 - 2 * y1 + y2
        frac = 0.5 * (y0 - y2) / den if den < 0 else 0.0
    guard = max(3, c.size // 200)
    rest = np.concatenate([c[: max(0, k - guard)], c[k + guard + 1:]])
    second = float(rest.max()) if rest.size else 0.0
    return k - max_lag + frac, float(c[k]), second


def cross_correlate(a: AudioTrack, b: AudioTrack, *, max_lag_s: float = 10.0, window=None, segments: int = 8,
                    phat: bool = True, floor_s: float | None = None) -> dict:
    """Offset of clock b from clock a (b's reading minus a's at the same instant) from the recordings.

    ``window`` = (start, end) on clock a limits the sound used. The offset is from the whole window; its
    uncertainty is the scatter of offsets from ``segments`` equal parts divided by the square root of their
    number, and at least ``floor_s`` (default one sample)."""
    if a.rate != b.rate:
        raise MediaError("rate_mismatch", "decode both recordings at the same rate")
    r = a.rate
    lo, hi = (a.t0, a.t0 + a.duration) if window is None else (float(window[0]), float(window[1]))
    ia, ja = max(0, int(a.index_of(lo))), min(a.samples.size, int(a.index_of(hi)))
    x = a.samples[ia:ja].astype(float)
    max_lag = int(round(max_lag_s * r))
    # b's samples around the same span of its own clock shifted by up to max_lag
    if x.size < r // 10:
        raise MediaError("window_short", "the window is shorter than 0.1 s")

    def lag_of(xs: np.ndarray, start_index_a: int, ml: int, centre_s: float = 0.0, weighting: bool = phat):
        t_a = a.time_of(start_index_a)
        ib = int(b.index_of(t_a + centre_s)) - ml
        seg = np.zeros(xs.size + 2 * ml)
        lo_b, hi_b = max(0, ib), min(b.samples.size, ib + seg.size)
        if hi_b <= lo_b:
            return None
        seg[lo_b - ib:hi_b - ib] = b.samples[lo_b:hi_b]
        c = _xcorr(xs - xs.mean(), seg - seg.mean(), 2 * ml, weighting)  # c[k] pairs xs[i] with seg[i + k]
        k, top, second = _peak(c, 0)
        # xs[0] at clock-a time t_a matches b sample ib + k at clock-b time
        return float(b.time_of(ib + k) - t_a), top, second

    whole = lag_of(x, ia, max_lag)
    if whole is None:
        raise MediaError("no_overlap", "the recordings do not overlap within the lag allowed")
    offset, top, second = whole
    # repetitive sound: a second peak nearly as high, in the weighted or in the plain correlation
    plain = lag_of(x, ia, max_lag, weighting=False) if phat else whole
    ambiguous = second > 0.6 * top or plain[2] > 0.8 * plain[1]
    # scatter across parts, searching only near the whole-window result
    near = max(2, int(0.05 * r))
    parts = np.array_split(np.arange(ia, ja), max(2, int(segments)))
    lags = []
    for idx in parts:
        if idx.size < r // 20:
            continue
        got = lag_of(a.samples[idx[0]:idx[-1] + 1].astype(float), int(idx[0]), near, offset)
        if got is not None:
            lags.append(got[0])
    lags = np.array(lags)
    floor = floor_s if floor_s is not None else 1.0 / r
    sigma = max(float(lags.std(ddof=1) / np.sqrt(lags.size)) if lags.size > 2 else 10 * floor, floor)
    return {"offset_s": offset, "sigma_s": sigma, "peak": top, "second_peak": second, "ambiguous": bool(ambiguous),
            "plain_peak_ratio": plain[2] / plain[1] if plain[1] > 0 else 1.0,
            "part_offsets_s": [float(v) for v in lags], "window": [lo, hi], "rate": r, "method": "gcc_phat" if phat else "cross_correlation"}


def offset_observation(clock_a: str, clock_b: str, offset_s, sigma_s, *, reference: dict | None = None,
                       sensor_a: str | None = None, sensor_b: str | None = None) -> dict:
    """A ``clock_offset`` observation. ``reference`` = {lat_deg, lon_deg} of the common sound's source, if known."""
    value = {"clock_a": str(clock_a), "clock_b": str(clock_b), "offset_s": decimal_str(float(offset_s), 6)}
    if reference:
        if not sensor_a or not sensor_b:
            raise MediaError("item_incomplete", "a reference point needs the two sensors")
        value.update({"sensor_a": str(sensor_a), "sensor_b": str(sensor_b), "ref_lat_deg": str(reference["lat_deg"]),
                      "ref_lon_deg": str(reference["lon_deg"])})
    s = float(sigma_s)
    if not s > 0:
        raise MediaError("value_range", "the uncertainty must be positive")
    return {"kind": "clock_offset", "value": value, "units": "second", "uncertainty": {"type": "normal", "sigma": decimal_str(s, 6)},
            "reference_frame": {"angle": "not_applicable", "time": "media_clock", "datum": "WGS84" if reference else "not_applicable"}}


def record_sync(case, sha_a: str, sha_b: str, observation: dict, details: dict, *, justification: str = "") -> dict:
    """Store a synchronisation (manual or cross-correlated) as a derivative of both recordings."""
    from .. import __version__
    for s in (sha_a, sha_b):
        if case.object_status(s) != "live":
            raise MediaError("media_unknown", "a recording is not a live object of this case")
    def clean(v):
        if isinstance(v, bool) or v is None or isinstance(v, str):
            return v
        if isinstance(v, (int, np.integer)):
            return int(v)
        if isinstance(v, (float, np.floating)):
            return decimal_str(float(v), 9)
        if isinstance(v, dict):
            return {str(k): clean(x) for k, x in v.items()}
        return [clean(x) for x in v]
    clean = clean(details)
    blob = canonicalize({"format": FORMAT, "media_a": sha_a, "media_b": sha_b, "details": clean, "observations": [observation]})
    ev = case.derive_many([sha_a, sha_b], [(blob, "measurement_set")],
                          {"name": "geoworkosint.media.sync", "version": __version__, "binary_sha256": None, "args": []},
                          params={"action": "synchronise", "method": str(details.get("method", "manual")), "count": 1, "kinds": ["clock_offset"]},
                          justification=justification or "recordings synchronised")
    return {"measurement_set_sha256": ev["outputs"][0]["sha256"], "event": ev}


def sync_file(media_a: dict, media_b: dict, settings: dict, result: dict, observation: dict) -> dict:
    """The file the interface downloads: both recordings, the settings used, the result and the observation."""
    return {"format": FORMAT, "media_a": media_a, "media_b": media_b, "settings": settings,
            "result": {k: result[k] for k in ("offset_s", "sigma_s", "ambiguous") if k in result}, "observations": [observation]}


def record_sync_file(case, doc: dict, *, justification: str = "") -> dict:
    """Record a downloaded synchronisation file. The cross-correlation is run again on the case's own copies
    of both recordings with the settings in the file, and must give the same offset (to a microsecond)."""
    from .audio import audio_track
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or len(doc.get("observations") or []) != 1:
        raise MediaError("set_invalid", "not a synchronisation file")
    st = doc.get("settings") or {}
    sha_a, sha_b = (doc.get("media_a") or {}).get("sha256"), (doc.get("media_b") or {}).get("sha256")
    for s in (sha_a, sha_b):
        if not s or case.object_status(s) != "live":
            raise MediaError("media_unknown", "a recording named in the file is not a live object of this case")
    rate = int(st.get("rate", 16000))
    a = audio_track(case.read_for_analysis(sha_a, "synchronisation check"), "a.bin", rate=rate)
    b = audio_track(case.read_for_analysis(sha_b, "synchronisation check"), "b.bin", rate=rate)
    window = (float(st["start_s"]), float(st["end_s"])) if st.get("start_s") is not None else None
    res = cross_correlate(a, b, max_lag_s=float(st.get("max_lag_s", 10)), window=window)
    ob = doc["observations"][0]
    if abs(res["offset_s"] - float(ob["value"]["offset_s"])) > 1e-6:
        raise MediaError("set_mismatch", "the offset in the file does not follow from the recordings")
    expect = offset_observation(ob["value"]["clock_a"], ob["value"]["clock_b"], res["offset_s"], max(res["sigma_s"], 1e-4))
    if canonicalize(expect) != canonicalize(ob):
        raise MediaError("set_mismatch", "the observation in the file does not follow from the recordings")
    return record_sync(case, sha_a, sha_b, ob, {**res, "settings": st}, justification=justification)
