import subprocess
from pathlib import Path

import pytest

from imocam.config import Config

FFMPEG = Config(camera_ip="x", password="x").ffmpeg_path
FFPROBE = FFMPEG.with_name("ffprobe.exe")
_cache: dict = {}


def make_hevc(dest: Path, seconds: int) -> Path:
    subprocess.run([str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=size=320x240:rate=25", "-t", str(seconds),
                    "-c:v", "libx265", "-x265-params", "log-level=none", str(dest)],
                   check=True, capture_output=True)
    return dest


@pytest.fixture(scope="session")
def hevc_clip(tmp_path_factory) -> Path:
    """A 5 s HEVC .mkv standing in for a camera .dav file."""
    if not FFMPEG.exists():
        pytest.skip("ffmpeg not installed")
    return make_hevc(tmp_path_factory.mktemp("media") / "in.mkv", 5)


@pytest.fixture(scope="session")
def short_hevc_clip(tmp_path_factory) -> Path:
    if not FFMPEG.exists():
        pytest.skip("ffmpeg not installed")
    return make_hevc(tmp_path_factory.mktemp("media") / "short.mkv", 1)
