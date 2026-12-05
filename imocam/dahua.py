"""Client for the camera through Dahua's dhnetsdk.dll (port 37777).

SD card (read only): QueryRecordFile, DownloadByRecordFile, GetDownloadPos, StopDownload.
Controls: DHPTZControlEx2 (moves), GetNewDevConfig / QueryNewSystemInfo (read) and
SetNewDevConfig, which imocam only uses for LightingScheme, Lighting_V2 and
MotionDetect's LightingLink.Enable (see control.py).
"""
from __future__ import annotations

import ctypes as C
import json
import logging
import os
import threading
import time
from ctypes import wintypes as W
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

from .models import RemoteClip

log = logging.getLogger(__name__)
LLONG = C.c_longlong

# SDK error codes meaning "the query found nothing" (not a failure).
NO_RECORD_ERRORS = {0, 0x8000000D}


class CameraError(Exception):
    pass


class NET_TIME(C.Structure):
    _fields_ = [("dwYear", W.DWORD), ("dwMonth", W.DWORD), ("dwDay", W.DWORD),
                ("dwHour", W.DWORD), ("dwMinute", W.DWORD), ("dwSecond", W.DWORD)]


class NET_RECORDFILE_INFO(C.Structure):
    _fields_ = [("ch", C.c_uint), ("filename", C.c_char * 124), ("framenum", C.c_uint),
                ("size", C.c_uint), ("starttime", NET_TIME), ("endtime", NET_TIME),
                ("driveno", C.c_uint), ("startcluster", C.c_uint),
                ("nRecordFileType", C.c_ubyte), ("bImportantRecID", C.c_ubyte),
                ("bHint", C.c_ubyte), ("bRecType", C.c_ubyte)]


def net_time(dt: datetime) -> NET_TIME:
    return NET_TIME(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)


def from_net_time(t: NET_TIME) -> datetime:
    return datetime(t.dwYear, t.dwMonth, t.dwDay, t.dwHour, t.dwMinute, t.dwSecond)


def record_to_clip(r: NET_RECORDFILE_INFO) -> RemoteClip:
    return RemoteClip(sd_path=r.filename.decode("utf-8", errors="replace"),
                      start=from_net_time(r.starttime), end=from_net_time(r.endtime),
                      size_kb=int(r.size), rec_type=int(r.nRecordFileType))


def parse_reply(text: str) -> dict:
    """`params` of a camera JSON reply {"result": true, "params": ...}."""
    try:
        j = json.loads(text)
    except ValueError as e:
        raise CameraError(f"bad camera reply: {text[:80]!r}") from e
    if not isinstance(j, dict) or not j.get("result"):
        raise CameraError(f"camera refused: {str(j.get('error') if isinstance(j, dict) else j)[:120]}")
    return j.get("params") or {}


def download_timeout(clip: RemoteClip) -> float:
    """The camera sends at real-time speed: allow twice the clip length plus a margin."""
    return max(120.0, 2 * (clip.end - clip.start).total_seconds() + 60)


def wait_for_download(get_pos: Callable[[], tuple[bool, int, int]], timeout_s: float, *,
                      stall_s: float = 30, poll_s: float = 0.5,
                      clock: Callable[[], float] = time.monotonic,
                      sleep: Callable[[float], None] = time.sleep) -> None:
    """Poll (ok, total_kb, got_kb) until complete. Raises CameraError if the SDK reports an
    error, if no progress is made for stall_s seconds, or after timeout_s overall."""
    start = last_change = clock()
    last_got = -1
    while True:
        ok, total, got = get_pos()
        if not ok:
            raise CameraError("download failed (SDK lost the transfer)")
        if total > 0 and got >= total:
            return
        now = clock()
        if got != last_got:
            last_got, last_change = got, now
        elif now - last_change >= stall_s:
            raise CameraError(f"download stalled at {got}/{total} KB")
        if now - start >= timeout_s:
            raise CameraError(f"download timed out at {got}/{total} KB")
        sleep(poll_s)


def split_query(fetch: Callable[[datetime, datetime], list[RemoteClip]], start: datetime,
                end: datetime, capacity: int,
                min_span: timedelta = timedelta(minutes=1)) -> list[RemoteClip]:
    """fetch() returns at most `capacity` results; a full answer may be truncated, so the
    window is halved until every part fits."""
    clips = fetch(start, end)
    if len(clips) < capacity or end - start <= min_span:
        if len(clips) >= capacity:
            log.warning("record query %s..%s may be truncated", start, end)
        return clips
    mid = start + (end - start) / 2
    mid = mid.replace(microsecond=0)
    merged = {c.sd_path: c for c in split_query(fetch, start, mid, capacity, min_span)}
    merged.update({c.sd_path: c for c in split_query(fetch, mid + timedelta(seconds=1), end,
                                                       capacity, min_span)})
    return list(merged.values())


