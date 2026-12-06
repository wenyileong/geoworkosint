"""End-to-end synthetic acoustic case (the Phase 6 exit gate): several videos of the same events, on clocks
that disagree, synchronised from a common sound, located by M4.

An invented sound source fires ``events`` times. Recorders (videos with sound) stand at surveyed places;
each starts recording at its own moment, so their clocks disagree by seconds. Before the events (which come
from 30 s on) a public address loudspeaker at a known place plays a broadband announcement, which every recorder hears and which
is used to synchronise them by cross-correlation. One recorder also sees the first event's flash.
Optionally an error is injected into one synchronisation (as if an alignment had been done wrongly), beyond
its stated uncertainty, to show that the analysis absorbs it.

The videos are written as Matroska files (MJPEG pictures, 16-bit PCM sound at 16 kHz); one has its sound
stream starting a quarter of a second after its pictures, to exercise the media clock. Everything is
invented: no real place, person or event is depicted.
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..geo import GeoPoint, LocalFrame, decimal_str
from .scenario import _rng

RATE, FPS, W, H = 16000, 25, 32, 24
REGION_HALF = 3000.0
CENTRE = GeoPoint(3.139, 101.6869)


@dataclass
class Truth:
    source: GeoPoint
    sensors: list[dict]
    temperature_c: float
    emissions: list[float]            # real (reference) times of the events
    starts: dict[str, float]          # real time at which each recorder's clock reads zero
    loudspeaker: GeoPoint
    flash_sensor: str
    audio_delay: dict[str, float] = field(default_factory=dict)


def _speed(t):
    from ..modules.m4_acoustic import sound_speed
    return float(sound_speed(t))


def plan(seed: int, n_sensors: int = 4, events: int = 2) -> Truth:
    rng = _rng("acoustic_e2e", seed)
    frame = LocalFrame(CENTRE)
    e0, n0 = rng.uniform(-0.5 * REGION_HALF, 0.5 * REGION_HALF, 2)
    lat, lon, _ = frame.to_geodetic(e0, n0, 0.0)
    sensors = []
    for k in range(n_sensors):
        r, a = rng.uniform(400, 1500), 2 * np.pi * k / n_sensors + rng.uniform(-0.6, 0.6)
        la, lo, _ = frame.to_geodetic(e0 + r * np.sin(a), n0 + r * np.cos(a), 0.0)
        sensors.append({"sensor_id": f"V{k + 1}", "lat_deg": decimal_str(float(la), 9), "lon_deg": decimal_str(float(lo), 9)})
    la, lo, _ = frame.to_geodetic(e0 + rng.uniform(2500, 4000), n0 + rng.uniform(-2000, 2000), 0.0)
    starts = {s["sensor_id"]: float(rng.uniform(0, 3)) for s in sensors}
    emissions = [30.0 + 9.0 * k + float(rng.uniform(0, 2)) for k in range(events)]
    t = Truth(GeoPoint(float(lat), float(lon)), sensors, float(rng.uniform(5, 35)), emissions, starts,
              GeoPoint(float(la), float(lo)), sensors[0]["sensor_id"])
    t.audio_delay = {sensors[-1]["sensor_id"]: 0.25}
    return t


def _dist(frame, a: GeoPoint, b: dict | GeoPoint) -> float:
    pb = b if isinstance(b, GeoPoint) else GeoPoint(float(b["lat_deg"]), float(b["lon_deg"]))
    ea, na, _ = frame.to_enu(a.lat_deg, a.lon_deg, 0.0)
    eb, nb, _ = frame.to_enu(pb.lat_deg, pb.lon_deg, 0.0)
    return float(np.hypot(ea - eb, na - nb))


def render(truth: Truth, seed: int, duration: float = 55.0) -> dict[str, bytes]:
    """One Matroska file per recorder."""
    from ..extract.tools import discover
    tool = discover("ffmpeg", "ffmpeg", ("-version",))
    if tool is None:
        raise RuntimeError("ffmpeg is needed to write the synthetic videos")
    rng = _rng("acoustic_e2e_audio", seed)
    frame = LocalFrame(CENTRE)
    v = _speed(truth.temperature_c)
    n = int(duration * RATE)
    announce = rng.normal(0, 1, int(8 * RATE))                           # broadband announcement, 8 s
    spec = np.fft.rfft(announce)
    f = np.fft.rfftfreq(announce.size, 1 / RATE)
    spec[(f < 200) | (f > 3500)] = 0
    announce = np.fft.irfft(spec, announce.size)
    announce *= 0.25 / announce.std()
    bang = np.exp(-np.arange(int(0.08 * RATE)) / (0.012 * RATE)) * rng.normal(0, 1, int(0.08 * RATE))
    bang *= 0.9 / np.abs(bang).max()
    out = {}
    for s in truth.sensors:
        sid = s["sensor_id"]
        start = truth.starts[sid]
        delay = truth.audio_delay.get(sid, 0.0)                         # the sound stream starts later on this clock
        x = rng.normal(0, 0.01, n)                                      # each recorder's own background noise
        d_pa = _dist(frame, truth.loudspeaker, s)
        t_pa = 2.0 + d_pa / v - start - delay                           # seconds after the first sample
        i = int(round(t_pa * RATE))
        x[i:i + announce.size] += announce[: max(0, min(announce.size, n - i))] * (1000.0 / d_pa)
        d_src = _dist(frame, truth.source, s)
        for t0 in truth.emissions:
            ti = (t0 + d_src / v - start - delay) * RATE
            k = int(np.floor(ti))
            frac = ti - k
            pulse = np.interp(np.arange(bang.size) - frac, np.arange(bang.size), bang, left=0.0)  # sub-sample arrival
            x[k:k + bang.size] += pulse[: max(0, min(bang.size, n - k))] * min(1.0, 600.0 / d_src)
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
        wav = io.BytesIO()
        with wave.open(wav, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(pcm.tobytes())
        frames = np.full((int(duration * FPS), H, W), 40, dtype=np.uint8)
        if sid == truth.flash_sensor:
            fl = truth.emissions[0] - start                             # light arrives at once
            frames[int(np.floor(fl * FPS)) + 1] = 255                   # first frame exposed after the flash
        with tempfile.TemporaryDirectory(prefix="gwo-ac-") as tmp:
            (Path(tmp) / "a.wav").write_bytes(wav.getvalue())
            (Path(tmp) / "v.raw").write_bytes(frames.tobytes())
            args = [tool.path, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(FPS),
                    "-i", "v.raw"]
            if delay:
                args += ["-itsoffset", str(delay)]
            args += ["-i", "a.wav", "-map", "0:v", "-map", "1:a", "-c:v", "mjpeg", "-q:v", "5", "-c:a", "pcm_s16le",
                     "-bitexact", "-fflags", "+bitexact", "out.mkv"]
            subprocess.run(args, cwd=tmp, check=True, capture_output=True)
            out[f"{sid}.mkv"] = (Path(tmp) / "out.mkv").read_bytes()
    return out


def frame_brightness(data: bytes, name: str) -> tuple[np.ndarray, np.ndarray]:
    """Mean brightness and presentation time of every frame (for finding a flash)."""
    from ..extract.workers import run_isolated
    from ..media.frames import MediaError, ffmpeg, frame_index
    idx = frame_index(data, name)
    tool = ffmpeg()
    args = ["-v", "error", "-nostdin", "-i", "{input}", "-map", "0:v:0", "-vf", "scale=8:8", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    res = run_isolated(lambda p: [tool.path, *[p if a == "{input}" else a for a in args]], data, name)
    if res.outcome != "ok":
        raise MediaError("frame_unavailable", "could not read the frames")
    g = np.frombuffer(res.stdout, dtype=np.uint8).reshape(-1, 64).mean(1)
    t = np.array([float(f["time_s"]) for f in idx["frames"]])
    return g[: t.size], t[: g.size]


def build_case(case, seed: int = 1, *, sync_error_s: float = 0.0, workdir: str | Path | None = None) -> dict:
    """Run the whole acoustic case in ``case``; returns the model run, the summary and the truth."""
    from ..infer import Constraint, infer
    from ..infer.diagnostics import run_all
    from ..infer.record import record_model_run
    from ..media.audio import audio_track, detect_onsets, record_events
    from ..media.sync import cross_correlate, offset_observation, record_sync
    from ..modules.m4_acoustic import AcousticModule
    from ..report import record_summary
    truth = plan(seed)
    work = Path(workdir or tempfile.mkdtemp(prefix="gwo-ac-e2e-"))
    work.mkdir(parents=True, exist_ok=True)
    videos = render(truth, seed)
    frame = LocalFrame(CENTRE)
    rng = _rng("acoustic_e2e_survey", seed)
    survey = []
    for s in truth.sensors:                                         # surveyed recorder positions, 3 m error
        e, n, _ = frame.to_enu(float(s["lat_deg"]), float(s["lon_deg"]), 0.0)
        la, lo, _ = frame.to_geodetic(e + rng.normal(0, 3), n + rng.normal(0, 3), 0.0)
        survey.append({"sensor_id": s["sensor_id"], "lat_deg": decimal_str(float(la), 9), "lon_deg": decimal_str(float(lo), 9), "sigma_m": "3"})
    statement = {"note": "invented survey and weather (synthetic)", "recorders": survey,
                 "loudspeaker": {"lat_deg": decimal_str(truth.loudspeaker.lat_deg, 9), "lon_deg": decimal_str(truth.loudspeaker.lon_deg, 9)},
                 "air_temperature_c": decimal_str(truth.temperature_c + rng.normal(0, 2), 2), "air_temperature_sigma_c": "2"}
    files = {**videos, "survey.json": json.dumps(statement, indent=1).encode()}
    shas = {}
    for name, data in files.items():
        (work / name).write_bytes(data)
        shas[name] = case.ingest(work / name, justification=f"synthetic acoustic case: {name}")["outputs"][0]["sha256"]
    ids = [s["sensor_id"] for s in truth.sensors]
    tracks = {sid: audio_track(case.read_for_analysis(shas[f"{sid}.mkv"], "audio decoding"), f"{sid}.mkv", rate=RATE) for sid in ids}
    # events: the two strongest proposals after the announcement, in time order
    sets, onsets = [], {}
    for sid in ids:
        tr = tracks[sid]
        props = [p for p in detect_onsets(tr, start_s=tr.t0 + 27.0) if p["strength"] > 50]
        props = sorted(sorted(props, key=lambda p: -p["strength"])[: len(truth.emissions)], key=lambda p: p["time_s"])
        items = [{"tool": "onset", "event_id": f"E{k + 1}", "sensor_id": sid, "clock_id": sid,
                  "time_s": decimal_str(p["time_s"], 6), "sigma_s": decimal_str(max(p["sigma_s"], 0.002), 6)} for k, p in enumerate(props)]
        onsets[sid] = props
        if sid == truth.flash_sensor:
            bright, times = frame_brightness(case.read_for_analysis(shas[f"{sid}.mkv"], "flash search"), f"{sid}.mkv")
            k = int(np.argmax(np.diff(bright)) + 1)
            items.append({"tool": "flash_to_bang", "event_id": "E1", "sensor_id": sid,
                          "flash_time_s": decimal_str(float(times[k]) - 0.5 / FPS, 6), "flash_sigma_s": decimal_str(0.5 / FPS, 6),
                          "bang_time_s": items[0]["time_s"], "bang_sigma_s": items[0]["sigma_s"]})
        sets.append(record_events(case, shas[f"{sid}.mkv"], items, track_params={"rate": RATE, "stream": 0})["measurement_set_sha256"])
    # synchronisation from the announcement, each recorder against the first
    a = tracks[ids[0]]
    ref = {"lat_deg": statement["loudspeaker"]["lat_deg"], "lon_deg": statement["loudspeaker"]["lon_deg"]}
    syncs = []
    for k, sid in enumerate(ids[1:]):
        res = cross_correlate(a, tracks[sid], max_lag_s=8.0, window=(a.t0, a.t0 + 26.0), floor_s=0.0005)
        off = res["offset_s"] + (sync_error_s if k == 0 else 0.0)       # the injected error, if any, on the first
        ob = offset_observation(ids[0], sid, off, max(res["sigma_s"], 0.001), reference=ref, sensor_a=ids[0], sensor_b=sid)
        details = {**res, "injected_error_s": sync_error_s if k == 0 else 0.0}
        sets.append(record_sync(case, shas[f"{ids[0]}.mkv"], shas[f"{sid}.mkv"], ob, details)["measurement_set_sha256"])
        syncs.append(ob)
    events = []
    for s_ in sets:
        events += json.loads(case.read_for_analysis(s_, "analysis"))["observations"]
    positions = [{"kind": "position", "value": {"point_id": r["sensor_id"], "lat_deg": r["lat_deg"], "lon_deg": r["lon_deg"]}, "units": "metre",
                  "uncertainty": {"type": "normal", "sigma": r["sigma_m"]},
                  "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}} for r in survey]
    temp = {"kind": "air_temperature", "value": {"celsius": statement["air_temperature_c"]}, "units": "celsius",
            "uncertainty": {"type": "normal", "sigma": statement["air_temperature_sigma_c"]},
            "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "not_applicable"}}
    obs = positions + [temp] + [o for o in events if o["kind"] != "clock_offset"] + [o for o in events if o["kind"] == "clock_offset"]
    con = Constraint(AcousticModule(), obs, {"outlier_probability": "0.05", "outlier_range_s": "60"}, "M4_acoustic")
    post = infer(CENTRE, REGION_HALF, [con], target_m=1.0)
    diag = run_all(post)
    run = record_model_run(case, post, parents=sets + [shas["survey.json"]], diagnostics=diag,
                           justification="synthetic acoustic case: M4 from synchronised recordings")
    run_sha = [o["sha256"] for o in run["event"]["outputs"] if o["role"] == "model_run"][0]
    report = record_summary(case, run_sha)
    from ..infer.regions import map_point
    weights = AcousticModule().outlier_weights(map_point(post), obs, con.params)
    return {"observations": obs, "outlier_weights": weights, "truth": truth, "posterior": post, "model_run": run, "model_run_sha256": run_sha, "report": report, "objects": shas,
            "measurement_sets": sets, "diagnostics": diag, "syncs": syncs, "onsets": onsets, "tracks": tracks}
