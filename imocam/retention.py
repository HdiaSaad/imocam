"""Keep local clip storage under the configured cap."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .index import ClipIndex
from .models import LocalClip

log = logging.getLogger(__name__)


def remove_files(data_dir: Path, clip: LocalClip) -> None:
    for rel in (clip.mp4_rel, clip.jpg_rel):
        if rel:
            (Path(data_dir) / rel).unlink(missing_ok=True)


def enforce_cap(index: ClipIndex, data_dir: Path, cap_bytes: int) -> int:
    pruned = 0
    total = index.total_bytes()
    for clip in index.oldest_ok():
        if total <= cap_bytes:
            break
        remove_files(data_dir, clip)
        index.mark(clip.id, "pruned")
        total -= clip.size_bytes
        pruned += 1
    if pruned:
        log.info("disk cap: pruned %d oldest clips", pruned)
    return pruned


def reconcile_missing(index: ClipIndex, data_dir: Path) -> int:
    """Forget clips whose video was deleted outside imocam (e.g. in Explorer)."""
    gone = 0
    for clip in index.oldest_ok():
        if clip.mp4_rel and not (Path(data_dir) / clip.mp4_rel).exists():
            remove_files(data_dir, clip)  # the thumbnail too
            index.mark(clip.id, "deleted")
            gone += 1
    if gone:
        log.info("%d clips were deleted outside imocam", gone)
    return gone


def disk_ok(data_dir: Path, min_free_bytes: int) -> bool:
    return shutil.disk_usage(data_dir).free >= min_free_bytes
