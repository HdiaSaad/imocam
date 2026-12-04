"""Run imocam: python -m imocam [--config config.toml]"""
from __future__ import annotations

import argparse
import logging
import threading
from datetime import datetime
from pathlib import Path

import waitress

from .config import ConfigError, load_config
from .dahua import DahuaClient
from .index import ClipIndex
from .logsetup import setup_logging
from .state import ServiceState
from .sync import run_cycle
from .web import make_app

log = logging.getLogger("imocam")


def sync_loop(cfg, index: ClipIndex, state: ServiceState, stop: threading.Event) -> None:
    def factory():
        return DahuaClient(cfg.sdk_dir, cfg.camera_ip, cfg.camera_port, cfg.username,
                           cfg.password)
    while not stop.is_set():
        try:
            run_cycle(factory, index, cfg, state, datetime.now())
        except Exception:  # keep the loop alive whatever happens
            log.exception("sync cycle crashed")
        stop.wait(cfg.poll_seconds)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="imocam")
    ap.add_argument("--config", default="config.toml")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(Path(args.config))
    except ConfigError as e:
        print(f"imocam: {e}")
        return 2

    setup_logging(cfg.data_dir, [cfg.password])
    index = ClipIndex(Path(cfg.data_dir) / "imocam.db")
    state = ServiceState()
    stop = threading.Event()
    threading.Thread(target=sync_loop, args=(cfg, index, state, stop), name="sync",
                     daemon=True).start()
    log.info("imocam on http://127.0.0.1:%d", cfg.web_port)
    try:
        waitress.serve(make_app(cfg, index, state), host="127.0.0.1", port=cfg.web_port,
                       threads=8, _quiet=True)
    finally:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
