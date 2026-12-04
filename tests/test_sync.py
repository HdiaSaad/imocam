import shutil
from datetime import datetime, timedelta

import pytest

from imocam import sync
from imocam.config import Config
from imocam.dahua import CameraError
from imocam.index import ClipIndex
from imocam.models import RemoteClip
from imocam.state import ServiceState
from imocam.sync import local_paths, query_days, run_cycle, select_new, sync_once
from tests.conftest import FFMPEG

NOW = datetime(2026, 12, 4, 18, 0, 0)


def rc(start, secs=40):
    return RemoteClip(sd_path=f"/mnt/sd/{start:%Y-%m-%d}/{start:%H.%M.%S}.dav", start=start,
                      end=start + timedelta(seconds=secs), size_kb=100, rec_type=2)


class FakeClient:
    def __init__(self, clips, src, fail=None):
        self.clips, self.src, self.fail = clips, src, set(fail or ())
        self.windows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def query(self, start, end):
        self.windows.append((start, end))
        return [c for c in self.clips if start <= c.start <= end]

    def download(self, clip, dest, timeout_s=300):
        if clip.sd_path in self.fail:
            dest.write_bytes(b"partial")
            raise CameraError("boom")
        shutil.copy(self.src, dest)


@pytest.fixture
def env(tmp_path, hevc_clip):
    return tmp_path, ClipIndex(tmp_path / "i.db"), hevc_clip


def test_query_days_single_and_multi():
    w = query_days(datetime(2026, 12, 4, 17, 0), datetime(2026, 12, 4, 18, 0))
    assert w == [(datetime(2026, 12, 4, 17, 0), datetime(2026, 12, 4, 23, 59, 59)),
                 (datetime(2026, 12, 5), datetime(2026, 12, 5, 23, 59, 59))]
    assert len(query_days(datetime(2026, 12, 1, 8, 0), datetime(2026, 12, 4, 18, 0))) == 5


def test_local_paths():
    c = RemoteClip("x", datetime(2026, 12, 4, 17, 15, 31), datetime(2026, 12, 4, 17, 16, 26), 1, 2)
    assert local_paths(c) == ("clips/2026-12-04/17.15.31-17.16.26.mp4",
                              "clips/2026-12-04/17.15.31-17.16.26.jpg")


def test_select_new_skips_known_and_unsettled(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    last = rc(NOW - timedelta(seconds=50))  # ends 10 s before NOW
    assert select_new([last], idx, NOW) == []
    assert select_new([last], idx, NOW + timedelta(seconds=30)) == [last]


def test_select_new_keeps_older_clips_even_if_recent_clock(tmp_path):
    idx = ClipIndex(tmp_path / "i.db")
    a, b = rc(NOW - timedelta(seconds=20)), rc(NOW - timedelta(seconds=10))
    assert select_new([b, a], idx, NOW) == [a]


def test_sync_downloads_newest_first(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (3, 2, 1)]
    fake = FakeClient(clips, src)
    order = []
    real = fake.download
    fake.download = lambda c, dest, timeout_s=300: (order.append(c.start), real(c, dest))
    r = sync_once(fake, idx, d, FFMPEG, NOW, 30)
    assert r.downloaded == 3 and r.error is None and idx.count_ok() == 3
    assert order == sorted(order, reverse=True)
    for c in idx.oldest_ok():
        assert (d / c.mp4_rel).exists() and (d / c.jpg_rel).exists()
    assert list((d / "tmp").iterdir()) == []


def test_quick_scan_covers_today_and_yesterday(env):
    d, idx, src = env
    old, recent = rc(NOW - timedelta(days=5)), rc(NOW - timedelta(hours=20))
    fake = FakeClient([old, recent], src)
    assert sync_once(fake, idx, d, FFMPEG, NOW, 30).downloaded == 1
    assert fake.windows[0][0] == datetime(2026, 12, 3)
    assert idx.known(recent.sd_path) and not idx.known(old.sd_path)


def test_full_scan_backfills_across_days(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(days=n)) for n in (25, 3, 1)]
    fake = FakeClient(clips, src)
    assert sync_once(fake, idx, d, FFMPEG, NOW, 30, full_scan=True).downloaded == 3
    assert fake.windows[0][0] == NOW - timedelta(days=30)


