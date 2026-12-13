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
# The camera follows what moves (IntelliTracker). Read only: the camera refuses writes from
# the local account ("Authority:check failure"), it is switched in the IMOU app.
TRACKING = "LeSmartTrack"
SPEED = 3          # 1-8; the camera coasts ~0.3 s after stop, so keep it moderate
DEADMAN_S = 1.5    # stop a move the page has not confirmed for this long
FAIL_PAUSE_S = 5.0     # after a failure, answer at once instead of logging in again
BUSY_TIMEOUT_S = 8.0   # a request waits at most this long for another command to finish
STOP_RETRY_S = 30.0    # keep retrying a failed stop this long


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


CAMERA_SETTINGS = ("human", "vehicle", "led", "fast_live", "h264")
SLOW_GOP_SECONDS = 4  # the camera's own keyframe interval (48 @ 12 fps, 60 @ 15 fps)


def _one(table):
    """Configs come as one table or as a per-channel list: channel 0 is this camera."""
    return table[0] if isinstance(table, list) else table


def _hd_videos(encode):
    """The main (HD) stream's Video settings: the recordings and the HD live."""
    for entry in _one(encode).get("MainFormat") or []:
        v = entry.get("Video") or {}
        if "Compression" in v:
            yield v


def _videos(encode):
    """Every main / extra stream's Video settings that carry FPS and GOP."""
    for fmt in ("MainFormat", "ExtraFormat"):
        for entry in _one(encode).get(fmt) or []:
            v = entry.get("Video") or {}
            if "FPS" in v and "GOP" in v:
                yield v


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
        self._pending_stop: tuple[int, float] | None = None  # (code, give-up time)
        self._down_until: float | None = None
        self._busy_timeout = BUSY_TIMEOUT_S

    # -- connection ---------------------------------------------------------------

    def _drop(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # already gone
                pass
            self._client = None

    def _call(self, fn: Callable[[object], object]):
        """Run fn(client) under the lock; on a camera error log in again once.

        Requests never pile up behind an unreachable camera: they wait at most
        BUSY_TIMEOUT_S for the lock, and for FAIL_PAUSE_S after a failure they get an
        answer at once instead of trying to log in again (the web server has a fixed thread pool).
        """
        if not self._lock.acquire(timeout=self._busy_timeout):
            raise ControlError("caméra occupée, réessaie dans un instant")
        try:
            if self._down_until is not None and self._clock() < self._down_until:
                raise ControlError("caméra injoignable, réessaie dans un instant")
            for attempt in (1, 2):
                try:
                    if self._client is None:
                        self._client = self._open()
                    result = fn(self._client)
                    self._down_until = None
                    return result
                except CameraError as e:
                    self._drop()
                    if attempt == 2:
                        log.warning("camera control failed: %s", e)
                        self._down_until = self._clock() + FAIL_PAUSE_S
                        raise ControlError("caméra injoignable, réessaie dans un instant") from e
        finally:
            self._lock.release()

    # -- lights -------------------------------------------------------------------

    def light_state(self) -> dict:
        def read(c):
            md = c.get_config("MotionDetect")
            try:
                tracking = bool(c.get_config(TRACKING).get("Enable"))
            except CameraError:  # firmware without tracking: the rest still works
                tracking = None
            return {"on": light_is_on(c.get_config("LightingScheme"), c.get_config("Lighting_V2")),
                    "detection": bool(md["EventHandler"]["LightingLink"].get("Enable")),
                    "tracking": tracking}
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
                scheme, lighting = c.get_config("LightingScheme"), c.get_config("Lighting_V2")
                if not light_is_on(scheme, lighting):
                    return  # already off: never touch a setting the owner chose elsewhere
                scheme = [{**s, "LightingMode": FALLBACK_SCHEME} for s in scheme]
                for l in _whites(lighting):
                    l["Mode"] = FALLBACK_WHITE
            c.set_config("LightingScheme", scheme)
            c.set_config("Lighting_V2", lighting)
            self._restore_file.unlink(missing_ok=True)
            log.info("floodlight off (previous lighting restored)")
        self._call(off)

    # -- moves --------------------------------------------------------------------

    def move(self, direction: str | None, confirm: bool = False) -> None:
        """Start a move, or stop it with None. While the button is held the page sends
        confirmations (confirm=True) every 500 ms; a confirmation only extends the move
        in progress and never starts one (it may arrive late, after the release). Without
        confirmations the watchdog stops the camera. The latest viewer wins."""
        if direction is not None and direction not in DIRECTIONS:
            raise ValueError(f"unknown direction {direction!r}")
        if not self._lock.acquire(timeout=self._busy_timeout):
            raise ControlError("caméra occupée, réessaie dans un instant")
        try:
            if direction == self._moving or confirm:
                if direction == self._moving:
                    self._confirmed = self._clock()
                return
            if direction is None and self._moving is None and self._pending_stop:
                self._retry_pending_stop()
                return
            self._stop_locked()
            if direction is None:
                return
            code = DIRECTIONS[direction]
            self._call(lambda c: c.ptz(code, SPEED, False))
            self._pending_stop = None  # the new move replaces whatever was still going
            self._moving, self._confirmed = direction, self._clock()
        finally:
            self._lock.release()

    def _stop_locked(self) -> None:
        if self._moving is None:
            return
        code = DIRECTIONS[self._moving]
        self._moving = None
        try:
            self._call(lambda c: c.ptz(code, SPEED, True))
        except ControlError:
            # the camera may still be turning: the watchdog keeps retrying the stop
            self._pending_stop = (code, self._clock() + STOP_RETRY_S)
            raise

    def _retry_pending_stop(self) -> None:
        code, give_up = self._pending_stop
        if self._clock() > give_up:
            log.warning("could not stop the camera for %.0f s, giving up", STOP_RETRY_S)
            self._pending_stop = None
            return
        try:
            self._call(lambda c: c.ptz(code, SPEED, True))
        except ControlError:
            return
        log.info("pending stop delivered")
        self._pending_stop = None

    def watchdog_tick(self) -> None:
        with self._lock:
            if self._moving and self._clock() - self._confirmed >= DEADMAN_S:
                log.info("move not confirmed by the page: stopping the camera")
                try:
                    self._stop_locked()
                except ControlError:
                    pass
            elif self._moving is None and self._pending_stop:
                self._retry_pending_stop()

    def start_watchdog(self) -> None:
        def loop():
            while True:
                time.sleep(0.25)
                try:
                    self.watchdog_tick()
                except Exception:  # keep the watchdog alive whatever happens
                    log.exception("watchdog")
        threading.Thread(target=loop, name="ptz-watchdog", daemon=True).start()

    def recent_clips(self, start, end) -> list:
        """Recordings listed on the SD card between start and end (read only)."""
        return self._call(lambda c: c.query(start, end))

    def sd_card(self) -> dict:
        """Size and health of the camera's SD card (read only)."""
        def read(c):
            cards = c.query_info("storage.getDeviceAllInfo").get("info") or []
            parts = [p for card in cards for p in card.get("Detail") or []]
            if not parts:
                return {"present": False, "ok": False, "total": 0, "used": 0}
            ok = all(card.get("State") == "Success" for card in cards) and                 not any(p.get("IsError") for p in parts)
            return {"present": True, "ok": ok,
                    "total": sum(int(p.get("TotalBytes", 0)) for p in parts),
                    "used": sum(int(p.get("UsedBytes", 0)) for p in parts)}
        return self._call(read)

    # -- camera settings panel (Paramètres) ------------------------------------------

    def camera_settings(self) -> dict:
        """What the camera has now: human / vehicle detection, status LED, fast live start,
        HD in H.264."""
        def read(c):
            encode = c.get_config("Encode")
            smart = _one(c.get_config("SmartMotionDetect"))
            return {"human": bool(smart["ObjectTypes"].get("Human")),
                    "vehicle": bool(smart["ObjectTypes"].get("Vehicle")),
                    "led": bool(_one(c.get_config("LightGlobal")).get("Enable")),
                    "fast_live": all(v["GOP"] <= v["FPS"] for v in _videos(encode)),
                    "h264": all(v["Compression"] == "H.264" for v in _hd_videos(encode))}
        return self._call(read)

    def set_camera_setting(self, key: str, value: bool) -> None:
        """Only on the owner's request; every other key of the config is kept."""
        if key not in CAMERA_SETTINGS:
            raise ValueError(f"unknown camera setting {key!r}")
        value = bool(value)

        def write(c):
            if key in ("human", "vehicle"):
                table = c.get_config("SmartMotionDetect")
                smart = _one(table)
                smart["ObjectTypes"]["Human" if key == "human" else "Vehicle"] = value
                smart["Enable"] = bool(smart["ObjectTypes"].get("Human")
                                       or smart["ObjectTypes"].get("Vehicle"))
                c.set_config("SmartMotionDetect", table)
            elif key == "led":
                table = c.get_config("LightGlobal")
                _one(table)["Enable"] = value
                c.set_config("LightGlobal", table)
            elif key == "h264":  # HD in H.264 (readable everywhere), same bitrate, or back to H.265
                table = c.get_config("Encode")
                for v in _hd_videos(table):
                    v["Compression"] = "H.264" if value else "H.265"
                c.set_config("Encode", table)
            else:  # fast_live: a keyframe every second instead of every 4 s
                table = c.get_config("Encode")
                for v in _videos(table):
                    v["GOP"] = v["FPS"] * (1 if value else SLOW_GOP_SECONDS)
                c.set_config("Encode", table)
            log.info("camera setting %s -> %s", key, value)
        self._call(write)

    def set_detection_light(self, enabled: bool) -> None:
        def toggle(c):
            md = c.get_config("MotionDetect")
            md["EventHandler"]["LightingLink"]["Enable"] = bool(enabled)
            c.set_config("MotionDetect", md)
            log.info("light on detection %s", "enabled" if enabled else "disabled")
        self._call(toggle)
