import socket

from imocam import discover
from imocam.discover import (find_camera, load_saved_ip, normalize_mac, parse_arp, save_ip,
                             scan_port, subnet_hosts)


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


MAC = "02-00-5e-10-20-30"
ARP_OUTPUT = """
Interface: 192.168.1.9 --- 0x7
  Internet Address      Physical Address      Type
  192.168.1.1           28-77-77-9a-64-de     dynamic
  192.168.1.5           98-4e-8a-03-a5-56     dynamic
  192.168.1.20          02-00-5E-10-20-30     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
"""


def test_parse_arp():
    t = parse_arp(ARP_OUTPUT)
    assert t["192.168.1.20"] == MAC and t["192.168.1.1"] == "28-77-77-9a-64-de"


def test_normalize_mac():
    assert normalize_mac("02:00:5E:10:20:30") == MAC == normalize_mac("02-00-5e-10-20-30")


def test_find_camera_logs_in_only_to_matching_mac(monkeypatch):
    monkeypatch.setattr(discover, "scan_port", lambda hosts, port, **k: ["192.168.1.5", "192.168.1.20"])
    logged_in = []

    def read_serial(h):
        logged_in.append(h)
        return "9F0000000000000"
    arp = lambda: {"192.168.1.5": "98-4e-8a-03-a5-56", "192.168.1.20": MAC}
    assert find_camera("192.168.1.12", 37777, "9F0000000000000", read_serial,
                       mac=MAC, arp=arp) == "192.168.1.20"
    assert logged_in == ["192.168.1.20"]  # the password never went to .5


def test_find_camera_rejects_serial_mismatch(monkeypatch):
    monkeypatch.setattr(discover, "scan_port", lambda hosts, port, **k: ["192.168.1.20"])
    assert find_camera("192.168.1.12", 37777, "GOOD", lambda h: "OTHER", mac=MAC,
                       arp=lambda: {"192.168.1.20": MAC}) is None


def test_find_camera_needs_serial_and_mac(monkeypatch):
    called = []
    monkeypatch.setattr(discover, "scan_port", lambda *a, **k: called.append(1) or ["192.168.1.5"])
    assert find_camera("192.168.1.12", 37777, "", lambda h: "X", mac=MAC) is None
    assert find_camera("192.168.1.12", 37777, "SN", lambda h: "SN", mac="") is None
    assert called == []


def test_saved_ip_roundtrip(tmp_path):
    assert load_saved_ip(tmp_path) is None
    save_ip(tmp_path, "192.168.1.20")
    assert load_saved_ip(tmp_path) == "192.168.1.20"


def test_ip_matches_mac():
    from imocam.discover import ip_matches_mac
    probed = []
    probe = lambda hosts, port, **k: probed.extend(hosts) or hosts
    assert ip_matches_mac("192.168.1.20", MAC, 37777, arp=lambda: {"192.168.1.20": MAC}, probe=probe)
    assert not ip_matches_mac("192.168.1.5", MAC, 37777,
                              arp=lambda: {"192.168.1.5": "98-4e-8a-03-a5-56"}, probe=probe)
    assert not ip_matches_mac("192.168.1.7", MAC, 37777, arp=lambda: {}, probe=probe)
    assert ip_matches_mac("192.168.1.7", "", 37777, arp=lambda: {}, probe=probe)  # no MAC set
    assert probed[0] == "192.168.1.20"  # connecting first fills the ARP cache
