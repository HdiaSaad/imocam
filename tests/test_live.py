import re

from imocam.config import Config
from imocam.live import Go2rtcSupervisor, go2rtc_config


def test_config_binds_localhost_only():
    text = go2rtc_config(Config(camera_ip="192.168.1.12", password="pw"))
    listens = re.findall(r'listen:\s*"([^"]*)"', text)
    assert len(listens) == 3
    assert all(v == "" or v.startswith("127.0.0.1:") for v in listens)


def test_config_uses_encoded_rtsp_urls():
    text = go2rtc_config(Config(camera_ip="192.168.1.12", password="a@b"))
    assert "a%40b" in text and "a@b@" not in text
    assert "subtype=0" in text and "subtype=1" in text
    assert "imocam_sub:" in text and "imocam_main:" in text


def test_supervisor_missing_binary_does_not_start(tmp_path):
    cfg = Config(camera_ip="1.2.3.4", password="pw", data_dir=tmp_path,
                 go2rtc_path=tmp_path / "nope.exe")
    sup = Go2rtcSupervisor(cfg)
    sup.start()
    assert not sup.running
    sup.stop()


def test_config_restricts_api_paths():
    text = go2rtc_config(Config(camera_ip="192.168.1.12", password="pw"))
    assert "allow_paths:" in text
    allowed = re.findall(r'^\s+- "([^"]+)"', text, flags=re.M)
    assert "/api/ws" in allowed and "/stream.html" in allowed
    assert "/api/streams" not in allowed and "/api/config" not in allowed
