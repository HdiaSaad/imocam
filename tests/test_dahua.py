import ctypes as C
from datetime import datetime

from imocam.dahua import NET_RECORDFILE_INFO, NET_TIME, from_net_time, net_time, record_to_clip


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
