"""Run imocam: python -m imocam [--config config.toml]"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import waitress

from .config import ConfigError, load_config
from .control import CameraControl
from .dahua import CameraError, DahuaClient
from .discover import find_camera, ip_matches_mac, load_saved_ip, save_ip
from .index import ClipIndex
from .instance import acquire_instance_lock, wait_for_instance_lock
from .live import RelayHub
from .logsetup import setup_logging
from .notify import DetectionWatcher, detection_toast
from .settings import Settings
from .state import ServiceState
from .sync import run_cycle
from .tray import Tray, restart_argv
from .web import make_app

log = logging.getLogger("imocam")
FULL_SCAN_EVERY = timedelta(hours=1)
WEB_THREADS = 32  # each live viewer holds one for the whole stream


def needs_full_scan(last_full: datetime | None, now: datetime, backlog: int = 0) -> bool:
    """Full scans find older missing clips: at start, hourly, and while a backlog remains."""
    return last_full is None or backlog > 0 or now - last_full >= FULL_SCAN_EVERY


def sync_loop(settings: Settings, index: ClipIndex, state: ServiceState,
              stop: threading.Event) -> None:
    """Settings changed in the page apply from the next cycle."""
    cfg = settings.config()

    def factory(ip: str):
        return DahuaClient(cfg.sdk_dir, ip, cfg.camera_port, cfg.username, cfg.password)

    def read_serial(host: str) -> str | None:
        try:
            with factory(host) as cam:
                return cam.serial
        except CameraError:
            return None

    def discover() -> str | None:
        return find_camera(state.camera_ip or cfg.camera_ip, cfg.camera_port,
                           cfg.camera_serial, read_serial, mac=cfg.camera_mac)
    last_full = None
    while not stop.is_set():
        cfg = settings.config()
        now = datetime.now()
        full = needs_full_scan(last_full, now, state.backlog)
        try:
            run_cycle(factory, index, cfg, state, now, full_scan=full, discover=discover,
                      on_ip_change=lambda ip: save_ip(cfg.data_dir, ip),
                      verify_ip=lambda ip: ip_matches_mac(ip, cfg.camera_mac, cfg.camera_port))
            if full and state.camera_online:
                last_full = now
        except Exception:  # keep the loop alive whatever happens
            log.exception("sync cycle crashed")
        stop.wait(settings.config().poll_seconds)  # a change applies at once


def listen_addresses(cfg) -> str:
    addrs = [f"127.0.0.1:{cfg.web_port}"]
    if cfg.lan_ip:
        addrs.append(f"{cfg.lan_ip}:{cfg.web_port}")
    return " ".join(addrs)


def make_control(cfg, state: ServiceState, watchdog: bool = True) -> CameraControl:
    """Controls use their own login, to the camera's current IP, after the MAC check."""
    def open_client():
        ip = state.camera_ip or cfg.camera_ip
        if not ip_matches_mac(ip, cfg.camera_mac, cfg.camera_port):
            raise CameraError(f"device at {ip} is not the camera (MAC mismatch)")
        client = DahuaClient(cfg.sdk_dir, ip, cfg.camera_port, cfg.username, cfg.password)
        return client.__enter__()
    control = CameraControl(open_client, cfg.data_dir)
    if watchdog:
        control.start_watchdog()
    return control


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="imocam")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--wait-lock", type=float, default=0,
                    help="seconds to wait for a previous imocam to exit (restart)")
    return ap.parse_args(argv)


def shutdown(stop: threading.Event, hub, tray, server, hard_exit_after: float | None = 5.0) -> None:
    """Quit from the tray: nothing (sync, ffmpeg, web server) may keep running."""
    log.info("quitting")
    stop.set()
    for step in (hub.stop_all, tray.stop, server.close):
        try:
            step()
        except Exception:
            log.exception("shutdown step failed")
    if hard_exit_after is not None:  # whatever hangs, the process ends
        t = threading.Timer(hard_exit_after, os._exit, args=(0,))
        t.daemon = True
        t.start()


def make_server(app, cfg):
    try:
        return waitress.create_server(app, listen=listen_addresses(cfg), threads=WEB_THREADS,
                                      _quiet=True)
    except OSError as e:  # LAN IP not present (network down, IP changed)
        if not cfg.lan_ip:
            raise
        log.error("cannot listen on %s (%s): serving this PC only", cfg.lan_ip, e)
        return waitress.create_server(app, listen=listen_addresses(replace(cfg, lan_ip="")),
                                      threads=WEB_THREADS, _quiet=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cfg = load_config(Path(args.config))
    except ConfigError as e:
        print(f"imocam: {e}")
        return 2

    lock = (wait_for_instance_lock(cfg.data_dir, args.wait_lock) if args.wait_lock
            else acquire_instance_lock(cfg.data_dir))
    if lock is None:
        print(f"imocam is already running (see http://127.0.0.1:{cfg.web_port})")
        return 1
    setup_logging(cfg.data_dir, [cfg.password, cfg.web_password])
    index = ClipIndex(Path(cfg.data_dir) / "imocam.db")
    state = ServiceState(camera_ip=load_saved_ip(cfg.data_dir) or cfg.camera_ip)
    stop = threading.Event()
    settings = Settings(cfg)
    threading.Thread(target=sync_loop, args=(settings, index, state, stop), name="sync",
                     daemon=True).start()
    control = make_control(cfg, state)
    DetectionWatcher(control.recent_clips, lambda clip: detection_toast(clip, cfg.web_port),
                     lambda: settings.config().notify_on_detection).start()
    hub = RelayHub()
    app = make_app(cfg, index, state,
                   verify_ip=lambda ip: ip_matches_mac(ip, cfg.camera_mac, cfg.camera_port),
                   control=control, settings=settings, live_hub=hub)
    server = make_server(app, cfg)
    log.info("imocam on %s", " ".join(f"http://{a}" for a in listen_addresses(cfg).split()))

    tray = None

    def quit_app():
        shutdown(stop, hub, tray, server)

    def restart_app():
        log.info("restarting")
        subprocess.Popen(restart_argv(Path(args.config)), close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)
        quit_app()

    tray = Tray(f"http://127.0.0.1:{cfg.web_port}", state,
                lambda: settings.config().notify_on_detection,
                lambda on: settings.update({"notify_on_detection": on}),
                restart=restart_app, quit=quit_app)
    tray.start()
    try:
        server.run()
    except Exception:  # closing the sockets from the tray can surface here
        if not stop.is_set():
            raise
    finally:
        stop.set()
        hub.stop_all()
        tray.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
