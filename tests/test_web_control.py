import pytest
from webtest import TestApp

from imocam.config import Config
from imocam.control import ControlError
from imocam.index import ClipIndex
from imocam.state import ServiceState
from imocam.web import make_app
from tests.test_lan import LAN, ORIGIN, PW, lan_cfg, login, session_cookie

LOCAL = {"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:8765"}
LOCAL_ORIGIN = {"Origin": "http://127.0.0.1:8765"}


class FakeControl:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def _do(self, *call):
        if self.fail:
            raise ControlError("caméra injoignable")
        self.calls.append(call)

    def move(self, direction, confirm=False):
        if direction not in (None, "up", "down", "left", "right"):
            raise ValueError(direction)
        self._do("move", direction, *(["confirm"] if confirm else []))

    def light_state(self):
        self._do("state")
        return {"on": False, "detection": False, "tracking": False}

    def light_on(self):
        self._do("on")

    def light_off(self):
        self._do("off")

    def set_detection_light(self, enabled):
        self._do("detection", enabled)

    def camera_settings(self):
        self._do("settings")
        return {"human": False, "vehicle": True, "led": True, "fast_live": False}

    def set_camera_setting(self, key, value):
        if key not in ("human", "vehicle", "led", "fast_live", "h264"):
            raise ValueError(key)
        self._do("set", key, value)

def app_with(tmp_path, control, cfg=None, environ=LOCAL):
    cfg = cfg or Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    return TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState(), control=control),
                   extra_environ=environ)


@pytest.fixture
def ctx(tmp_path):
    ctl = FakeControl()
    return ctl, app_with(tmp_path, ctl)


def post(app, url, body, status=204, headers=None):
    return app.post_json(url, body, headers={**LOCAL_ORIGIN, **(headers or {})}, status=status)


def test_ptz_move_and_stop(ctx):
    ctl, app = ctx
    post(app, "/api/ptz", {"direction": "left"})
    post(app, "/api/ptz", {"direction": None})
    assert ctl.calls == [("move", "left"), ("move", None)]


def test_ptz_confirmation_is_passed_on(ctx):
    ctl, app = ctx
    post(app, "/api/ptz", {"direction": "left", "confirm": True})
    post(app, "/api/ptz", {"direction": "left", "confirm": "yes"}, status=400)
    assert ctl.calls == [("move", "left", "confirm")]


def test_ptz_bad_direction(ctx):
    _, app = ctx
    post(app, "/api/ptz", {"direction": "diag"}, status=400)
    post(app, "/api/ptz", {"nope": 1}, status=400)


def test_light_state(ctx):
    _, app = ctx
    assert app.get("/api/light").json == {"on": False, "detection": False, "tracking": False}


def test_light_on_off(ctx):
    ctl, app = ctx
    post(app, "/api/light", {"on": True})
    post(app, "/api/light", {"on": False})
    post(app, "/api/light", {"on": "yes"}, status=400)
    assert ctl.calls == [("on",), ("off",)]


def test_detection_toggle(ctx):
    ctl, app = ctx
    post(app, "/api/light/detection", {"enabled": True})
    post(app, "/api/light/detection", {"enabled": False})
    post(app, "/api/light/detection", {"enabled": 1}, status=400)
    assert ctl.calls == [("detection", True), ("detection", False)]


def test_no_tracking_switch_route(ctx):
    _, app = ctx
    post(app, "/api/tracking", {"enabled": True}, status=404)


def test_camera_unreachable_502(tmp_path):
    app = app_with(tmp_path, FakeControl(fail=True))
    r = post(app, "/api/light", {"on": True}, status=502)
    assert r.json == {"error": "caméra injoignable"}
    assert app.get("/api/light", status=502).json["error"]


def test_non_json_body_400(ctx):
    _, app = ctx
    app.post("/api/light", "on=1", headers=LOCAL_ORIGIN, status=400)


def test_foreign_origin_403(ctx):
    _, app = ctx
    app.post_json("/api/light", {"on": True}, headers={"Origin": "http://evil.example"}, status=403)


def test_lan_needs_login_then_works(tmp_path):
    ctl = FakeControl()
    app = app_with(tmp_path, ctl, cfg=lan_cfg(tmp_path), environ=LAN)
    app.post_json("/api/ptz", {"direction": "up"}, headers=ORIGIN, status=401)
    cookie = session_cookie(login(app, PW))
    app.post_json("/api/ptz", {"direction": "up"}, headers={**ORIGIN, "Cookie": cookie}, status=204)
    assert ctl.calls == [("move", "up")]


def test_no_control_503(tmp_path):
    app = app_with(tmp_path, None)
    app.get("/api/light", status=503)
    post(app, "/api/ptz", {"direction": "up"}, status=503)



def test_camera_settings_get(ctx):
    _, app = ctx
    assert app.get("/api/camera-settings").json == {
        "human": False, "vehicle": True, "led": True, "fast_live": False}


def test_camera_setting_post(ctx):
    ctl, app = ctx
    post(app, "/api/camera-settings", {"human": True})
    post(app, "/api/camera-settings", {"fast_live": False})
    assert ctl.calls == [("set", "human", True), ("set", "fast_live", False)]


def test_camera_setting_post_rejects_bad_body(ctx):
    ctl, app = ctx
    post(app, "/api/camera-settings", {"human": True, "led": False}, status=400)
    post(app, "/api/camera-settings", {"siren": True}, status=400)
    post(app, "/api/camera-settings", {"led": "off"}, status=400)
    post(app, "/api/camera-settings", {}, status=400)
    assert ctl.calls == []


def test_video_format_change_makes_the_live_probe_again(tmp_path):
    class Hub:
        forgotten = 0

        def forget_codecs(self):
            Hub.forgotten += 1
    ctl = FakeControl()
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState(), control=ctl,
                           live_hub=Hub()), extra_environ=LOCAL)
    post(app, "/api/camera-settings", {"led": False})
    assert Hub.forgotten == 0
    post(app, "/api/camera-settings", {"h264": True})
    assert Hub.forgotten == 1 and ctl.calls[-1] == ("set", "h264", True)
