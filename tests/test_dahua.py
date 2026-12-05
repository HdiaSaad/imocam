import ctypes as C
from datetime import datetime, timedelta

import pytest

from imocam.dahua import (NET_RECORDFILE_INFO, NET_TIME, CameraError, download_timeout,
                          from_net_time, net_time, record_to_clip, wait_for_download)
from imocam.models import RemoteClip


def test_struct_sizes():
    assert C.sizeof(NET_TIME) == 24
    assert C.sizeof(NET_RECORDFILE_INFO) == 196


def test_net_time_roundtrip():
    dt = datetime(2026, 12, 4, 17, 15, 31)
    t = net_time(dt)
    assert (t.dwYear, t.dwMonth, t.dwDay, t.dwHour, t.dwMinute, t.dwSecond) == (2026, 12, 4, 17, 15, 31)
    assert from_net_time(t) == dt


def test_record_to_remoteclip():
    r = NET_RECORDFILE_INFO()
    r.filename = b"/mnt/sd/2026-12-04/001/dav/17/17.15.31-17.16.26[M][0@0][0].dav"
    r.size = 1796
    r.starttime = net_time(datetime(2026, 12, 4, 17, 15, 31))
    r.endtime = net_time(datetime(2026, 12, 4, 17, 16, 26))
    r.nRecordFileType = 2
    c = record_to_clip(r)
    assert c.sd_path == "/mnt/sd/2026-12-04/001/dav/17/17.15.31-17.16.26[M][0@0][0].dav"
    assert c.start == datetime(2026, 12, 4, 17, 15, 31) and c.end == datetime(2026, 12, 4, 17, 16, 26)
    assert c.size_kb == 1796 and c.rec_type == 2



def clip_of(seconds):
    s = datetime(2026, 12, 4, 10, 0, 0)
    return RemoteClip("x", s, s + timedelta(seconds=seconds), 1, 2)


def test_download_timeout_scales_with_clip_length():
    assert download_timeout(clip_of(45)) == 150
    assert download_timeout(clip_of(600)) == 1260


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_wait_completes():
    clock, pos = FakeClock(), iter([(True, 100, 10), (True, 100, 60), (True, 100, 100)])
    wait_for_download(lambda: next(pos), 300, clock=clock.now, sleep=clock.sleep)


def test_wait_fails_fast_when_sdk_reports_error():
    clock = FakeClock()
    with pytest.raises(CameraError):
        wait_for_download(lambda: (False, 0, 0), 300, clock=clock.now, sleep=clock.sleep)
    assert clock.t < 2


def test_wait_fails_when_stalled():
    clock = FakeClock()
    with pytest.raises(CameraError, match="stalled"):
        wait_for_download(lambda: (True, 100, 40), 1000, stall_s=30, clock=clock.now,
                          sleep=clock.sleep)
    assert 30 <= clock.t < 40


def test_wait_times_out_even_with_slow_progress():
    clock = FakeClock()
    state = {"got": 0}

    def pos():
        state["got"] += 1
        return True, 10_000, state["got"]
    with pytest.raises(CameraError, match="timed out"):
        wait_for_download(pos, 100, clock=clock.now, sleep=clock.sleep)


def test_query_splits_full_windows():
    t0 = datetime(2026, 12, 4)
    clips = [RemoteClip(f"c{i}", t0 + timedelta(minutes=i), t0 + timedelta(minutes=i, seconds=30), 1, 2)
             for i in range(10)]

    def fetch(lo, hi):
        return [c for c in clips if lo <= c.start <= hi][:4]  # capacity 4
    from imocam.dahua import split_query
    got = split_query(fetch, t0, t0 + timedelta(minutes=20), capacity=4)
    assert sorted(c.sd_path for c in got) == sorted(c.sd_path for c in clips)


def test_parse_reply_ok():
    from imocam.dahua import parse_reply
    assert parse_reply('{"result":true,"params":{"table":[1]}}') == {"table": [1]}


def test_parse_reply_errors():
    from imocam.dahua import parse_reply
    with pytest.raises(CameraError):
        parse_reply('{"result":false,"error":"x"}')
    with pytest.raises(CameraError):
        parse_reply("not json")
