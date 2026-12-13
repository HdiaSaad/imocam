"""Web UI and JSON API: on 127.0.0.1, and on the PC's LAN IP when lan_ip is set
(LAN viewers must log in; this PC itself needs no login)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import bottle

from . import __version__
from .auth import COOKIE, SESSION_DAYS, WebAuth
from .config import Config
from .control import CAMERA_SETTINGS, ControlError
from .index import ClipIndex
from .live import QUALITIES, LiveBusy, LiveLimiter, RelayHub
from .retention import remove_files
from .settings import Settings, SettingsError
from .snapshot import SnapshotError, snapshot_name, take_snapshot
from .state import ServiceState

STATIC = Path(__file__).parent / "static"
GB = 1024 ** 3


class _Body:
    """Response body that closes the live generator (and so kills ffmpeg) when the
    server finishes with it, e.g. when the browser disconnects."""

    def __init__(self, first: bytes, gen, keep_going: Callable[[], bool] = lambda: True):
        self.first, self.gen, self.keep_going = first, gen, keep_going

    def __iter__(self):
        yield self.first
        for chunk in self.gen:
            if not self.keep_going():  # LAN access switched off: this viewer stops here
                self.gen.close()
                return
            yield chunk

    def close(self):
        self.gen.close()


LOOPBACK = {"127.0.0.1", "::1"}
PUBLIC_PATHS = ("/login", "/static/style.css")


def make_app(cfg: Config, index: ClipIndex, state: ServiceState,
             verify_ip: Callable[[str], bool] | None = None, control=None,
             settings: Settings | None = None,
             live_hub: RelayHub | None = None,
             show_window: Callable[[], None] | None = None) -> bottle.Bottle:
    app = bottle.Bottle()
    data_dir = Path(cfg.data_dir).resolve()
    clips_root = data_dir / "clips"
    allowed_hosts = {"127.0.0.1", "localhost"} | ({cfg.lan_ip} if cfg.lan_ip else set())
    live_hub = live_hub or RelayHub()  # every viewer shares one stream per quality
    limiter = LiveLimiter(max_viewers=1)  # HD screenshots, one at a time
    auth = WebAuth(data_dir, cfg.web_password) if cfg.lan_ip else None

    def current() -> Config:
        return settings.config() if settings else cfg

    def is_local() -> bool:
        return bottle.request.remote_addr in LOOPBACK

    @app.hook("before_request")
    def check_host():
        # Blocks DNS-rebinding: a foreign page resolving to 127.0.0.1 sends its own Host.
        host = bottle.request.get_header("Host", "").rsplit(":", 1)[0]
        if host not in allowed_hosts:
            bottle.abort(403, "forbidden host")
        # Refuse embedding by other sites (<video src=...> on a foreign page).
        if bottle.request.get_header("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            bottle.abort(403, "cross-site request")
        origin = bottle.request.get_header("Origin")
        if bottle.request.method != "GET" and origin is not None:
            o_host = origin.split("://", 1)[-1].rsplit(":", 1)[0]
            if o_host not in allowed_hosts:
                bottle.abort(403, "forbidden origin")
        if not is_local() and not current().lan_access:
            bottle.abort(403, "accès réseau désactivé")
        if is_local() or bottle.request.path in PUBLIC_PATHS:
            return
        if auth is None or not auth.valid(bottle.request.get_cookie(COOKIE)):
            if bottle.request.path == "/":
                bottle.redirect("/login", 303)
            bottle.abort(401, "login required")

    @app.get("/login")
    def login_page():
        if is_local():
            bottle.redirect("/", 303)
        return page_file("login.html")

    @app.post("/login")
    def login():
        ip = bottle.request.remote_addr
        if auth is None:
            bottle.abort(404, "not found")
        if auth.blocked(ip):
            bottle.abort(429, "too many attempts, try again in 15 minutes")
        if not auth.check_password(ip, bottle.request.forms.getunicode("password") or ""):
            bottle.redirect("/login?e=1", 303)
        bottle.response.set_cookie(COOKIE, auth.new_session(), path="/", httponly=True,
                                   samesite="strict", max_age=SESSION_DAYS * 86400)
        bottle.redirect("/", 303)

    @app.post("/logout")
    def logout():
        if auth is not None:
            auth.revoke(bottle.request.get_cookie(COOKIE))
        bottle.response.delete_cookie(COOKIE, path="/")
        bottle.redirect("/login", 303)

    def page_file(name: str):
        r = bottle.static_file(name, root=str(STATIC))
        r.set_header("Cache-Control", "no-cache")  # revalidate: updates show up at once
        return r

    @app.get("/")
    def home():
        return page_file("index.html")

    @app.get("/static/<name:path>")
    def static(name):
        return page_file(name)

    @app.get("/api/status")
    def status():
        return {**state.snapshot(), "disk_used": index.total_bytes(),
                "disk_cap": int(current().disk_cap_gb * GB), "clip_count": index.count_ok(),
                "version": __version__}

    @app.get("/live/<quality>.mp4")
    def live_view(quality):
        if quality not in QUALITIES:
            bottle.abort(404, "unknown quality")
        live_cfg = replace(cfg, camera_ip=state.camera_ip or cfg.camera_ip)
        if verify_ip and not verify_ip(live_cfg.camera_ip):
            bottle.abort(502, "camera not found at its address")
        gen = live_hub.stream(live_cfg, quality)
        try:
            first = next(gen)
        except StopIteration:
            bottle.abort(502, "camera stream unavailable")
        bottle.response.content_type = "video/mp4"
        bottle.response.set_header("Cache-Control", "no-store")
        if is_local():
            return _Body(first, gen)
        return _Body(first, gen, keep_going=lambda: current().lan_access)

    @app.get("/api/snapshot")
    def snapshot():
        snap_cfg = replace(cfg, camera_ip=state.camera_ip or cfg.camera_ip)
        if verify_ip and not verify_ip(snap_cfg.camera_ip):
            json_error(502, "caméra introuvable à son adresse")
        try:
            jpeg = take_snapshot(snap_cfg, limiter)
        except LiveBusy:
            json_error(503, "trop de directs ouverts, réessaie dans un instant")
        except SnapshotError:
            json_error(502, "la caméra n'a pas envoyé d'image")
        bottle.response.content_type = "image/jpeg"
        bottle.response.set_header("Cache-Control", "no-store")
        bottle.response.set_header("Content-Disposition",
                                   f'attachment; filename="{snapshot_name(datetime.now())}"')
        return jpeg

    # -- camera controls (see control.py) -------------------------------------------

    def json_error(status: int, message: str):
        raise bottle.HTTPResponse(json.dumps({"error": message}), status=status,
                                  headers={"Content-Type": "application/json"})

    def body_field(name: str, check: Callable[[object], bool]):
        try:
            body = bottle.request.json
        except ValueError:
            body = None
        if not isinstance(body, dict) or name not in body or not check(body[name]):
            json_error(400, f"invalid {name}")
        return body[name]

    def run(action):
        if control is None:
            json_error(503, "commandes de la caméra indisponibles")
        try:
            return action()
        except ControlError as e:
            json_error(502, str(e))

    def done():
        bottle.response.status = 204
        return ""

    @app.post("/api/window/show")
    def window_show():
        if show_window is None:
            bottle.abort(404, "not found")
        if not is_local():
            bottle.abort(403, "this PC only")
        show_window()
        return done()

    @app.post("/api/ptz")
    def ptz():
        direction = body_field("direction", lambda v: v is None or v in ("up", "down", "left", "right"))
        body = bottle.request.json
        confirm = body.get("confirm", False)
        if not isinstance(confirm, bool):
            json_error(400, "invalid confirm")
        if confirm:
            run(lambda: control.move(direction, confirm=True))
        else:
            run(lambda: control.move(direction))
        return done()

    @app.get("/api/light")
    def light_state():
        return run(lambda: control.light_state())

    @app.post("/api/light")
    def light():
        on = body_field("on", lambda v: isinstance(v, bool))
        run(lambda: control.light_on() if on else control.light_off())
        return done()

    @app.post("/api/light/detection")
    def detection():
        enabled = body_field("enabled", lambda v: isinstance(v, bool))
        run(lambda: control.set_detection_light(enabled))
        return done()
    # -- settings (see settings.py) ---------------------------------------------------

    @app.get("/api/settings")
    def get_settings():
        if settings is None:
            json_error(503, "réglages indisponibles")
        return {"settings": settings.describe()}

    @app.post("/api/settings")
    def set_settings():
        if settings is None:
            json_error(503, "réglages indisponibles")
        try:
            body = bottle.request.json
        except ValueError:
            body = None
        try:
            settings.update(body)
        except SettingsError as e:
            json_error(400, str(e))
        return done()

    @app.get("/api/camera-settings")
    def camera_settings():
        return run(control.camera_settings)

    @app.post("/api/camera-settings")
    def set_camera_setting():
        try:
            body = bottle.request.json
        except ValueError:
            body = None
        if (not isinstance(body, dict) or len(body) != 1
                or next(iter(body)) not in CAMERA_SETTINGS
                or not isinstance(next(iter(body.values())), bool)):
            json_error(400, "un seul réglage caméra à la fois, vrai ou faux")
        (key, value), = body.items()
        run(lambda: control.set_camera_setting(key, value))
        if key == "h264":  # the HD stream changes format: the live checks it again
            live_hub.forget_codecs()
        return done()

    @app.get("/api/sdcard")
    def sdcard():
        return run(control.sd_card)

    @app.get("/api/clips")
    def clips():
        raw = bottle.request.query.get("date") or date.today().isoformat()
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            bottle.abort(400, "date must be YYYY-MM-DD")
        bottle.response.content_type = "application/json"
        return json.dumps([{
            "id": c.id, "start": c.start.isoformat(), "end": c.end.isoformat(),
            "duration_s": int((c.end - c.start).total_seconds()), "size_bytes": c.size_bytes,
            "mp4": f"/media/{c.mp4_rel}", "jpg": f"/media/{c.jpg_rel}",
        } for c in index.list_day(day)])

    @app.get("/media/<path:path>")
    def media(path):
        target = (data_dir / path).resolve()
        if not target.is_relative_to(clips_root) or not target.is_file():
            bottle.abort(404, "not found")
        return bottle.static_file(target.relative_to(data_dir).as_posix(), root=str(data_dir))

    @app.delete("/api/clips/<clip_id:int>")
    def delete(clip_id):
        clip = index.get(clip_id)
        if clip is None or clip.status != "ok":
            bottle.abort(404, "no such clip")
        remove_files(data_dir, clip)
        index.mark(clip_id, "deleted")
        bottle.response.status = 204
        return ""

    return app
