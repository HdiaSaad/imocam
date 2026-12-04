"""Copy new motion clips from the camera's SD card to the PC."""
from __future__ import annotations

import logging
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .config import Config
from .dahua import CameraClient, CameraError
from .index import ClipIndex
from .media import MediaError, remux, thumbnail
from .models import LocalClip, RemoteClip
from .retention import disk_ok, enforce_cap
from .state import ServiceState

log = logging.getLogger(__name__)

GB = 1024 ** 3


@dataclass
class SyncResult:
    downloaded: int
    error: str | None
    backlog: int = 0  # missing clips left for later cycles


def query_days(window_start: datetime, now: datetime) -> list[tuple[datetime, datetime]]:
    windows = []
    day = window_start.date()
    last = (now + timedelta(days=1)).date()
    while day <= last:
        lo = window_start if day == window_start.date() else datetime.combine(day, datetime.min.time())
        windows.append((lo, datetime.combine(day, datetime.min.time()).replace(hour=23, minute=59, second=59)))
        day += timedelta(days=1)
    return windows


def select_new(remote: list[RemoteClip], index: ClipIndex, now: datetime,
               settle: timedelta = timedelta(seconds=30)) -> list[RemoteClip]:
    ordered = sorted(remote, key=lambda c: c.start)
    if ordered and now - ordered[-1].end < settle:
        ordered = ordered[:-1]  # probably still being written
    return [c for c in ordered if not index.known(c.sd_path)]


def local_paths(clip: RemoteClip) -> tuple[str, str]:
    stem = f"clips/{clip.start:%Y-%m-%d}/{clip.start:%H.%M.%S}-{clip.end:%H.%M.%S}"
    return f"{stem}.mp4", f"{stem}.jpg"


def _fetch(client: CameraClient, clip: RemoteClip, data_dir: Path, ffmpeg: Path) -> LocalClip:
    mp4_rel, jpg_rel = local_paths(clip)
    mp4, jpg = data_dir / mp4_rel, data_dir / jpg_rel
    tmp = data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    dav = tmp / "download.dav"
    try:
        client.download(clip, dav)
        remux(dav, mp4, ffmpeg)
        thumbnail(mp4, jpg, ffmpeg)
    except BaseException:
        mp4.unlink(missing_ok=True)
        jpg.unlink(missing_ok=True)
        raise
    finally:
        dav.unlink(missing_ok=True)
    return LocalClip(sd_path=clip.sd_path, start=clip.start, end=clip.end,
                     size_bytes=mp4.stat().st_size + jpg.stat().st_size,
                     mp4_rel=mp4_rel, jpg_rel=jpg_rel)


def _systemic(e: Exception) -> bool:
    """Errors that would hit every clip (disk full, ffmpeg not runnable)."""
    if isinstance(e, MediaError):
        return isinstance(e.__cause__, OSError)
    return isinstance(e, OSError)


def _count_failure(index: ClipIndex, clip: RemoteClip, max_failures: int, err: str) -> None:
    count = index.record_failure(clip.sd_path)
    log.warning("clip %s failed (%d/%d): %s", clip.sd_path, count, max_failures, err)
    if count >= max_failures:
        index.add(LocalClip(sd_path=clip.sd_path, start=clip.start, end=clip.end,
                            size_bytes=0, mp4_rel="", jpg_rel="", status="failed"))


