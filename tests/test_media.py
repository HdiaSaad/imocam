import subprocess

import pytest

from imocam.media import MediaError, remux, thumbnail
from tests.conftest import FFMPEG, FFPROBE


def codec(path):
    return subprocess.run([str(FFPROBE), "-v", "error", "-select_streams", "v:0",
                           "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True).stdout.strip()


def test_remux_produces_hevc_mp4(hevc_clip, tmp_path):
    out = tmp_path / "a" / "out.mp4"
    remux(hevc_clip, out, FFMPEG)
    assert out.exists() and codec(out) == "hevc"
    assert list(tmp_path.rglob("*.part.mp4")) == []


def test_remux_bad_input_raises_and_cleans(tmp_path):
    bad = tmp_path / "bad.dav"
    bad.write_bytes(b"not a video" * 100)
    out = tmp_path / "out.mp4"
    with pytest.raises(MediaError):
        remux(bad, out, FFMPEG)
    assert not out.exists() and list(tmp_path.glob("*.part.mp4")) == []


def test_thumbnail_written(hevc_clip, tmp_path):
    mp4 = tmp_path / "c.mp4"
    remux(hevc_clip, mp4, FFMPEG)
    jpg = tmp_path / "c.jpg"
    thumbnail(mp4, jpg, FFMPEG)
    assert jpg.stat().st_size > 1000


def test_thumbnail_short_clip_falls_back(short_hevc_clip, tmp_path):
    mp4 = tmp_path / "s.mp4"
    remux(short_hevc_clip, mp4, FFMPEG)
    jpg = tmp_path / "s.jpg"
    thumbnail(mp4, jpg, FFMPEG, at_seconds=3.0)
    assert jpg.stat().st_size > 1000
