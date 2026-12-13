"""Run imocam: python -m imocam [--config config.toml]"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import waitress

from .config import ConfigError, load_config
from .control import CameraControl
from .dahua import CameraError, DahuaClient
from .discover import find_camera, ip_matches_mac, load_saved_ip, save_ip
from .index import ClipIndex
from .instance import acquire_instance_lock, wait_for_instance_lock
from .lan import LanListener
from .live import RelayHub
from .logsetup import setup_logging
from .notify import DetectionWatcher, detection_toast
from .settings import Settings
from .state import ServiceState
from .sync import run_cycle
from .tray import Tray, restart_argv, save_icon
from .web import make_app
from .window import AppWindow, request_show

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
    """This PC only: the LAN socket follows the lan_access switch (LanListener)."""
    return f"127.0.0.1:{cfg.web_port}"


def _message_box(text: str) -> None:
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "imocam", 0x40)  # MB_ICONINFORMATION


def tell(text: str) -> None:
    """To the console, or in a message box when started without one (shortcut, pythonw)."""
    if sys.stdout is not None:
        print(text)
        return
    try:
        _message_box(text)
    except Exception:
        log.warning(text)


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
    ap.add_argument("--show", action="store_true", help="open the imocam window")
    return ap.parse_args(argv)


def shutdown(stop: threading.Event, hub, tray, server, hard_exit_after: float | None = 5.0,
             extra=()) -> None:
    """Quit from the tray: nothing (sync, ffmpeg, web servers, window) may keep running."""
    log.info("quitting")
    stop.set()
    for step in (hub.stop_all, tray.stop, server.close, *extra):
        try:
            step()
        except Exception:
            log.exception("shutdown step failed")
    if hard_exit_after is not None:  # whatever hangs, the process ends
        t = threading.Timer(hard_exit_after, os._exit, args=(0,))
        t.daemon = True
        t.start()


def make_server(app, cfg):
    return waitress.create_server(app, listen=listen_addresses(cfg), threads=WEB_THREADS)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cfg = load_config(Path(args.config))
    except ConfigError as e:
        tell(f"imocam: {e}")
        return 2

    lock = (wait_for_instance_lock(cfg.data_dir, args.wait_lock) if args.wait_lock
            else acquire_instance_lock(cfg.data_dir))
    if lock is None:  # already running: bring its window up (shortcut, second start)
        if request_show(cfg.web_port):
            return 0
        tell("imocam est déjà lancé mais ne répond pas. Utilise « Redémarrer » dans "
             "l'icône imocam près de l'horloge, ou attends quelques secondes et réessaie.")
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
    url = f"http://127.0.0.1:{cfg.web_port}/"
    data = Path(cfg.data_dir)
    if not (data / "imocam.ico").exists():
        try:
            save_icon(data / "imocam.ico")
        except OSError:
            log.exception("imocam.ico not written")
    window = AppWindow(url, data / "window.json", icon=data / "imocam.ico")
    window_ok = window.available()

    def open_ui(_url: str = url) -> None:
        """Tray, shortcut and second launch: the window, or the browser without one."""
        if window_ok:
            window.show()
        else:
            webbrowser.open(url)

    app = make_app(cfg, index, state,
                   verify_ip=lambda ip: ip_matches_mac(ip, cfg.camera_mac, cfg.camera_port),
                   control=control, settings=settings, live_hub=hub, show_window=open_ui)
    server = make_server(app, cfg)
    lan = LanListener(app, cfg, threads=WEB_THREADS)
    lan.apply(settings.config().lan_access)
    settings.on_change(lambda ch: lan.apply(ch["lan_access"]) if "lan_access" in ch else None)
    threading.Thread(target=lan.keep_applied, args=(lambda: settings.config().lan_access, stop),
                     name="lan-check", daemon=True).start()
    log.info("imocam on %s", url)

    tray = None

    def quit_app():
        shutdown(stop, hub, tray, server, extra=(lan.close, window.destroy))

    def restart_app():
        log.info("restarting")
        subprocess.Popen(restart_argv(Path(args.config), show=window.visible), close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)
        quit_app()

    def serve():
        try:
            server.run()
        except Exception:  # closing the sockets from the tray can surface here
            if not stop.is_set():
                log.exception("web server stopped")
                quit_app()

    tray = Tray(url, state,
                lambda: settings.config().notify_on_detection,
                lambda on: settings.update({"notify_on_detection": on}),
                restart=restart_app, quit=quit_app, open_url=open_ui)
    tray.start()
    threading.Thread(target=serve, name="web", daemon=True).start()
    try:
        if window_ok:
            try:  # pywebview needs the main thread
                window.run(show_at_start=args.show, storage_dir=data / "webview")
            except Exception:
                log.exception("window failed: imocam opens in the browser instead")
            if not stop.is_set():
                window_ok = False
                if args.show:
                    webbrowser.open(url)
        elif args.show:
            webbrowser.open(url)
        stop.wait()
    finally:
        stop.set()
        hub.stop_all()
        tray.stop()
        lan.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