class CameraClient(Protocol):
    def query(self, start: datetime, end: datetime) -> list[RemoteClip]: ...
    def download(self, clip: RemoteClip, dest: Path, timeout_s: float | None = None) -> None: ...


_DISCONNECT_CB = C.WINFUNCTYPE(None, LLONG, C.c_char_p, C.c_long, C.c_longlong)
_sdk = None
_sdk_lock = threading.Lock()
_on_disconnect = _DISCONNECT_CB(lambda *a: log.info("camera connection dropped"))


def _load_sdk(sdk_dir: Path):
    """Load dhnetsdk.dll from sdk_dir and CLIENT_Init it once per process."""
    global _sdk
    with _sdk_lock:
        if _sdk is not None:
            return _sdk
        dll = Path(sdk_dir) / "dhnetsdk.dll"
        if not dll.exists():
            raise CameraError(f"{dll} not found - run scripts/setup_sdk.ps1")
        os.add_dll_directory(str(Path(sdk_dir).resolve()))
        sdk = C.WinDLL(str(dll.resolve()))
        sdk.CLIENT_Init.argtypes = [_DISCONNECT_CB, C.c_longlong]
        sdk.CLIENT_LoginEx2.restype = LLONG
        sdk.CLIENT_LoginEx2.argtypes = [C.c_char_p, W.WORD, C.c_char_p, C.c_char_p, C.c_int,
                                        C.c_void_p, C.c_void_p, C.POINTER(C.c_int)]
        sdk.CLIENT_Logout.argtypes = [LLONG]
        sdk.CLIENT_GetLastError.restype = W.DWORD
        sdk.CLIENT_QueryRecordFile.argtypes = [
            LLONG, C.c_int, C.c_int, C.POINTER(NET_TIME), C.POINTER(NET_TIME), C.c_char_p,
            C.c_void_p, C.c_int, C.POINTER(C.c_int), C.c_int, C.c_int]
        sdk.CLIENT_DownloadByRecordFile.restype = LLONG
        sdk.CLIENT_DownloadByRecordFile.argtypes = [
            LLONG, C.POINTER(NET_RECORDFILE_INFO), C.c_char_p, C.c_void_p, C.c_longlong]
        sdk.CLIENT_GetDownloadPos.argtypes = [LLONG, C.POINTER(C.c_int), C.POINTER(C.c_int)]
        sdk.CLIENT_StopDownload.argtypes = [LLONG]
        cfg_args = [LLONG, C.c_char_p, C.c_int, C.c_char_p, C.c_uint, C.POINTER(C.c_int), C.c_int]
        sdk.CLIENT_GetNewDevConfig.argtypes = cfg_args
        sdk.CLIENT_QueryNewSystemInfo.argtypes = cfg_args
        sdk.CLIENT_SetNewDevConfig.argtypes = [LLONG, C.c_char_p, C.c_int, C.c_char_p, C.c_uint,
                                               C.POINTER(C.c_int), C.POINTER(C.c_int), C.c_int]
        sdk.CLIENT_DHPTZControlEx2.argtypes = [LLONG, C.c_int, C.c_uint, C.c_long, C.c_long,
                                               C.c_long, C.c_int, C.c_void_p]
        if not sdk.CLIENT_Init(_on_disconnect, 0):
            raise CameraError("CLIENT_Init failed")
        _sdk = sdk
        return sdk


