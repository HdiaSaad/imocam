"""Notification-area icon: shows whether the camera is reachable and lets the owner
open imocam, switch the detection notification, restart or quit (imocam runs hidden)."""
from __future__ import annotations

import logging
import sys
import threading
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from .state import ServiceState

log = logging.getLogger(__name__)
REFRESH_S = 5
WAIT_LOCK_S = 20
ONLINE, OFFLINE = (46, 160, 67, 255), (128, 128, 128, 255)


@dataclass
class MenuEntry:
    label: str | None                      # None = separator
    action: Callable[[], None] | None = None
    checked: Callable[[], bool] | None = None
    default: bool = False                  # double-click


def icon_image(online: bool) -> Image.Image:
    """A small camera, green when the camera answers, grey otherwise."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    colour = ONLINE if online else OFFLINE
    d.rounded_rectangle((4, 18, 46, 50), radius=7, fill=colour)
    d.polygon([(46, 28), (60, 20), (60, 48), (46, 40)], fill=colour)
    d.ellipse((15, 24, 35, 44), fill=(255, 255, 255, 255))
    d.ellipse((20, 29, 30, 39), fill=colour)
    return img


def save_icon(path: Path) -> None:
    """imocam.ico for the window, the taskbar and the shortcuts."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    icon_image(True).save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])


def restart_argv(config: Path, show: bool = False) -> list[str]:
    """The same imocam, started again by this venv's windowless Python (window reopened
    when it was open)."""
    pythonw = Path(sys.prefix) / "Scripts" / "pythonw.exe"
    argv = [str(pythonw), "-m", "imocam", "--config", str(Path(config).resolve()),
            "--wait-lock", str(WAIT_LOCK_S)]
    return argv + ["--show"] if show else argv


class Tray:
    def __init__(self, url: str, state: ServiceState, notify_enabled: Callable[[], bool],
                 set_notify: Callable[[bool], None], restart: Callable[[], None],
                 quit: Callable[[], None], open_url: Callable[[str], object] = webbrowser.open):
        self._url, self._state = url, state
        self._notify_enabled, self._set_notify = notify_enabled, set_notify
        self._restart, self._quit, self._open = restart, quit, open_url
        self._icon = None
        self._stopped = threading.Event()

    def tooltip(self) -> str:
        s = self._state.snapshot()
        if s["camera_online"]:
            return f"imocam — caméra en ligne · {s['camera_ip']}"
        return "imocam — caméra injoignable"

    def items(self) -> list[MenuEntry]:
        return [
            MenuEntry("Ouvrir imocam", lambda: self._open(self._url), default=True),
            MenuEntry("Notifications de détection",
                      lambda: self._set_notify(not self._notify_enabled()),
                      checked=lambda: bool(self._notify_enabled())),
            MenuEntry(None),
            MenuEntry("Redémarrer", self._restart),
            MenuEntry("Quitter", self._quit),
        ]

    # -- the Windows icon (not unit-tested: needs a desktop session) ---------------------

    def start(self) -> None:
        threading.Thread(target=self._run, name="tray", daemon=True).start()

    def stop(self) -> None:
        self._stopped.set()
        if self._icon is not None:
            self._icon.stop()

    def _run(self) -> None:
        try:
            import pystray
        except Exception:
            log.exception("tray icon unavailable")
            return

        def wrap(action):
            def handler(icon, item):
                try:
                    action()
                except Exception:
                    log.exception("tray action failed")
            return handler

        entries = []
        for e in self.items():
            if e.label is None:
                entries.append(pystray.Menu.SEPARATOR)
            else:
                checked = (lambda item, f=e.checked: f()) if e.checked else None
                entries.append(pystray.MenuItem(e.label, wrap(e.action), checked=checked,
                                                default=e.default))
        online = self._state.snapshot()["camera_online"]
        self._icon = pystray.Icon("imocam", icon_image(online), self.tooltip(),
                                  pystray.Menu(*entries))

        def refresh(icon):
            icon.visible = True
            shown = online
            while not self._stopped.wait(REFRESH_S):
                now = self._state.snapshot()["camera_online"]
                if now != shown:
                    icon.icon, shown = icon_image(now), now
                icon.title = self.tooltip()
        try:
            self._icon.run(setup=refresh)
        except Exception:
            log.exception("tray icon stopped")