def test_max_per_cycle_takes_newest(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (4, 3, 2, 1)]
    assert sync_once(FakeClient(clips, src), idx, d, FFMPEG, NOW, 30, max_per_cycle=2).downloaded == 2
    assert {c.sd_path for c in idx.oldest_ok()} == {clips[2].sd_path, clips[3].sd_path}


def test_at_cap_skips_clips_older_than_oldest_kept(env):
    d, idx, src = env
    newer = rc(NOW - timedelta(hours=1))
    sync_once(FakeClient([newer], src), idx, d, FFMPEG, NOW, 30)
    older = rc(NOW - timedelta(hours=5))
    r = sync_once(FakeClient([older, newer], src), idx, d, FFMPEG, NOW, 30, cap_bytes=1)
    assert r.downloaded == 0 and not idx.known(older.sd_path)


def test_failed_download_cleans_up_and_continues(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (3, 2, 1)]
    r = sync_once(FakeClient(clips, src, fail={clips[1].sd_path}), idx, d, FFMPEG, NOW, 30)
    assert r.error and r.downloaded == 2 and idx.count_ok() == 2
    assert list((d / "tmp").iterdir()) == []
    r = sync_once(FakeClient(clips, src), idx, d, FFMPEG, NOW, 30)
    assert r.error is None and idx.count_ok() == 3


def test_gives_up_after_three_failures(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=2)), rc(NOW - timedelta(hours=1))]
    for _ in range(3):
        sync_once(FakeClient(clips, src, fail={clips[0].sd_path}), idx, d, FFMPEG, NOW, 30)
    assert idx.known(clips[0].sd_path) and idx.count_ok() == 1
    fake = FakeClient(clips, src, fail={clips[0].sd_path})
    assert sync_once(fake, idx, d, FFMPEG, NOW, 30).error is None


def test_pruned_not_redownloaded(env):
    d, idx, src = env
    c = rc(NOW - timedelta(hours=1))
    sync_once(FakeClient([c], src), idx, d, FFMPEG, NOW, 30)
    idx.mark(idx.oldest_ok()[0].id, "pruned")
    assert sync_once(FakeClient([c], src), idx, d, FFMPEG, NOW, 30).downloaded == 0


def cfg_for(d):
    return Config(camera_ip="192.168.1.12", password="pw", data_dir=d)


def test_run_cycle_camera_down(tmp_path):
    idx, state = ClipIndex(tmp_path / "i.db"), ServiceState()

    def factory(ip):
        raise CameraError("login failed")
    run_cycle(factory, idx, cfg_for(tmp_path), state, NOW)
    assert state.camera_online is False and "login failed" in state.last_error


def test_run_cycle_disk_low(tmp_path, monkeypatch):
    idx, state = ClipIndex(tmp_path / "i.db"), ServiceState()
    monkeypatch.setattr(sync, "disk_ok", lambda d, m: False)
    called = []
    run_cycle(lambda ip: called.append(1), idx, cfg_for(tmp_path), state, NOW)
    assert called == [] and state.last_error == "disk low"


def test_run_cycle_success_updates_state(env):
    d, idx, src = env
    state = ServiceState()
    run_cycle(lambda ip: FakeClient([rc(NOW - timedelta(hours=1))], src), idx, cfg_for(d), state, NOW,
              full_scan=True)
    assert state.camera_online and state.last_error is None and state.last_downloaded == 1
    assert state.last_sync == NOW and state.snapshot()["last_sync"] == NOW.isoformat()


