"""Plain data types shared across imocam."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RemoteClip:
    """A recording listed on the camera's SD card."""
    sd_path: str
    start: datetime
    end: datetime
    size_kb: int
    rec_type: int


@dataclass
class LocalClip:
    """A clip copied to the PC. mp4_rel/jpg_rel are POSIX paths relative to data_dir.
    status: "ok" | "deleted" | "pruned" | "failed"."""
    sd_path: str
    start: datetime
    end: datetime
    size_bytes: int
    mp4_rel: str
    jpg_rel: str
    status: str = "ok"
    id: int | None = None
