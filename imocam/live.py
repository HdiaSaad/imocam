"""Run go2rtc as a supervised child process that relays the camera to the browser."""
from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path

from .config import Config, rtsp_url

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WEBRTC_PORT = 8555
# Only what go2rtc's stream.html player needs: blocks the stream-management API
# (e.g. PUT /api/streams with exec: sources) from malicious pages / DNS rebinding.
ALLOWED_PATHS = ("/stream.html", "/video-stream.js", "/video-rtc.js", "/api/ws")


def go2rtc_config(cfg: Config) -> str:
    return (
        "api:\n"
        f'  listen: "127.0.0.1:{cfg.go2rtc_port}"\n'
        "  allow_paths:\n"
        + "".join(f'    - "{p}"\n' for p in ALLOWED_PATHS)
        + "rtsp:\n"
        '  listen: ""\n'
        "webrtc:\n"
        f'  listen: "127.0.0.1:{WEBRTC_PORT}"\n'
        f'  candidates: ["127.0.0.1:{WEBRTC_PORT}"]\n'
        "streams:\n"
        f'  imocam_sub: "{rtsp_url(cfg, 1)}"\n'
        f'  imocam_main: "{rtsp_url(cfg, 0)}"\n'
    )


class Go2rtcSupervisor:
    RESTART_DELAY = 5.0

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.run_dir = Path(cfg.data_dir) / "run"
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _write_config(self) -> Path:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        path = self.run_dir / "go2rtc.yaml"
        path.write_text(go2rtc_config(self.cfg), encoding="utf-8")
        return path

    def _launch(self) -> None:
        conf = self._write_config()
        logf = open(self.run_dir / "go2rtc.log", "ab")
        with self._lock:
            self._proc = subprocess.Popen([str(self.cfg.go2rtc_path), "-config", str(conf)],
                                          stdout=logf, stderr=subprocess.STDOUT,
                                          creationflags=_NO_WINDOW)
        logf.close()
        log.info("go2rtc started (pid %s)", self._proc.pid)

    def _loop(self) -> None:
        while not self._stop.is_set():
            proc = self._proc
            if proc is not None and proc.poll() is None:
                self._stop.wait(1.0)
                continue
            if proc is not None:
                log.warning("go2rtc exited (%s), restarting in %.0fs", proc.returncode,
                            self.RESTART_DELAY)
                if self._stop.wait(self.RESTART_DELAY):
                    break
            try:
                self._launch()
            except OSError as e:
                log.error("cannot start go2rtc: %s", e)
                self._stop.wait(self.RESTART_DELAY)

    def start(self) -> None:
        if not Path(self.cfg.go2rtc_path).exists():
            log.warning("%s not found - live view disabled (run scripts/setup_go2rtc.ps1)",
                        self.cfg.go2rtc_path)
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="go2rtc", daemon=True)
        self._thread.start()

    def _kill(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(10)
        self._kill()
