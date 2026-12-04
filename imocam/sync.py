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

OVERLAP = timedelta(minutes=10)
GB = 1024 ** 3


@dataclass
class SyncResult:
    downloaded: int
    error: str | None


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


def sync_once(client: CameraClient, index: ClipIndex, data_dir: Path, ffmpeg: Path,
              now: datetime, backfill_days: int, max_failures: int = 3) -> SyncResult:
    data_dir = Path(data_dir)
    newest = index.newest_start()
    window_start = newest - OVERLAP if newest else now - timedelta(days=backfill_days)

    remote: dict[str, RemoteClip] = {}
    try:
        for lo, hi in query_days(window_start, now):
            for c in client.query(lo, hi):
                remote[c.sd_path] = c
    except CameraError as e:
        return SyncResult(0, str(e))

    downloaded = 0
    for clip in select_new(list(remote.values()), index, now):
        try:
            index.add(_fetch(client, clip, data_dir, ffmpeg))
            downloaded += 1
        except (CameraError, MediaError, OSError) as e:
            count = index.record_failure(clip.sd_path)
            log.warning("clip %s failed (%d/%d): %s", clip.sd_path, count, max_failures, e)
            if count >= max_failures:
                index.add(LocalClip(sd_path=clip.sd_path, start=clip.start, end=clip.end,
                                    size_bytes=0, mp4_rel="", jpg_rel="", status="failed"))
                continue
            return SyncResult(downloaded, f"{clip.sd_path}: {e}")
    if downloaded:
        log.info("copied %d new clips", downloaded)
    return SyncResult(downloaded, None)


def run_cycle(client_factory: Callable[[], AbstractContextManager[CameraClient]],
              index: ClipIndex, cfg: Config, state: ServiceState, now: datetime) -> None:
    data_dir = Path(cfg.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    if not disk_ok(data_dir, int(cfg.min_free_gb * GB)):
        with state.lock:
            state.last_error = "disk low"
        log.warning("free disk below %s GB, not syncing", cfg.min_free_gb)
        return
    try:
        with client_factory() as client:
            result = sync_once(client, index, data_dir, cfg.ffmpeg_path, now, cfg.backfill_days)
    except CameraError as e:
        log.warning("camera unreachable: %s", e)
        with state.lock:
            state.camera_online, state.last_error = False, str(e)
        return
    enforce_cap(index, data_dir, int(cfg.disk_cap_gb * GB))
    with state.lock:
        state.camera_online = True
        state.last_sync = now
        state.last_error = result.error
        state.last_downloaded = result.downloaded
