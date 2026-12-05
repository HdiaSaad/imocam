"""Windows notification on this PC for each new detection (option in the page).

While the option is on, the camera's SD card is checked every few seconds for new
motion recordings; each new one shows a Windows notification that opens the
Enregistrements tab. Nothing leaves the house: no cloud, no phone service.
"""
from __future__ import annotations

import html
import logging
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

from .control import ControlError
from .dahua import CameraError
from .models import RemoteClip

log = logging.getLogger(__name__)
LOOKBACK = timedelta(minutes=5)
CHECK_EVERY_S = 15
# Windows only shows notifications from a registered app: use PowerShell's own ID.
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class DetectionWatcher:
    """Calls notify(clip) once for each recording that starts after the option was
    switched on (no flood of older clips when ticking the box)."""

    def __init__(self, list_recent: Callable[[datetime, datetime], list[RemoteClip]],
                 notify: Callable[[RemoteClip], None], enabled: Callable[[], bool],
                 clock: Callable[[], datetime] = datetime.now):
        self._list, self._notify, self._enabled, self._clock = list_recent, notify, enabled, clock
        self._since: datetime | None = None
        self._seen: set[str] = set()

    def tick(self) -> None:
        if not self._enabled():
            self._since = None
            self._seen.clear()
            return
        now = self._clock()
        if self._since is None:
            self._since = now
        try:
            clips = self._list(now - LOOKBACK, now)
        except (CameraError, ControlError) as e:
            log.debug("detection check skipped: %s", e)
            return
        for c in clips:
            if c.sd_path not in self._seen and c.start >= self._since:
                self._seen.add(c.sd_path)
                self._notify(c)
        self._seen &= {c.sd_path for c in clips}  # forget what left the window

    def start(self) -> None:
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:  # keep watching whatever happens
                    log.exception("detection watcher")
                time.sleep(CHECK_EVERY_S)
        threading.Thread(target=loop, name="detections", daemon=True).start()


def toast_script(title: str, body: str, url: str) -> str:
    def x(s: str) -> str:  # XML text/attribute, then a single-quoted PowerShell string
        return html.escape(s, quote=True).replace("'", "''")
    xml = (f'<toast activationType="protocol" launch="{x(url)}"><visual>'
           f'<binding template="ToastGeneric"><text>{x(title)}</text><text>{x(body)}</text>'
           f'</binding></visual></toast>')
    return ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] > $null\n"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
            "ContentType = WindowsRuntime] > $null\n"
            "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
            f"$x.LoadXml('{xml}')\n"
            "$t = [Windows.UI.Notifications.ToastNotification]::new($x)\n"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($t)\n")


def show_toast(title: str, body: str, url: str) -> None:
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                      toast_script(title, body, url)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=_NO_WINDOW)


def detection_toast(clip: RemoteClip, web_port: int) -> None:
    log.info("detection at %s: notification", clip.start.strftime("%H:%M:%S"))
    show_toast("imocam : mouvement détecté",
               f"{clip.start:%d/%m %H:%M:%S} · clique pour voir les enregistrements",
               f"http://127.0.0.1:{web_port}/#enregistrements")
