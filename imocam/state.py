"""Live service status shared between the sync loop and the web UI."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class ServiceState:
    camera_ip: str = ""
    camera_online: bool = False
    last_sync: datetime | None = None
    last_error: str | None = None
    last_downloaded: int = 0
    backlog: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "camera_ip": self.camera_ip,
                "camera_online": self.camera_online,
                "last_sync": self.last_sync.isoformat() if self.last_sync else None,
                "last_error": self.last_error,
                "last_downloaded": self.last_downloaded,
                "backlog": self.backlog,
            }
