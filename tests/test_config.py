import pytest

from imocam.config import Config, ConfigError, load_config, rtsp_url


def test_load_minimal(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[camera]\nip = "192.168.1.12"\npassword = "pw"\n')
    cfg = load_config(p)
    assert cfg.camera_ip == "192.168.1.12" and cfg.username == "admin"
    assert cfg.poll_seconds == 90 and cfg.disk_cap_gb == 10 and cfg.backfill_days == 30
    assert cfg.data_dir == tmp_path / "data"


def test_load_imocam_section_overrides(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[camera]\nip = "1.2.3.4"\npassword = "pw"\nport = 1\nserial = "SN1"\n'
                 'mac = "02:00:5E:10:20:30"\n[imocam]\npoll_seconds = 30\nsdk_dir = "x/sdk"\n')
    cfg = load_config(p)
    assert cfg.camera_port == 1 and cfg.poll_seconds == 30 and cfg.camera_serial == "SN1"
    assert cfg.camera_mac == "02-00-5e-10-20-30"
    assert cfg.sdk_dir == tmp_path / "x" / "sdk"


def test_missing_password_raises(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[camera]\nip = "1.2.3.4"\n')
    with pytest.raises(ConfigError):
        load_config(p)


def test_rtsp_url_encodes_credentials():
    cfg = Config(camera_ip="192.168.1.12", password="p@ss:w/rd#%")
    assert rtsp_url(cfg, 1) == ("rtsp://admin:p%40ss%3Aw%2Frd%23%25@192.168.1.12:554"
                                "/cam/realmonitor?channel=1&subtype=1")


def _write(tmp_path, extra):
    p = tmp_path / "c.toml"
    p.write_text('[camera]\nip = "192.168.1.12"\npassword = "x"\n[imocam]\n' + extra, encoding="utf-8")
    return p


def test_lan_needs_a_web_password(tmp_path):
    with pytest.raises(ConfigError, match="web_password"):
        load_config(_write(tmp_path, 'lan_ip = "192.168.1.9"\n'))
    with pytest.raises(ConfigError, match="web_password"):
        load_config(_write(tmp_path, 'lan_ip = "192.168.1.9"\nweb_password = "short"\n'))
    cfg = load_config(_write(tmp_path, 'lan_ip = "192.168.1.9"\nweb_password = "long enough pw"\n'))
    assert cfg.lan_ip == "192.168.1.9"