class DahuaClient:
    """Context manager: logs in on enter, logs out on exit."""

    QUERY_CAPACITY = 1000

    def __init__(self, sdk_dir: Path, ip: str, port: int, username: str, password: str):
        self.sdk_dir, self.ip, self.port = Path(sdk_dir), ip, port
        self._user, self._pw = username, password
        self._login = 0
        self._records: dict[str, NET_RECORDFILE_INFO] = {}
        self.serial = ""

    def __enter__(self) -> "DahuaClient":
        sdk = _load_sdk(self.sdk_dir)
        info = C.create_string_buffer(1024)
        err = C.c_int(0)
        self._login = sdk.CLIENT_LoginEx2(self.ip.encode(), self.port, self._user.encode(),
                                          self._pw.encode(), 0, None, info, C.byref(err))
        if not self._login:
            raise CameraError(f"login to {self.ip}:{self.port} failed "
                              f"(err={err.value}, sdk=0x{sdk.CLIENT_GetLastError():x})")
        self.serial = info.raw[:48].split(b"\0")[0].decode(errors="replace")
        return self

    def __exit__(self, *exc) -> None:
        if self._login:
            _sdk.CLIENT_Logout(self._login)
            self._login = 0

    def query(self, start: datetime, end: datetime) -> list[RemoteClip]:
        clips = split_query(self._query_once, start, end, self.QUERY_CAPACITY)
        return sorted(clips, key=lambda c: c.start)

    def _query_once(self, start: datetime, end: datetime) -> list[RemoteClip]:
        arr = (NET_RECORDFILE_INFO * self.QUERY_CAPACITY)()
        n = C.c_int(0)
        a, b = net_time(start), net_time(end)
        ok = _sdk.CLIENT_QueryRecordFile(self._login, 0, 0, C.byref(a), C.byref(b), None, arr,
                                         C.sizeof(arr), C.byref(n), 10000, 0)
        if not ok:
            code = _sdk.CLIENT_GetLastError()
            if n.value == 0 and code in NO_RECORD_ERRORS:
                return []
            raise CameraError(f"record query failed (sdk=0x{code:x})")
        records = [arr[i] for i in range(n.value)]
        clips = []
        for r in records:
            c = record_to_clip(r)
            kept = NET_RECORDFILE_INFO()
            C.memmove(C.byref(kept), C.byref(r), C.sizeof(r))
            self._records[c.sd_path] = kept
            clips.append(c)
        return clips

    def close(self) -> None:
        self.__exit__(None, None, None)

    def ptz(self, command: int, speed: int, stop: bool) -> None:
        if not _sdk.CLIENT_DHPTZControlEx2(self._login, 0, command, 0, speed, 0,
                                           1 if stop else 0, None):
            raise CameraError(f"ptz command failed (sdk=0x{_sdk.CLIENT_GetLastError():x})")

    def _json_call(self, fn, name: str) -> dict:
        buf = C.create_string_buffer(512 * 1024)
        err = C.c_int(0)
        if not fn(self._login, name.encode(), 0, buf, len(buf), C.byref(err), 5000):
            raise CameraError(f"{name}: read failed (sdk=0x{_sdk.CLIENT_GetLastError():x})")
        return parse_reply(buf.value.decode("utf-8", errors="replace"))

    def get_config(self, name: str):
        return self._json_call(_sdk.CLIENT_GetNewDevConfig, name)["table"]

    def query_info(self, method: str) -> dict:
        return self._json_call(_sdk.CLIENT_QueryNewSystemInfo, method)

    def set_config(self, name: str, table) -> None:
        data = json.dumps(table).encode()
        err, restart = C.c_int(0), C.c_int(0)
        if not _sdk.CLIENT_SetNewDevConfig(self._login, name.encode(), 0, data, len(data),
                                           C.byref(err), C.byref(restart), 5000):
            raise CameraError(f"{name}: write failed (sdk=0x{_sdk.CLIENT_GetLastError():x})")

    def download(self, clip: RemoteClip, dest: Path, timeout_s: float | None = None) -> None:
        rec = self._records.get(clip.sd_path)
        if rec is None:
            raise CameraError(f"clip not from a query on this session: {clip.sd_path}")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = _sdk.CLIENT_DownloadByRecordFile(self._login, C.byref(rec),
                                             str(dest).encode("mbcs"), None, 0)
        if not h:
            raise CameraError(f"download start failed (sdk=0x{_sdk.CLIENT_GetLastError():x})")
        total, got = C.c_int(0), C.c_int(0)

        def pos() -> tuple[bool, int, int]:
            ok = _sdk.CLIENT_GetDownloadPos(h, C.byref(total), C.byref(got))
            return bool(ok), total.value, got.value
        try:
            wait_for_download(pos, timeout_s or download_timeout(clip))
        except CameraError:
            dest.unlink(missing_ok=True)
            raise
        finally:
            _sdk.CLIENT_StopDownload(h)
        if not dest.exists() or dest.stat().st_size == 0:
            dest.unlink(missing_ok=True)
            raise CameraError("download produced an empty file")