def test_run_cycle_marks_online_during_long_sync(env):
    d, idx, src = env
    state = ServiceState()
    seen = []

    class Watching(FakeClient):
        def download(self, clip, dest, timeout_s=300):
            seen.append(state.camera_online)
            super().download(clip, dest, timeout_s)
    run_cycle(lambda ip: Watching([rc(NOW - timedelta(hours=1))], src), idx, cfg_for(d), state, NOW)
    assert seen == [True]


def test_run_cycle_rediscovers_ip(env):
    d, idx, src = env
    state = ServiceState()
    tried, changed = [], []

    def factory(ip):
        tried.append(ip)
        if ip != "192.168.1.20":
            raise CameraError("no route")
        return FakeClient([rc(NOW - timedelta(hours=1))], src)
    run_cycle(factory, idx, cfg_for(d), state, NOW, discover=lambda: "192.168.1.20",
              on_ip_change=changed.append)
    assert tried == ["192.168.1.12", "192.168.1.20"] and changed == ["192.168.1.20"]
    assert state.camera_ip == "192.168.1.20" and state.camera_online and idx.count_ok() == 1


def test_run_cycle_wrong_serial_triggers_discovery(env):
    d, idx, src = env
    state = ServiceState()
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=d, camera_serial="GOOD")

    def factory(ip):
        c = FakeClient([rc(NOW - timedelta(hours=1))], src)
        c.serial = "GOOD" if ip == "192.168.1.30" else "OTHER"
        return c
    run_cycle(factory, idx, cfg, state, NOW, discover=lambda: "192.168.1.30",
              on_ip_change=lambda ip: None)
    assert state.camera_ip == "192.168.1.30" and idx.count_ok() == 1


def test_camera_drop_midcycle_does_not_mark_backlog_failed(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (5, 4, 3, 2, 1)]
    dead = {c.sd_path for c in clips[:4]}  # camera drops after the newest clip
    for _ in range(4):
        r = sync_once(FakeClient(clips, src, fail=dead), idx, d, FFMPEG, NOW, 30)
        assert r.error
    assert all(not idx.known(p) for p in dead)  # never given up on
    assert idx.count_ok() == 1


def test_isolated_bad_clip_is_counted_and_skipped(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (3, 2, 1)]
    bad = clips[1].sd_path
    for _ in range(3):
        sync_once(FakeClient(clips, src, fail={bad}), idx, d, FFMPEG, NOW, 30)
    assert idx.known(bad) and idx.count_ok() == 2


def test_max_per_cycle_counts_attempts(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (4, 3, 2, 1)]
    fake = FakeClient(clips, src, fail={clips[3].sd_path})
    tried = []
    real = fake.download
    fake.download = lambda c, dest, timeout_s=None: (tried.append(c.sd_path), real(c, dest))
    sync_once(fake, idx, d, FFMPEG, NOW, 30, max_per_cycle=2)
    assert len(tried) == 2


def test_missing_ffmpeg_stops_without_counting(env):
    d, idx, src = env
    c = rc(NOW - timedelta(hours=1))
    r = sync_once(FakeClient([c], src), idx, d, d / "nope" / "ffmpeg.exe", NOW, 30)
    assert r.error and "ffmpeg" in r.error and not idx.known(c.sd_path)
    assert idx.record_failure(c.sd_path) == 1  # nothing was counted before


def test_disk_error_is_systemic(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (2, 1)]

    class Full(FakeClient):
        def download(self, clip, dest, timeout_s=None):
            raise OSError(28, "No space left on device")
    r = sync_once(Full(clips, src), idx, d, FFMPEG, NOW, 30)
    assert r.error and idx.record_failure(clips[1].sd_path) == 1


def test_sync_reports_backlog(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (4, 3, 2, 1)]
    r = sync_once(FakeClient(clips, src), idx, d, FFMPEG, NOW, 30, max_per_cycle=2)
    assert r.downloaded == 2 and r.backlog == 2


