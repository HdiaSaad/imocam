from datetime import date, datetime

from imocam.index import ClipIndex
from imocam.models import LocalClip


def clip(sd, start, size=100, status="ok"):
    return LocalClip(sd_path=sd, start=start, end=start.replace(second=start.second + 30),
                     size_bytes=size, mp4_rel=f"clips/{sd}.mp4", jpg_rel=f"clips/{sd}.jpg",
                     status=status)


def test_add_and_get(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    cid = idx.add(clip("a", datetime(2026, 12, 4, 10, 0, 0)))
    got = idx.get(cid)
    assert got.sd_path == "a" and got.id == cid and got.start == datetime(2026, 12, 4, 10)
    assert idx.get(999) is None


def test_known_includes_all_statuses(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    cid = idx.add(clip("a", datetime(2026, 12, 4, 10, 0, 0)))
    idx.mark(cid, "pruned")
    assert idx.known("a") and not idx.known("b")
    assert idx.list_day(date(2026, 12, 4)) == []


def test_list_day_newest_first(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    idx.add(clip("a", datetime(2026, 12, 4, 9, 0, 0)))
    idx.add(clip("b", datetime(2026, 12, 4, 11, 0, 0)))
    idx.add(clip("c", datetime(2026, 12, 5, 1, 0, 0)))
    assert [c.sd_path for c in idx.list_day(date(2026, 12, 4))] == ["b", "a"]


def test_newest_start_none_when_empty(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    assert idx.newest_start() is None
    idx.add(clip("a", datetime(2026, 12, 4, 9, 0, 0)))
    idx.add(clip("b", datetime(2026, 12, 4, 11, 0, 0), status="failed"))
    assert idx.newest_start() == datetime(2026, 12, 4, 11)


def test_record_failure_counts(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    assert [idx.record_failure("x") for _ in range(3)] == [1, 2, 3]
    assert idx.record_failure("y") == 1


def test_total_bytes_only_ok(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    idx.add(clip("a", datetime(2026, 12, 4, 9, 0, 0), size=100))
    cid = idx.add(clip("b", datetime(2026, 12, 4, 10, 0, 0), size=50))
    idx.mark(cid, "deleted")
    assert idx.total_bytes() == 100 and idx.count_ok() == 1
    assert [c.sd_path for c in idx.oldest_ok()] == ["a"]


def test_persists_across_instances(tmp_path):
    ClipIndex(tmp_path / "i.db").add(clip("a", datetime(2026, 12, 4, 9, 0, 0)))
    assert ClipIndex(tmp_path / "i.db").known("a")


def test_oldest_ok_start(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    assert idx.oldest_ok_start() is None
    idx.add(clip("b", datetime(2026, 12, 4, 11)))
    idx.add(clip("a", datetime(2026, 12, 4, 9)))
    idx.add(clip("z", datetime(2026, 12, 4, 8), status="pruned"))
    assert idx.oldest_ok_start() == datetime(2026, 12, 4, 9)
