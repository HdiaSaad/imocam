from datetime import datetime

import pytest
from webtest import TestApp

from imocam.config import Config
from imocam.index import ClipIndex
from imocam.models import LocalClip
from imocam.state import ServiceState
from imocam.web import make_app

LOCAL = {"REMOTE_ADDR": "127.0.0.1"}


@pytest.fixture
def ctx(tmp_path):
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    idx, state = ClipIndex(tmp_path / "i.db"), ServiceState()
    (tmp_path / "secret.txt").write_text("nope")
    return cfg, idx, state, TestApp(make_app(cfg, idx, state), extra_environ=LOCAL)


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


def test_live_route_streams_mp4(ctx, monkeypatch):
    *_, app = ctx
    seen = []

    def fake_stream(cfg, quality, limiter):
        seen.append(quality)
        yield b"chunk1"
        yield b"chunk2"
    monkeypatch.setattr("imocam.web.stream_live", fake_stream)
    r = app.get("/live/main.mp4")
    assert r.content_type == "video/mp4" and r.body == b"chunk1chunk2" and seen == ["main"]
    assert "no-store" in r.headers["Cache-Control"]


def test_live_bad_quality_404(ctx):
    *_, app = ctx
    app.get("/live/other.mp4", status=404)


def test_live_busy_503(ctx, monkeypatch):
    from imocam.live import LiveBusy
    *_, app = ctx

    def busy(cfg, quality, limiter):
        raise LiveBusy("too many")
        yield b""
    monkeypatch.setattr("imocam.web.stream_live", busy)
    app.get("/live/sub.mp4", status=503)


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


def test_live_uses_current_camera_ip(ctx, monkeypatch):
    cfg, idx, state, app = ctx
    state.camera_ip = "192.168.1.20"
    seen = []

    def fake_stream(c, quality, limiter):
        seen.append(c.camera_ip)
        yield b"x"
    monkeypatch.setattr("imocam.web.stream_live", fake_stream)
    app.get("/live/sub.mp4")
    assert seen == ["192.168.1.20"]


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
