from datetime import datetime, timedelta

from imocam.__main__ import FULL_SCAN_EVERY, needs_full_scan


def test_full_scan_at_start_then_hourly():
    t0 = datetime(2026, 12, 4, 12, 0)
    assert needs_full_scan(None, t0)
    assert not needs_full_scan(t0, t0 + timedelta(minutes=30))
    assert needs_full_scan(t0, t0 + FULL_SCAN_EVERY)


def test_full_scan_while_backlog_remains():
    t0 = datetime(2026, 12, 4, 12, 0)
    assert needs_full_scan(t0, t0 + timedelta(minutes=5), backlog=3)
    assert not needs_full_scan(t0, t0 + timedelta(minutes=5), backlog=0)


def test_listen_addresses():
    from imocam.__main__ import listen_addresses
    from imocam.config import Config
    assert listen_addresses(Config(camera_ip="x", password="p")) == "127.0.0.1:8765"
    assert listen_addresses(Config(camera_ip="x", password="p", lan_ip="192.168.1.9",
                                   web_password="long enough pw")) == "127.0.0.1:8765 192.168.1.9:8765"
