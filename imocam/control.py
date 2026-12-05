"""Camera controls for the live tab: floodlight, detection light and moves.

Floodlight on the IPC-S41F (verified on the camera, see the 2026-12-05 spec): in the
default lighting scheme (AIMode) the white light ignores manual settings, so "on" means
LightingScheme -> WhiteMode plus WhiteLight Mode -> Manual. "Off" writes back exactly what
was there before, saved on disk so a restart of imocam does not lose it.
"""
from __future__ import annotations

import copy
import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable

from .dahua import CameraError

log = logging.getLogger(__name__)

ON_SCHEME = "WhiteMode"
FALLBACK_SCHEME = "AIMode"   # the camera's settings before imocam touched them
FALLBACK_WHITE = "Auto"
DIRECTIONS = {"up": 0, "down": 1, "left": 2, "right": 3}
SPEED = 3          # 1-8; the camera coasts ~0.3 s after stop, so keep it moderate
DEADMAN_S = 1.5    # stop a move the page has not confirmed for this long


class ControlError(Exception):
    """A control command could not reach the camera (message shown to the owner)."""


def _whites(lighting: list):
    return (l for profile in lighting for l in profile if l.get("LightType") == "WhiteLight")


def light_is_on(scheme: list, lighting: list) -> bool:
    return (bool(scheme) and all(s.get("LightingMode") == ON_SCHEME for s in scheme)
            and all(l.get("Mode") == "Manual" for l in _whites(lighting)))


def light_on_tables(scheme: list, lighting: list) -> tuple[list, list]:
    scheme = [{**s, "LightingMode": ON_SCHEME} for s in scheme]
    lighting = copy.deepcopy(lighting)
    for l in _whites(lighting):
        l["Mode"] = "Manual"
    return scheme, lighting


class CameraControl:
    def __init__(self, open_client: Callable[[], object], data_dir: Path,
                 clock: Callable[[], float] = time.monotonic):
        self._open = open_client
        self._client = None
        self._lock = threading.RLock()
        self._clock = clock
        self._restore_file = Path(data_dir) / "run" / "light_restore.json"
        self._moving: str | None = None
        self._confirmed = 0.0

    # -- connection ---------------------------------------------------------------

    def _drop(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # already gone
                pass
            self._client = None

    def _call(self, fn: Callable[[object], object]):
        """Run fn(client) under the lock; on a camera error log in again once."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._client is None:
                        self._client = self._open()
                    return fn(self._client)
                except CameraError as e:
                    self._drop()
                    if attempt == 2:
                        log.warning("camera control failed: %s", e)
                        raise ControlError("caméra injoignable, réessaie dans un instant") from e

    # -- lights -------------------------------------------------------------------

    def light_state(self) -> dict:
        def read(c):
            md = c.get_config("MotionDetect")
            return {"on": light_is_on(c.get_config("LightingScheme"), c.get_config("Lighting_V2")),
                    "detection": bool(md["EventHandler"]["LightingLink"].get("Enable"))}
        return self._call(read)

    def light_on(self) -> None:
        def on(c):
            scheme, lighting = c.get_config("LightingScheme"), c.get_config("Lighting_V2")
            if light_is_on(scheme, lighting):
                return
            if not self._restore_file.exists():
                self._restore_file.parent.mkdir(parents=True, exist_ok=True)
                self._restore_file.write_text(
                    json.dumps({"LightingScheme": scheme, "Lighting_V2": lighting}), encoding="utf-8")
            new_scheme, new_lighting = light_on_tables(scheme, lighting)
            c.set_config("Lighting_V2", new_lighting)
            c.set_config("LightingScheme", new_scheme)
            log.info("floodlight on")
        self._call(on)

    def light_off(self) -> None:
        def off(c):
            try:
                saved = json.loads(self._restore_file.read_text(encoding="utf-8"))
                scheme, lighting = saved["LightingScheme"], saved["Lighting_V2"]
            except (OSError, ValueError, KeyError):
                scheme = [{**s, "LightingMode": FALLBACK_SCHEME}
                          for s in c.get_config("LightingScheme")]
                lighting = c.get_config("Lighting_V2")
                for l in _whites(lighting):
                    l["Mode"] = FALLBACK_WHITE
            c.set_config("LightingScheme", scheme)
            c.set_config("Lighting_V2", lighting)
            self._restore_file.unlink(missing_ok=True)
            log.info("floodlight off (previous lighting restored)")
        self._call(off)

    # -- moves --------------------------------------------------------------------

    def move(self, direction: str | None) -> None:
        """Start (or confirm) a move; None stops. The page confirms every 500 ms while
        the button is held; without confirmation the watchdog stops the camera."""
        if direction is not None and direction not in DIRECTIONS:
            raise ValueError(f"unknown direction {direction!r}")
        with self._lock:
            if direction == self._moving:
                self._confirmed = self._clock()
                return
            self._stop_locked()
            if direction is None:
                return
            code = DIRECTIONS[direction]
            self._call(lambda c: c.ptz(code, SPEED, False))
            self._moving, self._confirmed = direction, self._clock()

    def _stop_locked(self) -> None:
        if self._moving is None:
            return
        code = DIRECTIONS[self._moving]
        self._moving = None  # even if the stop fails: the next tick must not retry forever
        self._call(lambda c: c.ptz(code, SPEED, True))

    def watchdog_tick(self) -> None:
        with self._lock:
            if self._moving and self._clock() - self._confirmed >= DEADMAN_S:
                log.info("move not confirmed by the page: stopping the camera")
                try:
                    self._stop_locked()
                except ControlError:
                    pass

    def start_watchdog(self) -> None:
        def loop():
            while True:
                time.sleep(0.25)
                try:
                    self.watchdog_tick()
                except Exception:  # keep the watchdog alive whatever happens
                    log.exception("watchdog")
        threading.Thread(target=loop, name="ptz-watchdog", daemon=True).start()

    def set_detection_light(self, enabled: bool) -> None:
        def toggle(c):
            md = c.get_config("MotionDetect")
            md["EventHandler"]["LightingLink"]["Enable"] = bool(enabled)
            c.set_config("MotionDetect", md)
            log.info("light on detection %s", "enabled" if enabled else "disabled")
        self._call(toggle)