def sync_once(client: CameraClient, index: ClipIndex, data_dir: Path, ffmpeg: Path,
              now: datetime, backfill_days: int, *, full_scan: bool = False,
              max_per_cycle: int = 20, cap_bytes: int | None = None,
              max_failures: int = 3) -> SyncResult:
    """Copy missing clips, newest first, at most max_per_cycle download attempts per call.

    The camera sends clips at real-time speed (~1 min per 1-min clip), so each call is
    bounded and always starts with the newest clips; older ones are caught up over later
    cycles (the caller re-runs full scans while backlog > 0). Quick scans cover today and
    yesterday; full scans cover backfill_days.

    A failure only counts against a clip once it is shown to be clip-specific (a later
    download in the same cycle succeeds, or it is the last attempt). Two failures in a row,
    a disk error or a missing ffmpeg stop the cycle without counting anything, so a camera
    drop or a broken setup never marks the backlog as failed.
    """
    data_dir = Path(data_dir)
    if not Path(ffmpeg).exists():
        return SyncResult(0, f"ffmpeg not found: {ffmpeg}")
    if full_scan:
        scan_start = now - timedelta(days=backfill_days)
    else:
        scan_start = datetime.combine((now - timedelta(days=1)).date(), datetime.min.time())

    remote: dict[str, RemoteClip] = {}
    try:
        for lo, hi in query_days(scan_start, now):
            for c in client.query(lo, hi):
                remote[c.sd_path] = c
    except CameraError as e:
        return SyncResult(0, str(e))

    candidates = list(reversed(select_new(list(remote.values()), index, now)))
    downloaded = attempts = handled = 0
    pending: tuple[RemoteClip, str] | None = None  # failed, verdict not known yet
    error: str | None = None
    stopped = False
    for clip in candidates:
        if attempts >= max_per_cycle:
            break
        handled += 1
        if cap_bytes is not None and index.total_bytes() >= cap_bytes:
            kept = index.oldest_ok()
            if kept and clip.start < kept[0].start:
                continue  # would be pruned right away
        attempts += 1
        try:
            index.add(_fetch(client, clip, data_dir, ffmpeg))
            downloaded += 1
            if pending:
                _count_failure(index, pending[0], max_failures, pending[1])
                pending = None
        except (CameraError, MediaError, OSError) as e:
            error = f"{clip.sd_path}: {e}"
            if _systemic(e) or pending is not None:
                log.warning("stopping this cycle: %s", e)
                stopped = True
                handled -= 1
                break
            pending = (clip, str(e))
    if pending and not stopped:
        _count_failure(index, pending[0], max_failures, pending[1])
    if downloaded:
        log.info("copied %d new clips", downloaded)
    return SyncResult(downloaded, error, backlog=len(candidates) - handled)


def _check_serial(client, cfg: Config) -> None:
    serial = getattr(client, "serial", "")
    if cfg.camera_serial and serial and serial != cfg.camera_serial:
        raise CameraError(f"device at this IP is {serial}, not {cfg.camera_serial}")


def run_cycle(client_factory: Callable[[str], AbstractContextManager[CameraClient]],
              index: ClipIndex, cfg: Config, state: ServiceState, now: datetime,
              full_scan: bool = False, discover: Callable[[], str | None] | None = None,
              on_ip_change: Callable[[str], None] | None = None) -> None:
    data_dir = Path(cfg.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    if not disk_ok(data_dir, int(cfg.min_free_gb * GB)):
        with state.lock:
            state.last_error = "disk low"
        log.warning("free disk below %s GB, not syncing", cfg.min_free_gb)
        return
    cap = int(cfg.disk_cap_gb * GB)

    def attempt(ip: str) -> SyncResult:
        with client_factory(ip) as client:
            _check_serial(client, cfg)
            with state.lock:  # logged in: show online now, a cycle can take ~15 min
                state.camera_online = True
            return sync_once(client, index, data_dir, cfg.ffmpeg_path, now, cfg.backfill_days,
                             full_scan=full_scan, cap_bytes=cap)

    ip = state.camera_ip or cfg.camera_ip
    try:
        result = attempt(ip)
    except CameraError as e:
        new_ip = discover() if discover else None
        if not new_ip or new_ip == ip:
            log.warning("camera unreachable: %s", e)
            with state.lock:
                state.camera_online, state.last_error = False, str(e)
            return
        log.info("camera moved from %s to %s", ip, new_ip)
        with state.lock:
            state.camera_ip = new_ip
        if on_ip_change:
            on_ip_change(new_ip)
        try:
            result = attempt(new_ip)
        except CameraError as e2:
            with state.lock:
                state.camera_online, state.last_error = False, str(e2)
            return
    enforce_cap(index, data_dir, cap)
    with state.lock:
        state.camera_online = True
        state.last_sync = now
        state.last_error = result.error
        state.last_downloaded = result.downloaded
        state.backlog = result.backlog
