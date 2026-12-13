"""The LAN socket, opened and closed by the "Accès depuis les autres appareils" switch.

127.0.0.1 is always served by the main server; this one adds <lan_ip>:<web_port> while
the switch is on. The web app itself refuses LAN requests while it is off, so viewers
already connected are cut as well.
"""
from __future__ import annotations

import logging
import threading

import waitress

from .config import Config

log = logging.getLogger(__name__)


class LanListener:
    def __init__(self, app, cfg: Config, create=waitress.create_server, threads: int = 32):
        self._app, self._cfg, self._create, self._threads = app, cfg, create, threads
        self._server = None
        self._lock = threading.Lock()

    @property
    def listening(self) -> bool:
        return self._server is not None

    def apply(self, on: bool) -> None:
        with self._lock:
            if on and self._server is None and self._cfg.lan_ip:
                address = f"{self._cfg.lan_ip}:{self._cfg.web_port}"
                try:
                    server = self._create(self._app, listen=address, threads=self._threads)
                except OSError as e:  # LAN IP not on this PC (network down, IP changed)
                    log.error("cannot listen on %s (%s): this PC only for now", address, e)
                    return
                self._server = server
                threading.Thread(target=self._run, args=(server,), name="lan-web",
                                 daemon=True).start()
                log.info("LAN access on: http://%s", address)
            elif not on and self._server is not None:
                server, self._server = self._server, None
                _shut_down(server)
                log.info("LAN access off")

    def keep_applied(self, wanted, stop: threading.Event, every: float = 30) -> None:
        """Retry while the switch is on and nothing listens (logon before Wi-Fi, sleep,
        new DHCP lease). Runs until stop is set."""
        while not stop.wait(every):
            try:
                self.apply(wanted())
            except Exception:
                log.exception("LAN listener check failed")

    def close(self) -> None:
        self.apply(False)

    @staticmethod
    def _run(server) -> None:
        try:
            server.run()
        except Exception:  # closing the socket from another thread can surface here
            log.debug("LAN server stopped", exc_info=True)


def _shut_down(server) -> None:
    """Close the LAN server and every connection it holds now (a live stream or a download
    in progress included), then free its worker threads."""
    trigger = getattr(server, "trigger", None)
    if trigger is None:  # not a waitress server (tests)
        server.close()
        return

    def cut():  # runs in the server's own loop thread: no race with its sockets
        for channel in list(server._map.values()):
            if channel is not trigger and channel is not server:
                try:
                    channel.close()
                except Exception:
                    pass
        server.close()  # listening socket and trigger: the loop has nothing left and ends

    try:
        trigger.pull_trigger(cut)
    except Exception:
        server.close()
    threading.Thread(target=server.task_dispatcher.shutdown, kwargs={"timeout": 5},
                     name="lan-web-stop", daemon=True).start()
