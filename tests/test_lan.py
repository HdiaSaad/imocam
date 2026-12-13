"""Access from the home network (192.168.1.x): password required, localhost unchanged."""
from dataclasses import replace

import pytest
from webtest import TestApp

from imocam import live
from imocam.config import Config
from imocam.index import ClipIndex
from imocam.settings import Settings
from imocam.state import ServiceState
from imocam.web import make_app

LAN = {"REMOTE_ADDR": "192.168.1.50", "HTTP_HOST": "192.168.1.9:8765"}
ORIGIN = {"Origin": "http://192.168.1.9:8765"}
PW = "correct horse battery"


def lan_cfg(tmp_path, pw=PW):
    return Config(camera_ip="192.168.1.12", password="campw", data_dir=tmp_path,
                  lan_ip="192.168.1.9", web_password=pw, lan_access=True)


@pytest.fixture
def lan(tmp_path):
    cfg = lan_cfg(tmp_path)
    return TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState()), extra_environ=LAN)


def login(app, pw=PW, status=303):
    return app.post("/login", {"password": pw}, headers=ORIGIN, status=status)


def session_cookie(resp):
    sc = [v for k, v in resp.headerlist if k == "Set-Cookie" and v.startswith("imocam_session=")]
    return sc[0].split(";", 1)[0] if sc else None


def test_lan_needs_login(lan):
    lan.get("/api/status", status=401)
    lan.get("/live/sub.mp4", status=401)
    lan.get("/media/clips/x.mp4", status=401)
    assert lan.get("/", status=303).headers["Location"].endswith("/login")
    assert "Mot de passe" in lan.get("/login").text
    lan.get("/static/style.css", status=200)


def test_lan_login_gives_access(lan):
    r = login(lan)
    assert r.headers["Location"].endswith("/")
    cookie = session_cookie(r)
    lan.get("/api/status", headers={"Cookie": cookie}, status=200)


def test_session_cookie_flags(lan):
    sc = [v for k, v in login(lan).headerlist if k == "Set-Cookie"][0].lower()
    assert "httponly" in sc and "samesite=strict" in sc and "max-age=" in sc


def test_wrong_password_refused(lan):
    r = login(lan, "nope")
    assert "/login?e=1" in r.headers["Location"] and session_cookie(r) is None


def test_forged_cookie_refused(lan):
    lan.get("/api/status", headers={"Cookie": "imocam_session=9999999999.abcd.deadbeef"}, status=401)


def test_login_throttled_after_5_failures(lan):
    for _ in range(5):
        login(lan, "nope")
    login(lan, PW, status=429)  # even the right password, for a while


def test_password_change_ends_sessions(tmp_path):
    a = TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState()),
                extra_environ=LAN)
    cookie = session_cookie(login(a))
    b = TestApp(make_app(lan_cfg(tmp_path, "another password"), ClipIndex(tmp_path / "i.db"),
                         ServiceState()), extra_environ=LAN)
    b.get("/api/status", headers={"Cookie": cookie}, status=401)
    a2 = TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState()),
                 extra_environ=LAN)
    a2.get("/api/status", headers={"Cookie": cookie}, status=200)  # survives a restart


def test_logout(lan):
    cookie = session_cookie(login(lan))
    r = lan.post("/logout", headers={**ORIGIN, "Cookie": cookie}, status=303)
    assert "imocam_session=;" in [v for k, v in r.headerlist if k == "Set-Cookie"][0].replace('""', "")


def test_login_from_foreign_origin_refused(lan):
    lan.post("/login", {"password": PW}, headers={"Origin": "http://evil.example"}, status=403)


def test_localhost_needs_no_login(tmp_path):
    app = TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState()),
                  extra_environ={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:8765"})
    app.get("/api/status", status=200)


def test_lan_host_refused_when_lan_disabled(tmp_path):
    cfg = Config(camera_ip="192.168.1.12", password="campw", data_dir=tmp_path)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState()), extra_environ=LAN)
    app.get("/api/status", status=403)


def test_live_refuses_device_with_wrong_mac(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(live.subprocess, "Popen", lambda *a, **k: started.append(a))
    cfg = Config(camera_ip="192.168.1.12", password="campw", data_dir=tmp_path)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState(),
                           verify_ip=lambda ip: False),
                  extra_environ={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:8765"})
    app.get("/live/sub.mp4", status=502)
    assert started == []


def test_accented_password_from_browser(tmp_path):
    pw = "forêt-étoile-caméra-42"
    app = TestApp(make_app(lan_cfg(tmp_path, pw), ClipIndex(tmp_path / "i.db"), ServiceState()),
                  extra_environ=LAN)
    r = app.post("/login", f"password={__import__('urllib.parse').parse.quote(pw)}",
                 headers={**ORIGIN, "Content-Type": "application/x-www-form-urlencoded"}, status=303)
    assert session_cookie(r) is not None


def test_logout_revokes_the_session_server_side(tmp_path):
    def app():
        return TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState()),
                       extra_environ=LAN)
    a = app()
    stolen = session_cookie(login(a))
    other = session_cookie(login(a))  # another device
    a.post("/logout", headers={**ORIGIN, "Cookie": stolen}, status=303)
    a.get("/api/status", headers={"Cookie": stolen}, status=401)  # a copy no longer works
    app().get("/api/status", headers={"Cookie": stolen}, status=401)  # even after a restart
    app().get("/api/status", headers={"Cookie": other}, status=200)  # other devices stay in


def test_lan_refused_when_access_off(tmp_path):
    cfg = replace(lan_cfg(tmp_path), lan_access=False)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState()), extra_environ=LAN)
    app.get("/login", status=403)
    app.get("/api/status", status=403)
    app.post("/login", {"password": PW}, headers=ORIGIN, status=403)


def test_lan_live_stops_when_access_switched_off(tmp_path):
    settings = Settings(replace(lan_cfg(tmp_path), lan_access=False))
    settings.update({"lan_access": True})
    closed = []

    class Hub:
        def stream(self, cfg, quality):
            try:
                yield b"1"
                settings.update({"lan_access": False})  # owner switches it off mid-stream
                yield b"2"
                yield b"3"
            finally:
                closed.append(True)

    app = TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState(),
                           settings=settings, live_hub=Hub()), extra_environ=LAN)
    cookie = session_cookie(login(app))
    r = app.get("/live/sub.mp4", headers={"Cookie": cookie}, status=200)
    assert r.body == b"1" and closed == [True]


def test_local_live_unaffected_by_access_off(tmp_path):
    class Hub:
        def stream(self, cfg, quality):
            yield from (b"1", b"2")

    app = TestApp(make_app(replace(lan_cfg(tmp_path), lan_access=False),
                           ClipIndex(tmp_path / "i.db"), ServiceState(), live_hub=Hub()),
                  extra_environ={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:8765"})
    assert app.get("/live/sub.mp4").body == b"12"


def test_window_show_refused_from_lan(tmp_path):
    calls = []
    app = TestApp(make_app(lan_cfg(tmp_path), ClipIndex(tmp_path / "i.db"), ServiceState(),
                           show_window=lambda: calls.append(1)), extra_environ=LAN)
    cookie = session_cookie(login(app))
    app.post("/api/window/show", headers={**ORIGIN, "Cookie": cookie}, status=403)
    assert calls == []