def test_run_cycle_exposes_backlog(env):
    d, idx, src = env
    state = ServiceState()
    clips = [rc(NOW - timedelta(minutes=m)) for m in range(30, 30 + 25 * 2, 2)]
    run_cycle(lambda ip: FakeClient(clips, src), idx, cfg_for(d), state, NOW)
    assert state.backlog == 5 and state.snapshot()["backlog"] == 5


# --- minor fixes -------------------------------------------------------------

def test_same_times_different_clips_get_distinct_files(env):
    d, idx, src = env
    s = NOW - timedelta(hours=1)
    a = RemoteClip("/mnt/sd/a[M].dav", s, s + timedelta(seconds=40), 100, 2)
    b = RemoteClip("/mnt/sd/a[R].dav", s, s + timedelta(seconds=40), 100, 2)
    sync_once(FakeClient([a, b], src), idx, d, FFMPEG, NOW, 30)
    rows = idx.list_day(s.date())
    assert len(rows) == 2 and rows[0].mp4_rel != rows[1].mp4_rel
    assert all((d / r.mp4_rel).exists() for r in rows)


def test_one_failing_day_window_does_not_abort_scan(env):
    d, idx, src = env
    old = rc(NOW - timedelta(days=3))

    class OneBadDay(FakeClient):
        def query(self, start, end):
            if start.date() == NOW.date():
                raise CameraError("query timeout")
            return super().query(start, end)
    r = sync_once(OneBadDay([old], src), idx, d, FFMPEG, NOW, 30, full_scan=True)
    assert r.downloaded == 1 and r.error and "query timeout" in r.error


def test_camera_lost_midcycle_marks_offline(env):
    d, idx, src = env
    clips = [rc(NOW - timedelta(hours=h)) for h in (3, 2, 1)]
    state = ServiceState()
    run_cycle(lambda ip: FakeClient(clips, src, fail={c.sd_path for c in clips}), idx,
              cfg_for(d), state, NOW)
    assert state.camera_online is False and state.last_error


def test_unexpected_error_updates_state_then_raises(env):
    d, idx, src = env
    state = ServiceState(camera_online=True)

    class Broken(FakeClient):
        def query(self, start, end):
            raise RuntimeError("bug")
    with pytest.raises(RuntimeError):
        run_cycle(lambda ip: Broken([], src), idx, cfg_for(d), state, NOW)
    assert state.camera_online is False and "bug" in state.last_error


def test_low_disk_still_prunes_to_cap(env, monkeypatch):
    d, idx, src = env
    from imocam.models import LocalClip
    for h in range(3):
        idx.add(LocalClip(f"x{h}", NOW - timedelta(hours=5 - h), NOW, 2 * 1024 ** 3, "", ""))
    monkeypatch.setattr(sync, "disk_ok", lambda *a: False)
    from dataclasses import replace
    run_cycle(lambda ip: FakeClient([], src), idx, replace(cfg_for(d), disk_cap_gb=5),
              ServiceState(), NOW)
    assert idx.count_ok() == 2


def test_clips_deleted_in_explorer_are_forgotten(env):
    d, idx, src = env
    c = rc(NOW - timedelta(hours=1))
    sync_once(FakeClient([c], src), idx, d, FFMPEG, NOW, 30)
    row = idx.list_day(c.start.date())[0]
    (d / row.mp4_rel).unlink()
    run_cycle(lambda ip: FakeClient([c], src), idx, cfg_for(d), ServiceState(), NOW)
    assert idx.count_ok() == 0 and idx.get(row.id).status == "deleted"


def test_wrong_mac_at_known_ip_never_gets_the_password(env):
    d, idx, src = env
    logins = []

    def factory(ip):
        logins.append(ip)
        return FakeClient([], src)
    state = ServiceState()
    run_cycle(factory, idx, cfg_for(d), state, NOW, verify_ip=lambda ip: ip == "192.168.1.20",
              discover=lambda: "192.168.1.20")
    assert logins == ["192.168.1.20"] and state.camera_ip == "192.168.1.20"
