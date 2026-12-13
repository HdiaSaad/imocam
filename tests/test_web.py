from datetime import datetime

import pytest
from webtest import TestApp

from imocam.config import Config
from imocam.index import ClipIndex
from imocam.models import LocalClip
from imocam.state import ServiceState
from imocam.web import make_app

LOCAL = {"REMOTE_ADDR": "127.0.0.1"}


class FakeHub:
    """Stands in for RelayHub: records (camera_ip, quality) and yields `chunks`."""

    def __init__(self):
        self.calls, self.chunks = [], [b"chunk1", b"chunk2"]

    def stream(self, cfg, quality):
        self.calls.append((cfg.camera_ip, quality))
        yield from self.chunks


@pytest.fixture
def ctx(tmp_path):
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    idx, state = ClipIndex(tmp_path / "i.db"), ServiceState()
    (tmp_path / "secret.txt").write_text("nope")
    hub = FakeHub()
    app = TestApp(make_app(cfg, idx, state, live_hub=hub), extra_environ=LOCAL)
    app.hub = hub
    return cfg, idx, state, app


def add(cfg, idx, day, hh):
    rel = f"clips/2026-12-{day:02}/{hh:02}.00.00-{hh:02}.00.40"
    d = cfg.data_dir / f"clips/2026-12-{day:02}"
    d.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / f"{rel}.mp4").write_bytes(bytes(range(100)))
    (cfg.data_dir / f"{rel}.jpg").write_bytes(b"jpg")
    return idx.add(LocalClip(sd_path=f"sd-{day}-{hh}", start=datetime(2026, 12, day, hh),
                             end=datetime(2026, 12, day, hh, 0, 40), size_bytes=103,
                             mp4_rel=f"{rel}.mp4", jpg_rel=f"{rel}.jpg"))


def test_index_page(ctx):
    *_, app = ctx
    assert "imocam" in app.get("/").text


def test_status_json(ctx):
    cfg, idx, state, app = ctx
    add(cfg, idx, 4, 10)
    state.camera_online = True
    j = app.get("/api/status").json
    assert j["camera_online"] is True and j["clip_count"] == 1 and j["disk_used"] == 103
    assert j["disk_cap"] == 10 * 1024 ** 3 and "go2rtc" not in j


def test_clips_for_day(ctx):
    cfg, idx, state, app = ctx
    add(cfg, idx, 4, 9)
    add(cfg, idx, 4, 11)
    add(cfg, idx, 5, 1)
    j = app.get("/api/clips?date=2026-12-04").json
    assert [c["start"] for c in j] == ["2026-12-04T11:00:00", "2026-12-04T09:00:00"]
    assert j[0]["duration_s"] == 40 and j[0]["mp4"] == "/media/clips/2026-12-04/11.00.00-11.00.40.mp4"


def test_clips_bad_date_400(ctx):
    *_, app = ctx
    app.get("/api/clips?date=nope", status=400)


def test_media_serves_clip_with_range(ctx):
    cfg, idx, state, app = ctx
    add(cfg, idx, 4, 10)
    r = app.get("/media/clips/2026-12-04/10.00.00-10.00.40.mp4", headers={"Range": "bytes=0-9"},
                status=206)
    assert r.body == bytes(range(10))


def test_media_outside_clips_404(ctx):
    *_, app = ctx
    app.get("/media/secret.txt", status=404)
    app.get("/media/clips/../secret.txt", status=404)
    app.get("/media/clips/%2e%2e/secret.txt", status=404)


def test_delete_clip(ctx):
    cfg, idx, state, app = ctx
    cid = add(cfg, idx, 4, 10)
    app.delete(f"/api/clips/{cid}", status=204)
    assert idx.get(cid).status == "deleted"
    assert not (cfg.data_dir / "clips/2026-12-04/10.00.00-10.00.40.mp4").exists()
    assert app.get("/api/clips?date=2026-12-04").json == []


def test_delete_unknown_404(ctx):
    *_, app = ctx
    app.delete("/api/clips/999", status=404)


def test_rejects_foreign_host_header(ctx):
    *_, app = ctx
    app.get("/api/status", headers={"Host": "evil.example:8765"}, status=403)
    app.delete("/api/clips/1", headers={"Host": "evil.example"}, status=403)
    app.get("/api/status", headers={"Host": "localhost:8765"}, status=200)
    app.get("/api/status", headers={"Host": "127.0.0.1:8765"}, status=200)


def test_delete_rejects_foreign_origin(ctx):
    cfg, idx, state, app = ctx
    cid = add(cfg, idx, 4, 10)
    app.delete(f"/api/clips/{cid}", headers={"Origin": "https://evil.example"}, status=403)
    assert idx.get(cid).status == "ok"
    app.delete(f"/api/clips/{cid}", headers={"Origin": "http://127.0.0.1:8765"}, status=204)


def test_live_route_streams_mp4(ctx):
    *_, app = ctx
    r = app.get("/live/main.mp4")
    assert r.content_type == "video/mp4" and r.body == b"chunk1chunk2"
    assert [q for _, q in app.hub.calls] == ["main"]
    assert "no-store" in r.headers["Cache-Control"]


def test_live_bad_quality_404(ctx):
    *_, app = ctx
    app.get("/live/other.mp4", status=404)


def test_live_empty_stream_502(ctx):
    *_, app = ctx
    app.hub.chunks = []  # camera sent nothing
    app.get("/live/sub.mp4", status=502)


def test_three_viewers_allowed(ctx):
    *_, app = ctx
    for _ in range(3):
        assert app.get("/live/sub.mp4").status_int == 200


def test_live_rejects_foreign_host(ctx):
    *_, app = ctx
    app.get("/live/sub.mp4", headers={"Host": "evil.example:8765"}, status=403)


def test_rejects_cross_site_embedding(ctx):
    cfg, idx, state, app = ctx
    add(cfg, idx, 4, 10)
    url = "/media/clips/2026-12-04/10.00.00-10.00.40.mp4"
    app.get(url, headers={"Sec-Fetch-Site": "cross-site"}, status=403)
    app.get("/live/sub.mp4", headers={"Sec-Fetch-Site": "same-site"}, status=403)
    app.get(url, headers={"Sec-Fetch-Site": "same-origin"}, status=200)
    app.get(url, headers={"Sec-Fetch-Site": "none"}, status=200)


def test_live_uses_current_camera_ip(ctx):
    cfg, idx, state, app = ctx
    state.camera_ip = "192.168.1.20"
    app.get("/live/sub.mp4")
    assert app.hub.calls == [("192.168.1.20", "sub")]


def test_page_and_static_files_are_revalidated(ctx):
    # after an imocam update, browsers (phones too) must not keep the old page
    *_, app = ctx
    assert app.get("/").headers["Cache-Control"] == "no-cache"
    assert app.get("/static/app.js").headers["Cache-Control"] == "no-cache"


def test_status_reports_version(ctx):
    import imocam
    *_, app = ctx
    assert app.get("/api/status").json["version"] == imocam.__version__
    assert imocam.__version__.count(".") == 2


def test_window_show_endpoint(tmp_path):
    calls = []
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState(),
                           show_window=lambda: calls.append(1)), extra_environ=LOCAL)
    app.post("/api/window/show", status=204)
    assert calls == [1]


def test_window_show_404_without_window(ctx):
    ctx[3].post("/api/window/show", status=404)
