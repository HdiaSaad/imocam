from collections import namedtuple
from datetime import datetime

from imocam import retention
from imocam.index import ClipIndex
from imocam.models import LocalClip
from imocam.retention import disk_ok, enforce_cap


def add(idx, data_dir, name, hour, size=100, write=True):
    mp4, jpg = f"clips/{name}.mp4", f"clips/{name}.jpg"
    if write:
        (data_dir / "clips").mkdir(exist_ok=True)
        (data_dir / mp4).write_bytes(b"x" * size)
        (data_dir / jpg).write_bytes(b"j")
    return idx.add(LocalClip(sd_path=name, start=datetime(2026, 12, 4, hour),
                             end=datetime(2026, 12, 4, hour, 1), size_bytes=size,
                             mp4_rel=mp4, jpg_rel=jpg))


def test_prunes_oldest_until_under_cap(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    for name, h in (("a", 1), ("b", 2), ("c", 3)):
        add(idx, tmp_path, name, h)
    assert enforce_cap(idx, tmp_path, 150) == 2
    assert [c.sd_path for c in idx.oldest_ok()] == ["c"]
    assert not (tmp_path / "clips/a.mp4").exists() and not (tmp_path / "clips/b.jpg").exists()
    assert (tmp_path / "clips/c.mp4").exists()
    assert idx.known("a")  # pruned, so never re-downloaded


def test_under_cap_noop(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    add(idx, tmp_path, "a", 1)
    assert enforce_cap(idx, tmp_path, 1000) == 0 and idx.count_ok() == 1


def test_missing_files_still_pruned(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    add(idx, tmp_path, "a", 1, write=False)
    assert enforce_cap(idx, tmp_path, 0) == 1 and idx.count_ok() == 0


def test_disk_ok_threshold(tmp_path, monkeypatch):
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(retention.shutil, "disk_usage", lambda p: Usage(10, 5, 2048))
    assert disk_ok(tmp_path, 2048) and not disk_ok(tmp_path, 2049)
