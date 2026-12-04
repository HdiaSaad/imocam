import socket

from imocam import discover
from imocam.discover import find_camera, load_saved_ip, save_ip, scan_port, subnet_hosts


def test_subnet_hosts():
    hosts = subnet_hosts("192.168.1.12")
    assert len(hosts) == 253 and "192.168.1.12" not in hosts
    assert hosts[0] == "192.168.1.1" and hosts[-1] == "192.168.1.254"


def test_scan_port_finds_listener():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    try:
        assert scan_port(["127.0.0.1"], port) == ["127.0.0.1"]
    finally:
        srv.close()
    assert scan_port(["127.0.0.1"], port) == []


def test_find_camera_matches_serial(monkeypatch):
    monkeypatch.setattr(discover, "scan_port", lambda hosts, port, **k: ["192.168.1.5", "192.168.1.20"])
    serials = {"192.168.1.5": "OTHER", "192.168.1.20": "9F0000000000000"}
    assert find_camera("192.168.1.12", 37777, "9F0000000000000", serials.get) == "192.168.1.20"


def test_find_camera_no_serial_returns_none(monkeypatch):
    called = []
    monkeypatch.setattr(discover, "scan_port", lambda *a, **k: called.append(1) or ["192.168.1.5"])
    assert find_camera("192.168.1.12", 37777, "", lambda h: "X") is None and called == []


def test_saved_ip_roundtrip(tmp_path):
    assert load_saved_ip(tmp_path) is None
    save_ip(tmp_path, "192.168.1.20")
    assert load_saved_ip(tmp_path) == "192.168.1.20"
