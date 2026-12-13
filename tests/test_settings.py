import json
from dataclasses import replace

import pytest
from webtest import TestApp

from imocam.config import Config
from imocam.index import ClipIndex
from imocam.settings import Settings, SettingsError
from imocam.state import ServiceState
from imocam.web import make_app

LOCAL = {"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:8765"}
ORIGIN = {"Origin": "http://127.0.0.1:8765"}


def base(tmp_path):
    return Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)


def test_defaults_come_from_config(tmp_path):
    s = Settings(base(tmp_path))
    assert s.config().disk_cap_gb == 10 and s.config().poll_seconds == 90
    keys = [d["key"] for d in s.describe()]
    assert keys == ["disk_cap_gb", "poll_seconds", "notify_on_detection", "lan_access"]
    assert s.describe()[0]["value"] == 10 and s.describe()[0]["default"] == 10


def test_update_applies_and_survives_restart(tmp_path):
    s = Settings(base(tmp_path))
    s.update({"disk_cap_gb": 25.5, "poll_seconds": 60})
    assert s.config().disk_cap_gb == 25.5 and s.config().poll_seconds == 60
    again = Settings(base(tmp_path))
    assert again.config().disk_cap_gb == 25.5 and again.config().poll_seconds == 60


@pytest.mark.parametrize("changes", [
    {"disk_cap_gb": 0}, {"disk_cap_gb": "10"}, {"disk_cap_gb": True}, {"poll_seconds": 5},
    {"poll_seconds": 1.5}, {"camera_ip": "1.2.3.4"}, {"web_password": "x" * 12}, {}])
def test_invalid_changes_are_refused_and_change_nothing(tmp_path, changes):
    s = Settings(base(tmp_path))
    with pytest.raises(SettingsError):
        s.update({"poll_seconds": 120, **changes} if changes else changes)
    assert s.config().poll_seconds == 90


def test_corrupt_or_unknown_file_falls_back_to_config(tmp_path):
    (tmp_path / "settings.json").write_text("{nope", encoding="utf-8")
    assert Settings(base(tmp_path)).config().poll_seconds == 90
    (tmp_path / "settings.json").write_text(json.dumps(
        {"poll_seconds": 1, "camera_ip": "6.6.6.6", "disk_cap_gb": 20}), encoding="utf-8")
    cfg = Settings(base(tmp_path)).config()
    assert cfg.poll_seconds == 90 and cfg.camera_ip == "192.168.1.12" and cfg.disk_cap_gb == 20


def app_for(tmp_path):
    cfg = base(tmp_path)
    settings = Settings(cfg)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState(), settings=settings),
                  extra_environ=LOCAL)
    return settings, app


def test_settings_api_roundtrip(tmp_path):
    settings, app = app_for(tmp_path)
    got = app.get("/api/settings").json
    assert [d["key"] for d in got["settings"]][:2] == ["disk_cap_gb", "poll_seconds"]
    app.post_json("/api/settings", {"disk_cap_gb": 40}, headers=ORIGIN, status=204)
    assert settings.config().disk_cap_gb == 40
    assert app.get("/api/status").json["disk_cap"] == 40 * 1024 ** 3


def test_settings_api_rejects_bad_values(tmp_path):
    settings, app = app_for(tmp_path)
    r = app.post_json("/api/settings", {"poll_seconds": 2}, headers=ORIGIN, status=400)
    assert "error" in r.json
    app.post("/api/settings", "x", headers=ORIGIN, status=400)
    app.post_json("/api/settings", {"disk_cap_gb": 40}, headers={"Origin": "http://evil.example"},
                  status=403)
    assert settings.config().disk_cap_gb == 10


def test_on_off_setting(tmp_path):
    s = Settings(base(tmp_path))
    d = {x["key"]: x for x in s.describe()}
    assert d["notify_on_detection"]["kind"] == "bool" and d["notify_on_detection"]["value"] is False
    s.update({"notify_on_detection": True})
    assert Settings(base(tmp_path)).config().notify_on_detection is True
    with pytest.raises(SettingsError):
        s.update({"notify_on_detection": 1})


def test_lan_access_off_by_default(tmp_path):
    assert Settings(base(tmp_path)).config().lan_access is False


def test_lan_access_needs_lan_ip(tmp_path):
    s = Settings(base(tmp_path))
    with pytest.raises(SettingsError, match="lan_ip"):
        s.update({"lan_access": True})
    assert s.config().lan_access is False


def test_lan_access_help_shows_address(tmp_path):
    cfg = replace(base(tmp_path), lan_ip="192.168.1.9", web_password="x" * 10)
    d = {s["key"]: s for s in Settings(cfg).describe()}
    assert "http://192.168.1.9:8765" in d["lan_access"]["help"]


def test_lan_access_can_be_switched_with_lan_ip(tmp_path):
    cfg = replace(base(tmp_path), lan_ip="192.168.1.9", web_password="x" * 10)
    s = Settings(cfg)
    s.update({"lan_access": True})
    assert Settings(cfg).config().lan_access is True


def test_on_change_called_with_changes(tmp_path):
    s, seen = Settings(base(tmp_path)), []
    s.on_change(seen.append)
    s.update({"poll_seconds": 60})
    assert seen == [{"poll_seconds": 60}]


def test_failing_listener_does_not_break_update(tmp_path):
    s = Settings(base(tmp_path))
    s.on_change(lambda ch: 1 / 0)
    s.update({"poll_seconds": 60})
    assert s.config().poll_seconds == 60
