"""Screenshot: one fresh full-resolution frame from the camera, as JPEG."""
from __future__ import annotations

import subprocess
from datetime import datetime

from .config import Config, rtsp_url
from .live import LiveLimiter

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT_S = 20


class SnapshotError(Exception):
    pass


def snapshot_command(cfg: Config) -> list[str]:
    return [str(cfg.ffmpeg_path), "-v", "error", "-rtsp_transport", "tcp",
            "-timeout", "5000000", "-i", rtsp_url(cfg, 0),
            "-frames:v", "1", "-q:v", "2", "-f", "image2", "-c:v", "mjpeg", "pipe:1"]


def snapshot_name(now: datetime) -> str:
    return now.strftime("imocam-%Y-%m-%d_%H-%M-%S.jpg")


def take_snapshot(cfg: Config, limiter: LiveLimiter, run=subprocess.run) -> bytes:
    """One screenshot at a time: each opens its own camera stream, besides the live relays."""
    with limiter.slot():
        try:
            r = run(snapshot_command(cfg), capture_output=True, timeout=TIMEOUT_S,
                    creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise SnapshotError("camera did not send a picture in time") from e
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8"):
        raise SnapshotError("no picture from the camera")
    return r.stdout
