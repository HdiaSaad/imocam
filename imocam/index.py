"""SQLite index of clips copied from the camera."""
from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from .models import LocalClip

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY,
    sd_path TEXT NOT NULL UNIQUE,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    mp4_rel TEXT NOT NULL,
    jpg_rel TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS clips_start ON clips(start);
CREATE TABLE IF NOT EXISTS failures (
    sd_path TEXT PRIMARY KEY,
    count INTEGER NOT NULL
);
"""
_COLS = "id, sd_path, start, end, size_bytes, mp4_rel, jpg_rel, status"


def _row(r) -> LocalClip:
    return LocalClip(id=r[0], sd_path=r[1], start=datetime.fromisoformat(r[2]),
                     end=datetime.fromisoformat(r[3]), size_bytes=r[4], mp4_rel=r[5],
                     jpg_rel=r[6], status=r[7])


class ClipIndex:
    def __init__(self, db_path: Path):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def _q(self, sql: str, args=()) -> list:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _x(self, sql: str, args=()) -> sqlite3.Cursor:
        with self._lock, self._db:
            return self._db.execute(sql, args)

    def known(self, sd_path: str) -> bool:
        return bool(self._q("SELECT 1 FROM clips WHERE sd_path=?", (sd_path,)))

    def add(self, clip: LocalClip) -> int:
        cur = self._x(
            "INSERT INTO clips (sd_path, start, end, size_bytes, mp4_rel, jpg_rel, status)"
            " VALUES (?,?,?,?,?,?,?)",
            (clip.sd_path, clip.start.isoformat(), clip.end.isoformat(), clip.size_bytes,
             clip.mp4_rel, clip.jpg_rel, clip.status))
        return cur.lastrowid

    def newest_start(self) -> datetime | None:
        r = self._q("SELECT MAX(start) FROM clips")
        return datetime.fromisoformat(r[0][0]) if r and r[0][0] else None

    def record_failure(self, sd_path: str) -> int:
        self._x("INSERT INTO failures (sd_path, count) VALUES (?, 1) "
                "ON CONFLICT(sd_path) DO UPDATE SET count = count + 1", (sd_path,))
        return self._q("SELECT count FROM failures WHERE sd_path=?", (sd_path,))[0][0]

    def mark(self, clip_id: int, status: str) -> None:
        self._x("UPDATE clips SET status=? WHERE id=?", (status, clip_id))

    def get(self, clip_id: int) -> LocalClip | None:
        r = self._q(f"SELECT {_COLS} FROM clips WHERE id=?", (clip_id,))
        return _row(r[0]) if r else None

    def list_day(self, day: date) -> list[LocalClip]:
        lo = datetime.combine(day, datetime.min.time())
        hi = lo + timedelta(days=1)
        return [_row(r) for r in self._q(
            f"SELECT {_COLS} FROM clips WHERE status='ok' AND start>=? AND start<? "
            "ORDER BY start DESC", (lo.isoformat(), hi.isoformat()))]

    def oldest_ok(self) -> list[LocalClip]:
        return [_row(r) for r in self._q(
            f"SELECT {_COLS} FROM clips WHERE status='ok' ORDER BY start ASC")]

    def oldest_ok_start(self) -> datetime | None:
        r = self._q("SELECT start FROM clips WHERE status='ok' ORDER BY start ASC LIMIT 1")
        return datetime.fromisoformat(r[0][0]) if r else None

    def total_bytes(self) -> int:
        return self._q("SELECT COALESCE(SUM(size_bytes),0) FROM clips WHERE status='ok'")[0][0]

    def count_ok(self) -> int:
        return self._q("SELECT COUNT(*) FROM clips WHERE status='ok'")[0][0]
