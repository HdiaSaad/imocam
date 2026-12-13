"""Live view: ffmpeg copies the camera's RTSP stream (no re-encode) into fragmented MP4
that the browser plays directly, served through imocam's own web server.

One ffmpeg per quality is shared by every viewer (LiveRelay): the camera only serves a
few streams at once. The relay keeps the fragments since the last keyframe so a viewer
who joins or comes back sees an image at once, and keeps the camera stream for
LIVE_GRACE_S after the last viewer left (switching windows does not restart it).

No separate relay process or API is exposed: the stream is only reachable through the
web app, which rejects foreign Host/Origin headers.
"""
from __future__ import annotations

import logging
import queue
import subprocess
import threading
from pathlib import Path
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from .config import Config, rtsp_url
from .fmp4 import FragmentAssembler, is_keyframe

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
QUALITIES = {"sub": 1, "main": 0}
CHUNK = 64 * 1024
LIVE_GRACE_S = 60.0       # keep the camera stream this long after the last viewer left
VIEWER_QUEUE_MAX = 300    # fragments (~10-20 s of video) a viewer may lag before being dropped
START_TIMEOUT_S = 10.0    # wait this long for the first image (keyframes come every ~4 s)
GOP_MAX = 600             # fragments cached at most; beyond, wait for the next keyframe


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


