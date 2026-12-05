"""Phase 6: the audio view, event marking and synchronisation.

Covers: T-AUDIO-001, T-AUDIO-002, T-SYNC-001, T-SYNC-002
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from geoworkosint.media.audio import (AudioTrack, audio_info, audio_track, detect_onsets, envelope, record_event_file,
                                      record_events, run_event, spectrogram, event_file)
from geoworkosint.media.frames import MediaError
from geoworkosint.media.sync import cross_correlate, offset_observation, record_sync
from geoworkosint.schemas import errors

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg and ffprobe are needed to decode audio")
R = 16000


def _wav(x: np.ndarray, rate: int = R) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _clicks(times, dur=6.0, rate=R, tone=None):
    rng = np.random.default_rng(3)
    x = rng.normal(0, 0.002, int(dur * rate))
    if tone:
        x += 0.2 * np.sin(2 * np.pi * tone * np.arange(x.size) / rate)
    for t in times:
        i = int(round(t * rate))
        x[i:i + 400] += 0.8 * np.exp(-np.arange(400) / 60.0)
    return x


def _record(x):
    rec = {"id": "obs_" + "0" * 32, "case_id": "case_" + "1" * 32, "created_event_id": "ev_" + "2" * 32, "supersedes": None,
           **x, "derived_from": ["8" * 64], "operator": "u_test", "tamper_probability": None}
    return errors("observation", rec)


# --------------------------------------------------------------------------- T-AUDIO-001: decoding on the media clock
@needs_ffmpeg
def test_decoding_keeps_the_media_clock(tmp_path):
    """Covers: T-AUDIO-001"""
    wav = _wav(_clicks([1.0, 3.5]))
    tr = audio_track(wav, "a.wav")
    assert tr.rate == R and tr.t0 == 0.0 and abs(tr.duration - 6.0) < 1e-3
    assert [round(p["time_s"], 4) for p in detect_onsets(tr)] == [1.0, 3.5]
    # a sound stream that starts 0.25 s after the pictures: times are on the file's clock
    (tmp_path / "a.wav").write_bytes(wav)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=32x24:r=25:d=7", "-itsoffset", "0.25",
                    "-i", "a.wav", "-map", "0:v", "-map", "1:a", "-c:v", "mjpeg", "-c:a", "pcm_s16le", "v.mkv"], cwd=tmp_path, check=True)
    data = (tmp_path / "v.mkv").read_bytes()
    info = audio_info(data, "v.mkv")["streams"][0]
    assert info["codec"] == "pcm_s16le" and float(info["start_time"]) == pytest.approx(0.25, abs=1e-3)
    tr = audio_track(data, "v.mkv")
    assert [round(p["time_s"], 3) for p in detect_onsets(tr)] == [1.25, 3.75]
    seg = audio_track(data, "v.mkv", start_s="3.25", duration_s="1.5")      # a segment named on the media clock
    assert seg.t0 == pytest.approx(3.25) and abs(seg.duration - 1.5) < 1e-3
    assert audio_track(data, "v.mkv", start_s="0", duration_s="1").t0 == pytest.approx(0.25)
    assert [round(p["time_s"], 3) for p in detect_onsets(seg, long_s=0.1)] == [3.75]
    with pytest.raises(MediaError) as exc:
        audio_track(data, "v.mkv", rate=12345)
    assert exc.value.code == "rate_unsupported"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=32x24:r=25:d=1", "-c:v", "mjpeg", "mute.mkv"],
                   cwd=tmp_path, check=True)
    with pytest.raises(MediaError) as exc:
        audio_info((tmp_path / "mute.mkv").read_bytes(), "mute.mkv")
    assert exc.value.code == "no_audio"


def test_display_aids():
    """Covers: T-AUDIO-001"""
    tr = AudioTrack(_clicks([2.0], tone=1000).astype(np.float32), R, 10.0, 0, {}, {})
    env = envelope(tr, bins=600)
    k = int(np.argmax(env["max"]))
    assert abs(env["time_s"][k] - 12.0) < 0.02 and len(env["time_s"]) == 600
    sp = spectrogram(tr, nfft=512)
    quiet = sp["time_s"] < 11.5
    f = sp["freq_hz"][np.argmax(sp["db"][quiet].mean(0))]
    assert abs(f - 1000) <= R / 512
    assert sp["db"].shape == (sp["time_s"].size, sp["freq_hz"].size) and sp["time_s"].size <= 1500


# --------------------------------------------------------------------------- T-AUDIO-002: events as observations
def test_events_become_valid_observations(case, tmp_path):
    """Covers: T-AUDIO-002"""
    on = run_event({"tool": "onset", "event_id": "E1", "sensor_id": "V1", "time_s": "12.3456", "sigma_s": "0.002"})
    assert on["kind"] == "acoustic_onset" and on["value"]["clock_id"] == "V1" and on["reference_frame"]["time"] == "media_clock"
    fb = run_event({"tool": "flash_to_bang", "event_id": "E1", "sensor_id": "V1", "flash_time_s": "10", "flash_sigma_s": "0.02",
                    "bang_time_s": "12.5", "bang_sigma_s": "0.002"})
    assert fb["value"]["delay_s"] == "2.5" and float(fb["uncertainty"]["sigma"]) == pytest.approx(np.hypot(0.02, 0.002), abs=1e-6)
    assert _record(on) == [] and _record(fb) == []
    for bad, code in (({"tool": "x"}, "tool_unknown"), ({"tool": "onset", "event_id": "E1"}, "item_incomplete"),
                      ({"tool": "onset", "event_id": "E", "sensor_id": "V", "time_s": "1", "sigma_s": "0"}, "value_range"),
                      ({"tool": "flash_to_bang", "event_id": "E", "sensor_id": "V", "flash_time_s": "3", "flash_sigma_s": "0.1",
                        "bang_time_s": "2", "bang_sigma_s": "0.1"}, "value_range")):
        with pytest.raises(MediaError) as exc:
            run_event(bad)
        assert exc.value.code == code
    p = tmp_path / "rec.wav"
    p.write_bytes(_wav(_clicks([1.0])))
    sha = case.ingest(p)["outputs"][0]["sha256"]
    items = [{"tool": "onset", "event_id": "E1", "sensor_id": "V1", "time_s": "1.0", "sigma_s": "0.002"}]
    rec = record_events(case, sha, items, track_params={"rate": R})
    stored = json.loads(case.read_for_analysis(rec["measurement_set_sha256"], "test"))
    assert stored["observations"] == [run_event(items[0])] and stored["media_sha256"] == sha
    doc = event_file({"file": "rec.wav", "sha256": sha}, {"rate": R}, items)
    assert record_event_file(case, sha, doc)["observations"] == stored["observations"]
    doc["observations"][0]["value"]["time_s"] = "1.5"
    with pytest.raises(MediaError) as exc:
        record_event_file(case, sha, doc)
    assert exc.value.code == "set_mismatch"


# --------------------------------------------------------------------------- T-SYNC-001: cross-correlation
def _pair(offset, rate=R, periodic=False, seed=0):
    rng = np.random.default_rng(seed)
    real = rng.normal(0, 0.1, rate * 40)
    if periodic:
        real = 0.3 * np.sign(np.sin(2 * np.pi * 2 * np.arange(real.size) / rate))
    a = AudioTrack((real[: rate * 20] + rng.normal(0, 0.05, rate * 20)).astype(np.float32), rate, 50.0, 0, {}, {})
    start_b = 3.0          # b starts 3 s later in real time
    b = AudioTrack((real[rate * 3: rate * 23] + rng.normal(0, 0.05, rate * 20)).astype(np.float32), rate, 50.0 + start_b + offset, 0, {}, {})
    return a, b


@pytest.mark.parametrize("offset", [0.0, 1.23456, -4.5])
def test_cross_correlation_finds_the_offset(offset):
    """Covers: T-SYNC-001"""
    a, b = _pair(offset)
    res = cross_correlate(a, b, max_lag_s=6)
    assert res["offset_s"] == pytest.approx(offset, abs=1e-4) and not res["ambiguous"]
    assert 0 < res["sigma_s"] < 0.002 and len(res["part_offsets_s"]) >= 4
    assert abs(res["offset_s"] - offset) < 5 * res["sigma_s"] + 1e-4


def test_cross_correlation_reports_ambiguity_and_limits():
    """Covers: T-SYNC-001"""
    a, b = _pair(0.2, periodic=True)
    assert cross_correlate(a, b, max_lag_s=6)["ambiguous"]
    a, b = _pair(0.0)
    with pytest.raises(MediaError) as exc:
        cross_correlate(a, AudioTrack(b.samples, 8000, b.t0, 0, {}, {}))
    assert exc.value.code == "rate_mismatch"
    with pytest.raises(MediaError) as exc:
        cross_correlate(a, b, window=(50.0, 50.01))
    assert exc.value.code == "window_short"


# --------------------------------------------------------------------------- T-SYNC-002: synchronisation records
def test_offsets_are_valid_records_and_are_recorded(case, tmp_path):
    """Covers: T-SYNC-002"""
    ob = offset_observation("V1", "V2", 1.5, 0.004)
    ref = offset_observation("V1", "V2", 1.5, 0.004, reference={"lat_deg": "3.1", "lon_deg": "101.6"}, sensor_a="V1", sensor_b="V2")
    assert _record(ob) == [] and _record(ref) == [] and ref["reference_frame"]["datum"] == "WGS84"
    with pytest.raises(MediaError):
        offset_observation("V1", "V2", 1.5, 0.004, reference={"lat_deg": "3", "lon_deg": "101"})
    shas = []
    for name in ("a.wav", "b.wav"):
        (tmp_path / name).write_bytes(_wav(_clicks([1.0 if name == "a.wav" else 2.5])))
        shas.append(case.ingest(tmp_path / name)["outputs"][0]["sha256"])
    a, b = (audio_track(case.read_for_analysis(s, "test"), "x.wav") for s in shas) if shutil.which("ffmpeg") else _pair(1.5)
    res = cross_correlate(a, b, max_lag_s=3) if shutil.which("ffmpeg") else {"offset_s": 1.5, "sigma_s": 0.001, "method": "manual"}
    rec = record_sync(case, *shas, offset_observation("V1", "V2", res["offset_s"], max(res["sigma_s"], 1e-4)), res)
    stored = json.loads(case.read_for_analysis(rec["measurement_set_sha256"], "test"))
    assert stored["observations"][0]["kind"] == "clock_offset" and stored["media_a"] == shas[0]
    if shutil.which("ffmpeg"):
        assert float(stored["observations"][0]["value"]["offset_s"]) == pytest.approx(1.5, abs=2e-4)
