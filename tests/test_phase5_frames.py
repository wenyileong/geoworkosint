"""Phase 5: frame navigation, frame extraction, blurred previews and logged reveals.

Covers: T-MEDIA-001, T-SAFE-001
"""

from __future__ import annotations

import io
import shutil
import subprocess

import pytest

from geoworkosint.media.frames import MediaError, extract_frame, frame_index, preview, record_frame, reveal

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")


def _numbered_video(path, n=12, size=32):
    """A lossless video whose frame k is a flat grey of level 10 * k (so a frame tells its own number)."""
    from PIL import Image
    frames = path.parent / "frames"
    frames.mkdir(exist_ok=True)
    for k in range(n):
        Image.new("RGB", (size, size), (10 * k, 10 * k, 10 * k)).save(frames / f"f{k:03d}.png")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "5", "-i", str(frames / "f%03d.png"), "-c:v", "ffv1",
                    "-g", "4", str(path)], check=True)
    return path


def _level(png: bytes) -> int:
    from PIL import Image
    return Image.open(io.BytesIO(png)).convert("L").getpixel((5, 5))


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    return _numbered_video(tmp_path_factory.mktemp("v") / "numbered.mkv")


def test_frame_index_lists_every_frame_with_its_time(video):
    """Covers: T-MEDIA-001"""
    ix = frame_index(video.read_bytes(), video.name)
    assert len(ix["frames"]) == 12 and (ix["width"], ix["height"]) == (32, 32)
    assert [f["time_s"] for f in ix["frames"][:3]] == ["0", "0.2", "0.4"]
    assert ix["frames"][0]["key"] and ix["tool"]["name"] == "ffprobe"
    assert all(isinstance(f["time_s"], str) for f in ix["frames"])


@pytest.mark.parametrize("n", [0, 3, 7, 11])
def test_frames_are_extracted_exactly(video, n):
    """Frame-accurate extraction: the frame's content says which frame it is.

    Covers: T-MEDIA-001
    """
    png, tool = extract_frame(video.read_bytes(), video.name, n)
    assert abs(_level(png) - 10 * n) <= 1 and tool["name"] == "ffmpeg"


def test_bad_requests_are_refused(video, tmp_path):
    """Covers: T-MEDIA-001"""
    with pytest.raises(MediaError):
        extract_frame(video.read_bytes(), video.name, 99)
    for bad in (-1, True, 1.5):
        with pytest.raises(MediaError):
            extract_frame(video.read_bytes(), video.name, bad)
    with pytest.raises(MediaError):
        frame_index(b"not a video at all", "x.mp4")


def test_previews_are_blurred_unless_revealed(tmp_path):
    """Covers: T-SAFE-001"""
    from PIL import Image, ImageDraw
    img = Image.new("L", (200, 200), 0)
    ImageDraw.Draw(img).rectangle([0, 0, 99, 199], fill=255)       # a hard black-and-white edge
    path = tmp_path / "edge.png"
    img.save(path)
    data = path.read_bytes()

    def edge_contrast(png):
        im = Image.open(io.BytesIO(png)).convert("L")
        w = im.width
        return abs(im.getpixel((w // 2 - 3, 50)) - im.getpixel((w // 2 + 3, 50)))

    assert edge_contrast(preview(data, "edge.png", reveal=True, width=200)) > 200
    assert edge_contrast(preview(data, "edge.png", width=200)) < 120
    assert Image.open(io.BytesIO(preview(data, "edge.png", width=100))).width == 100


def test_recorded_frames_and_reveals_are_in_the_ledger(case, video):
    """Covers: T-MEDIA-001, T-SAFE-001"""
    sha = case.ingest(video)["outputs"][0]["sha256"]
    out = record_frame(case, sha, 7)
    assert out["params"]["time_s"] == "1.4" and out["params"]["frames_total"] == 12
    assert abs(_level(case.vault.read_verified(out["frame_sha256"])) - 70) <= 1
    with pytest.raises(MediaError):
        reveal(case, out["frame_sha256"], "  ")
    reveal(case, out["frame_sha256"], "measure the shadow")
    case.close()
    from geoworkosint.inventory import load_events
    evs = load_events(case.case_dir)
    assert any(e["type"] == "derive" and e["outputs"][0]["role"] == "frame" and e["tool"]["name"] == "ffmpeg" for e in evs)
    assert any(e["type"] == "view" and e["params"]["purpose"] == "reveal: measure the shadow" for e in evs)
