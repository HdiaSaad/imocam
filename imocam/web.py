"""Local web UI and JSON API (served on 127.0.0.1 only)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import bottle

from .config import Config
from .index import ClipIndex
from .retention import remove_files
from .state import ServiceState

STATIC = Path(__file__).parent / "static"
GB = 1024 ** 3


def make_app(cfg: Config, index: ClipIndex, state: ServiceState) -> bottle.Bottle:
    app = bottle.Bottle()
    data_dir = Path(cfg.data_dir).resolve()
    clips_root = data_dir / "clips"
    allowed_hosts = {"127.0.0.1", "localhost"}

    @app.hook("before_request")
    def check_host():
        # Blocks DNS-rebinding: a foreign page resolving to 127.0.0.1 sends its own Host.
        host = bottle.request.get_header("Host", "").rsplit(":", 1)[0]
        if host not in allowed_hosts:
            bottle.abort(403, "forbidden host")
        origin = bottle.request.get_header("Origin")
        if bottle.request.method != "GET" and origin is not None:
            o_host = origin.split("://", 1)[-1].rsplit(":", 1)[0]
            if o_host not in allowed_hosts:
                bottle.abort(403, "forbidden origin")

    @app.get("/")
    def home():
        return bottle.static_file("index.html", root=str(STATIC))

    @app.get("/static/<name:path>")
    def static(name):
        return bottle.static_file(name, root=str(STATIC))

    @app.get("/api/status")
    def status():
        return {**state.snapshot(), "disk_used": index.total_bytes(),
                "disk_cap": int(cfg.disk_cap_gb * GB), "clip_count": index.count_ok(),
                "go2rtc": f"http://127.0.0.1:{cfg.go2rtc_port}"}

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
