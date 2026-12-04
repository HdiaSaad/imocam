"""Local web UI and JSON API (served on 127.0.0.1 only)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import bottle

from .config import Config
from .index import ClipIndex
from .live import QUALITIES, LiveBusy, LiveLimiter, stream_live
from .retention import remove_files
from .state import ServiceState

STATIC = Path(__file__).parent / "static"
GB = 1024 ** 3


class _Body:
    """Response body that closes the live generator (and so kills ffmpeg) when the
    server finishes with it, e.g. when the browser disconnects."""

    def __init__(self, first: bytes, gen):
        self.first, self.gen = first, gen

    def __iter__(self):
        yield self.first
        yield from self.gen

    def close(self):
        self.gen.close()


def make_app(cfg: Config, index: ClipIndex, state: ServiceState) -> bottle.Bottle:
    app = bottle.Bottle()
    data_dir = Path(cfg.data_dir).resolve()
    clips_root = data_dir / "clips"
    allowed_hosts = {"127.0.0.1", "localhost"}
    limiter = LiveLimiter()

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

    @app.get("/")
    def home():
        return bottle.static_file("index.html", root=str(STATIC))

    @app.get("/static/<name:path>")
    def static(name):
        return bottle.static_file(name, root=str(STATIC))

    @app.get("/api/status")
    def status():
        return {**state.snapshot(), "disk_used": index.total_bytes(),
                "disk_cap": int(cfg.disk_cap_gb * GB), "clip_count": index.count_ok()}

    @app.get("/live/<quality>.mp4")
    def live_view(quality):
        if quality not in QUALITIES:
            bottle.abort(404, "unknown quality")
        live_cfg = replace(cfg, camera_ip=state.camera_ip or cfg.camera_ip)
        gen = stream_live(live_cfg, quality, limiter)
        try:
            first = next(gen)
        except LiveBusy:
            bottle.abort(503, "too many live viewers")
        except StopIteration:
            bottle.abort(502, "camera stream unavailable")
        bottle.response.content_type = "video/mp4"
        bottle.response.set_header("Cache-Control", "no-store")
        return _Body(first, gen)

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