def probe_codec(cfg: Config, quality: str, run=subprocess.run) -> str:
    """"h264" or "hevc": what the camera sends now (the HD stream can be either, see the
    "Vidéo compatible" camera setting). The light stream is always H.264."""
    if quality == "sub":
        return "h264"
    ffprobe = Path(cfg.ffmpeg_path).with_name("ffprobe.exe")
    try:
        out = run([str(ffprobe), "-v", "error", "-rtsp_transport", "tcp", "-timeout", "5000000",
                   "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                   rtsp_url(cfg, QUALITIES[quality])],
                  capture_output=True, text=True, timeout=15,
                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "h264" if out.stdout.strip() == "h264" else "hevc"
    except Exception:  # no ffprobe, camera away: the camera's default
        log.warning("codec probe failed for %s, assuming HEVC", quality)
        return "hevc"


def live_command(cfg: Config, quality: str, codec: str | None = None) -> list[str]:
    # The camera pads its parameter sets with zero bytes, which the MP4 muxer miscounts
    # (unplayable output: bad NAL sizes on H.264, RPS errors on H.265). The *_metadata
    # filters rewrite those units cleanly without touching the video.
    codec = codec or ("h264" if quality == "sub" else "hevc")
    bsf = ["-bsf:v", f"{codec}_metadata"]
    # -timeout (µs): give up if the camera stops sending, so a vanished camera
    # releases the viewer slot instead of blocking forever.
    # -fflags nobuffer + one fragment per frame: each frame reaches the browser at once
    # instead of waiting for the next keyframe (~1.3 s on this camera).
    return [str(cfg.ffmpeg_path), "-v", "error", "-rtsp_transport", "tcp",
            "-fflags", "nobuffer", "-timeout", "5000000", "-i", rtsp_url(cfg, QUALITIES[quality]),
            "-an", "-c:v", "copy", *bsf, "-f", "mp4",
            "-movflags", "frag_every_frame+empty_moov+default_base_moof", "pipe:1"]


class _Viewer:
    def __init__(self, items: list[bytes]):
        self.q: queue.Queue = queue.Queue()
        for item in items:
            self.q.put(item)
        self.max = len(items) + VIEWER_QUEUE_MAX  # the cached start is not lag

    def offer(self, item: bytes) -> bool:
        """Queue a fragment; False (and end of stream queued) if the viewer lags too far."""
        if self.q.qsize() >= self.max:
            self.q.put(None)
            return False
        self.q.put(item)
        return True


class LiveRelay:
    """One ffmpeg feeding any number of viewers (see the module docstring)."""

    def __init__(self, command: list[str], grace_s: float = LIVE_GRACE_S,
                 popen: Callable = subprocess.Popen, start_timeout: float = START_TIMEOUT_S,
                 name: str = "live"):
        self.command = list(command)
        self._grace_s, self._popen = grace_s, popen
        self._start_timeout, self._name = start_timeout, name
        self._cond = threading.Condition()
        self._proc = None
        self._run = 0                  # incremented at each ffmpeg start
        self._init = b""
        self._gop: list[bytes] = []    # fragments since the last keyframe
        self._viewers: list[_Viewer] = []
        self._timer: threading.Timer | None = None

    @property
    def running(self) -> bool:
        with self._cond:
            return self._proc is not None

    def subscribe(self) -> Iterator[bytes]:
        viewer = None
        try:
            with self._cond:
                self._cancel_timer()
                if self._proc is None:
                    self._start()
                run, deadline = self._run, time.monotonic() + self._start_timeout
                while not (self._init and self._gop):
                    left = deadline - time.monotonic()
                    if self._run != run or self._proc is None:
                        return
                    if left <= 0:
                        log.warning("live %s: no image from the camera", self._name)
                        if not self._viewers:  # a stuck ffmpeg: let the next viewer retry
                            self._cancel_timer()
                            self._proc.kill()
                        return
                    self._cond.wait(left)
                viewer = _Viewer([self._init, *self._gop])
                self._viewers.append(viewer)
            while True:
                item = viewer.q.get()
                if item is None:
                    return
                yield item
        finally:
            if viewer is not None:
                with self._cond:
                    if viewer in self._viewers:
                        self._viewers.remove(viewer)
                    self._arm_timer_if_idle()

    def stop(self) -> None:
        with self._cond:
            self._cancel_timer()
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    # -- internals (called with the lock held unless noted) ---------------------------

    def _start(self) -> None:
        self._proc = self._popen(self.command, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        self._run += 1
        self._init, self._gop = b"", []
        threading.Thread(target=self._read, args=(self._proc, self._run),
                         name=f"live-{self._name}", daemon=True).start()
        log.info("live %s started", self._name)

    def _read(self, proc, run: int) -> None:  # reader thread, without the lock
        assembler = FragmentAssembler()
        try:
            while True:
                data = proc.stdout.read1(CHUNK)  # whatever is ready: no added latency
                if not data:
                    break
                with self._cond:
                    for kind, item in assembler.feed(data):
                        self._publish(kind, item)
        except Exception:
            log.exception("live %s: reading ffmpeg failed", self._name)
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(5)
            except Exception:
                pass
            with self._cond:
                if self._run == run:
                    self._proc = None
                    self._init, self._gop = b"", []
                    self._cancel_timer()
                for v in self._viewers:
                    v.q.put(None)
                self._viewers.clear()
                self._cond.notify_all()
            log.info("live %s stopped", self._name)

    def _publish(self, kind: str, item: bytes) -> None:
        if kind == "init":
            self._init = item
            return
        if is_keyframe(item):
            self._gop = [item]
        elif self._gop:
            self._gop.append(item)
            if len(self._gop) > GOP_MAX:
                self._gop = []  # new viewers wait for the next keyframe
        # viewers already watching started on a keyframe: they get every fragment
        self._viewers = [v for v in self._viewers if v.offer(item)]
        self._cond.notify_all()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _arm_timer_if_idle(self) -> None:
        if self._viewers or self._proc is None or self._timer is not None:
            return
        timer = threading.Timer(self._grace_s, self._grace_expired)
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _grace_expired(self) -> None:  # timer thread
        with self._cond:
            if self._timer is None or self._viewers:
                return
            self._timer = None
            proc = self._proc
        if proc is not None and proc.poll() is None:
            log.info("live %s: no viewer for %.0f s, stopping", self._name, self._grace_s)
            proc.kill()


class RelayHub:
    """One relay per quality; a relay is replaced when the camera URL changes (new IP
    or password), which ends its viewers' streams (their pages reconnect)."""

    def __init__(self, make_relay: Callable[[list[str], str], LiveRelay] =
                 lambda command, name: LiveRelay(command, name=name),
                 probe: Callable[[Config, str], str] = probe_codec):
        self._make, self._probe = make_relay, probe
        self._relays: dict[str, LiveRelay] = {}
        self._codecs: dict[str, str] = {}  # probed once, again after a stream gave nothing
        self._lock = threading.Lock()

    def stream(self, cfg: Config, quality: str) -> Iterator[bytes]:
        codec = self._codecs.get(quality)
        if codec is None:
            codec = self._codecs[quality] = self._probe(cfg, quality)
        command = live_command(cfg, quality, codec)
        with self._lock:
            relay = self._relays.get(quality)
            if relay is not None and relay.command != command:
                relay.stop()
                relay = None
            if relay is None:
                relay = self._relays[quality] = self._make(command, quality)
        return self._watch(relay.subscribe(), quality)

    def _watch(self, frames: Iterator[bytes], quality: str) -> Iterator[bytes]:
        got = False
        try:
            for frame in frames:
                got = True
                yield frame
        finally:
            if not got:  # nothing came: the codec may have changed, probe next time
                self._codecs.pop(quality, None)
            close = getattr(frames, "close", None)
            if close:
                close()

    def forget_codecs(self) -> None:
        """The camera's video format was changed: probe again on the next stream."""
        self._codecs.clear()

    def stop_all(self) -> None:
        """At exit: no ffmpeg may outlive imocam."""
        with self._lock:
            relays, self._relays = list(self._relays.values()), {}
        for relay in relays:
            relay.stop()
