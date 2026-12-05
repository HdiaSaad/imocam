"""Live view: ffmpeg copies the camera's RTSP stream (no re-encode) into fragmented MP4
that the browser plays directly, served through imocam's own web server.

No separate relay process or API is exposed: the stream is only reachable through the
web app, which rejects foreign Host/Origin headers.
"""
from __future__ import annotations

import logging
import subprocess
import threading
from contextlib import contextmanager
from typing import Iterator

from .config import Config, rtsp_url

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
QUALITIES = {"sub": 1, "main": 0}
CHUNK = 64 * 1024


class LiveBusy(Exception):
    pass


class LiveLimiter:
    """Caps simultaneous live viewers (the camera limits concurrent streams)."""

    def __init__(self, max_viewers: int = 2):
        self._sem = threading.BoundedSemaphore(max_viewers)

    @contextmanager
    def slot(self):
        if not self._sem.acquire(blocking=False):
            raise LiveBusy("too many live viewers")
        try:
            yield
        finally:
            self._sem.release()


def live_command(cfg: Config, quality: str) -> list[str]:
    # The camera pads its parameter sets with zero bytes, which the MP4 muxer miscounts
    # (unplayable output: bad NAL sizes on H.264, RPS errors on H.265). The *_metadata
    # filters rewrite those units cleanly without touching the video.
    bsf = ["-bsf:v", "h264_metadata" if quality == "sub" else "hevc_metadata"]
    # -timeout (µs): give up if the camera stops sending, so a vanished camera
    # releases the viewer slot instead of blocking forever.
    # -fflags nobuffer + one fragment per frame: each frame reaches the browser at once
    # instead of waiting for the next keyframe (~1.3 s on this camera).
    return [str(cfg.ffmpeg_path), "-v", "error", "-rtsp_transport", "tcp",
            "-fflags", "nobuffer", "-timeout", "5000000", "-i", rtsp_url(cfg, QUALITIES[quality]),
            "-an", "-c:v", "copy", *bsf, "-f", "mp4",
            "-movflags", "frag_every_frame+empty_moov+default_base_moof", "pipe:1"]


def stream_live(cfg: Config, quality: str, limiter: LiveLimiter) -> Iterator[bytes]:
    """Yields MP4 bytes until the viewer disconnects (generator closed) or the camera
    stream ends; ffmpeg is always killed afterwards."""
    with limiter.slot():
        proc = subprocess.Popen(live_command(cfg, quality), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        log.info("live view started (%s)", quality)
        try:
            while True:
                data = proc.stdout.read1(CHUNK)  # whatever is ready: no added latency
                if not data:
                    break
                yield data
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            log.info("live view stopped (%s)", quality)
