"""Audio view and event marking (MEDIA-04).

Audio is decoded by ffmpeg as a separate program on a working copy (``extract.workers``), resampled to a
stated rate and mixed to one channel, as 16-bit samples. Times are on the media's own clock: the first
decoded sample is at the audio stream's start time as ffprobe reports it, so onset times and video frame
times of one file share a clock (which flash-to-bang needs).

* ``audio_info`` lists the audio streams (codec, rate, channels, start time, duration).
* ``audio_track`` decodes one stream, or a segment of it, into an ``AudioTrack``.
* ``envelope`` and ``spectrogram`` are display aids (waveform and time-frequency picture).
* ``detect_onsets`` proposes onset times (energy rising sharply over its recent level); the investigator
  confirms, moves or rejects each one. A proposal is not a finding.
* ``run_event`` turns a marked event into an observation (the single path, as for image measurements),
  and ``record_events`` stores an event set as a derivative of the media.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import numpy as np
from geoworkosint_verifier.canonical import canonicalize

from ..extract.workers import run_isolated
from ..geo import decimal_str
from .frames import MediaError, ffmpeg, ffprobe

FORMAT = "geoworkosint/audio-events/v1"
RATES = (8000, 16000, 22050, 32000, 44100, 48000)
MAX_SAMPLES = 30_000_000          # 16-bit output stays under the worker's 64 MB limit


@dataclass
class AudioTrack:
    samples: np.ndarray            # float32 in [-1, 1]
    rate: int
    t0: float                      # media-clock time of the first sample (seconds)
    stream: int
    tool: dict
    stream_info: dict

    @property
    def duration(self) -> float:
        return self.samples.size / self.rate

    def time_of(self, i) -> np.ndarray:
        return self.t0 + np.asarray(i, dtype=float) / self.rate

    def index_of(self, t) -> np.ndarray:
        return np.round((np.asarray(t, dtype=float) - self.t0) * self.rate).astype(int)


def _f(v, name, lo=None, hi=None) -> float:
    try:
        d = Decimal(str(v))
        if not d.is_finite():
            raise InvalidOperation
        x = float(d)
    except (InvalidOperation, ValueError, TypeError):
        raise MediaError("not_a_number", f"{name} is not a number") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise MediaError("value_range", f"{name} is out of range")
    return x


def audio_info(data: bytes, name: str) -> dict:
    tool = ffprobe()
    args = ["-v", "error", "-select_streams", "a", "-show_entries",
            "stream=index,codec_name,sample_rate,channels,start_time,duration", "-of", "json"]
    res = run_isolated(lambda p: [tool.path, *args, p], data, name)
    if res.outcome != "ok":
        raise MediaError("media_unreadable", f"ffprobe could not read the file ({res.outcome})")
    try:
        streams = json.loads(res.stdout).get("streams") or []
    except json.JSONDecodeError:
        raise MediaError("media_unreadable", "ffprobe output was not JSON") from None
    if not streams:
        raise MediaError("no_audio", "the file has no audio")
    out = []
    for k, s in enumerate(streams):
        out.append({"stream": k, "codec": s.get("codec_name"), "sample_rate": int(s.get("sample_rate") or 0),
                    "channels": int(s.get("channels") or 0), "start_time": s.get("start_time") or "0",
                    "duration": s.get("duration")})
    return {"streams": out, "tool": tool.record(args)}


def audio_track(data: bytes, name: str, *, rate: int = 16000, stream: int = 0, start_s=None, duration_s=None) -> AudioTrack:
    """Decode audio stream ``stream`` (from 0) to mono at ``rate``; optionally a segment from ``start_s``
    (a time on the media clock) lasting ``duration_s``. Timestamps are kept as the file has them
    (``-copyts``), so the segment's times agree with ffprobe's frame times."""
    if rate not in RATES:
        raise MediaError("rate_unsupported", f"rate must be one of {RATES}")
    info = audio_info(data, name)
    if not 0 <= int(stream) < len(info["streams"]):
        raise MediaError("stream_invalid", "no such audio stream")
    st = info["streams"][int(stream)]
    filters = []
    stream_start = _f(st["start_time"], "start_time")
    first = stream_start
    if start_s is not None or duration_s is not None:
        first = max(stream_start, _f(start_s if start_s is not None else stream_start, "start_s"))
        part = f"atrim=start={first:.6f}"
        if duration_s is not None:
            part += f":duration={_f(duration_s, 'duration_s', 0.001):.6f}"
        filters.append(part)
    tool = ffmpeg()
    args = ["-v", "error", "-nostdin", "-copyts", "-i", "{input}", "-map", f"0:a:{int(stream)}", "-vn", "-ac", "1", "-ar", str(rate)]
    if filters:
        args += ["-af", ",".join(filters)]
    args += ["-f", "s16le", "-c:a", "pcm_s16le", "-"]
    res = run_isolated(lambda p: [tool.path, *[p if a == "{input}" else a for a in args]], data, name)
    if res.outcome != "ok":
        raise MediaError("audio_unavailable", f"ffmpeg could not decode the audio ({res.outcome})")
    pcm = np.frombuffer(res.stdout[: len(res.stdout) // 2 * 2], dtype="<i2")
    if pcm.size == 0:
        raise MediaError("audio_unavailable", "no audio samples were decoded")
    if pcm.size >= MAX_SAMPLES:
        raise MediaError("audio_too_long", "the audio is too long to decode at once: choose a segment")
    return AudioTrack((pcm.astype(np.float32) / 32768.0), rate, first, int(stream), tool.record(args), st)


# --------------------------------------------------------------------------- display aids
def envelope(track: AudioTrack, bins: int = 2000, start_s=None, end_s=None) -> dict:
    """Minimum and maximum of the samples in ``bins`` equal time bins (the usual waveform picture)."""
    a = 0 if start_s is None else max(0, int(track.index_of(start_s)))
    b = track.samples.size if end_s is None else min(track.samples.size, int(track.index_of(end_s)))
    x = track.samples[a:b]
    bins = max(1, min(int(bins), max(1, x.size)))
    edges = np.linspace(0, x.size, bins + 1).astype(int)
    lo = np.array([x[i:j].min() if j > i else 0.0 for i, j in zip(edges[:-1], edges[1:])])
    hi = np.array([x[i:j].max() if j > i else 0.0 for i, j in zip(edges[:-1], edges[1:])])
    t = track.time_of(a + (edges[:-1] + edges[1:]) / 2)
    return {"time_s": t, "min": lo, "max": hi}


def spectrogram(track: AudioTrack, nfft: int = 512, hop: int | None = None, start_s=None, end_s=None, max_frames: int = 1500) -> dict:
    """Power in decibels (relative to full scale) by time and frequency, from a Hann-windowed short-time
    Fourier transform; the hop grows so that at most ``max_frames`` columns are made."""
    a = 0 if start_s is None else max(0, int(track.index_of(start_s)))
    b = track.samples.size if end_s is None else min(track.samples.size, int(track.index_of(end_s)))
    x = track.samples[a:b].astype(float)
    if x.size < nfft:
        x = np.pad(x, (0, nfft - x.size))
    hop = max(int(hop or nfft // 4), (x.size - nfft) // max_frames + 1)
    starts = np.arange(0, x.size - nfft + 1, hop)
    win = np.hanning(nfft)
    frames = np.stack([x[s:s + nfft] * win for s in starts])
    p = np.abs(np.fft.rfft(frames, axis=1)) ** 2 / (win ** 2).sum()
    db = 10 * np.log10(np.maximum(p, 1e-12))
    return {"time_s": track.time_of(a + starts + nfft / 2), "freq_hz": np.fft.rfftfreq(nfft, 1 / track.rate), "db": db}


def detect_onsets(track: AudioTrack, *, short_s: float = 0.002, long_s: float = 0.25, ratio: float = 10.0,
                  min_gap_s: float = 0.3, start_s=None, end_s=None) -> list[dict]:
    """Proposed onsets: where the short-term energy first exceeds ``ratio`` times the energy of the
    preceding ``long_s`` seconds. Each proposal carries its strength (the ratio reached) and a timing
    uncertainty of half the short window, at least one sample; proposals closer than ``min_gap_s`` to an
    earlier one are dropped."""
    a = 0 if start_s is None else max(0, int(track.index_of(start_s)))
    b = track.samples.size if end_s is None else min(track.samples.size, int(track.index_of(end_s)))
    x = track.samples[a:b].astype(float) ** 2
    ns, nl = max(1, int(round(short_s * track.rate))), max(2, int(round(long_s * track.rate)))
    c = np.concatenate([[0.0], np.cumsum(x)])
    idx = np.arange(nl, x.size - ns)
    if idx.size == 0:
        return []
    sta = (c[idx + ns] - c[idx]) / ns
    lta = (c[idx] - c[idx - nl]) / nl + 1e-12
    r = sta / lta
    above = r > ratio
    out, last = [], -np.inf
    starts = np.nonzero(above & ~np.concatenate([[False], above[:-1]]))[0]
    for s in starts:
        i = idx[s]
        t = float(track.time_of(a + i))
        if t - last < min_gap_s:
            continue
        # refine: the first sample in the short window whose square exceeds the background by the ratio
        seg = x[i:i + ns]
        k = int(np.argmax(seg > ratio * lta[s])) if (seg > ratio * lta[s]).any() else 0
        t = float(track.time_of(a + i + k))
        last = t
        peak = float(r[s:s + ns].max())
        out.append({"time_s": t, "strength": peak, "sigma_s": max(0.5 * short_s, 1.0 / track.rate)})
    return out


# --------------------------------------------------------------------------- events as observations
def run_event(item: dict) -> dict:
    """The observation a marked event gives. Items: ``{"tool": "onset", event_id, sensor_id, clock_id,
    time_s, sigma_s}`` or ``{"tool": "flash_to_bang", event_id, sensor_id, flash_time_s, flash_sigma_s,
    bang_time_s, bang_sigma_s}`` (both times on the same media clock)."""
    if not isinstance(item, dict) or item.get("tool") not in ("onset", "flash_to_bang"):
        raise MediaError("tool_unknown", "unknown event tool")
    try:
        if item["tool"] == "onset":
            t, s = _f(item["time_s"], "time_s"), _f(item["sigma_s"], "sigma_s", 1e-6, 10)
            return {"kind": "acoustic_onset",
                    "value": {"event_id": str(item["event_id"]), "sensor_id": str(item["sensor_id"]),
                              "clock_id": str(item.get("clock_id") or item["sensor_id"]), "time_s": decimal_str(t, 6)},
                    "units": "second", "uncertainty": {"type": "normal", "sigma": decimal_str(s, 6)},
                    "reference_frame": {"angle": "not_applicable", "time": "media_clock", "datum": "not_applicable"}}
        tf, sf = _f(item["flash_time_s"], "flash_time_s"), _f(item["flash_sigma_s"], "flash_sigma_s", 1e-6, 10)
        tb, sb = _f(item["bang_time_s"], "bang_time_s"), _f(item["bang_sigma_s"], "bang_sigma_s", 1e-6, 10)
        if tb <= tf:
            raise MediaError("value_range", "the bang must come after the flash")
        return {"kind": "flash_to_bang",
                "value": {"event_id": str(item.get("event_id") or ""), "sensor_id": str(item["sensor_id"]), "delay_s": decimal_str(tb - tf, 6)},
                "units": "second", "uncertainty": {"type": "normal", "sigma": decimal_str(float(np.hypot(sf, sb)), 6)},
                "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}}
    except KeyError as exc:
        raise MediaError("item_incomplete", f"the event lacks {exc.args[0]}") from None


def event_file(source: dict, track_params: dict, items: list[dict]) -> dict:
    return {"format": FORMAT, "source": source, "track": track_params, "items": items, "observations": [run_event(i) for i in items]}


def record_events(case, media_sha256: str, items: list[dict], *, track_params: dict | None = None, justification: str = "") -> dict:
    """Store marked events as a derivative of the media (role ``measurement_set``), with the observations
    computed from the items here."""
    from .. import __version__
    if case.object_status(media_sha256) != "live":
        raise MediaError("media_unknown", "the media is not a live object of this case")
    obs = [run_event(i) for i in items]
    blob = canonicalize({"format": FORMAT, "media_sha256": media_sha256, "track": track_params or {}, "items": items, "observations": obs})
    ev = case.derive_many([media_sha256], [(blob, "measurement_set")],
                          {"name": "geoworkosint.media.audio", "version": __version__, "binary_sha256": None, "args": []},
                          params={"action": "mark_audio", "count": len(obs), "kinds": sorted({o["kind"] for o in obs})},
                          justification=justification or "sound events marked")
    return {"measurement_set_sha256": ev["outputs"][0]["sha256"], "observations": obs, "event": ev}


def record_event_file(case, media_sha256: str, doc: dict, *, justification: str = "") -> dict:
    """Record a downloaded event file; its observations are recomputed from its items and must match."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise MediaError("set_invalid", "not an audio event file")
    items = list(doc.get("items") or [])
    if canonicalize([run_event(i) for i in items]) != canonicalize(doc.get("observations") or []):
        raise MediaError("set_mismatch", "the file's observations do not follow from its items")
    if (doc.get("source") or {}).get("sha256") not in (None, media_sha256):
        raise MediaError("set_invalid", "the file was made from different media")
    return record_events(case, media_sha256, items, track_params=doc.get("track"), justification=justification)
