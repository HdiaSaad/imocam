import subprocess
from datetime import datetime

import pytest
from webtest import TestApp

import imocam.web as web
from imocam.config import Config
from imocam.index import ClipIndex
from imocam.live import LiveBusy, LiveLimiter
from imocam.snapshot import SnapshotError, snapshot_command, take_snapshot, snapshot_name
from imocam.state import ServiceState

CFG = Config(camera_ip="192.168.1.12", password="pw")
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 100


def test_command_takes_one_hd_frame_as_jpeg():
    cmd = snapshot_command(CFG)
    assert "subtype=0" in cmd[cmd.index("-i") + 1]  # main stream = full resolution
    assert cmd[cmd.index("-frames:v") + 1] == "1" and cmd[-1] == "pipe:1"
    assert cmd[cmd.index("-f") + 1] == "image2" and "-timeout" in cmd


def test_take_snapshot_returns_jpeg_bytes():
    seen = {}

    def run(cmd, **kw):
        seen["timeout"] = kw.get("timeout")
        return subprocess.CompletedProcess(cmd, 0, JPEG, b"")
    assert take_snapshot(CFG, LiveLimiter(), run=run) == JPEG
    assert seen["timeout"] and seen["timeout"] <= 30


@pytest.mark.parametrize("result", [
    subprocess.CompletedProcess([], 1, b"", b"boom"),
    subprocess.CompletedProcess([], 0, b"not a jpeg", b"")])
def test_take_snapshot_fails_cleanly(result):
    with pytest.raises(SnapshotError):
        take_snapshot(CFG, LiveLimiter(), run=lambda cmd, **kw: result)


def test_take_snapshot_timeout_is_an_error():
    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 20)
    with pytest.raises(SnapshotError):
        take_snapshot(CFG, LiveLimiter(), run=run)


def test_take_snapshot_respects_stream_limit():
    limiter = LiveLimiter(max_viewers=1)
    with limiter.slot(), pytest.raises(LiveBusy):
        take_snapshot(CFG, limiter, run=lambda cmd, **kw: None)


def test_snapshot_name():
    assert snapshot_name(datetime(2026, 12, 5, 2, 3, 4)) == "imocam-2026-12-05_02-03-04.jpg"


def make(tmp_path, monkeypatch, fake):
    monkeypatch.setattr(web, "take_snapshot", fake)
    cfg = Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path)
    return TestApp(make_app_(cfg), extra_environ={"REMOTE_ADDR": "127.0.0.1"})


def make_app_(cfg):
    return web.make_app(cfg, ClipIndex(cfg.data_dir / "i.db"), ServiceState(camera_ip="192.168.1.50"))


def test_snapshot_route_downloads_jpeg(tmp_path, monkeypatch):
    used = {}

    def fake(cfg, limiter):
        used["ip"] = cfg.camera_ip
        return JPEG
    r = make(tmp_path, monkeypatch, fake).get("/api/snapshot")
    assert r.content_type == "image/jpeg" and r.body == JPEG
    assert 'attachment; filename="imocam-' in r.headers["Content-Disposition"]
    assert r.headers["Cache-Control"] == "no-store"
    assert used["ip"] == "192.168.1.50"  # the camera's current address


def test_snapshot_route_errors(tmp_path, monkeypatch):
    def fail(cfg, limiter):
        raise SnapshotError("no frame")
    make(tmp_path, monkeypatch, fail).get("/api/snapshot", status=502)

    def busy(cfg, limiter):
        raise LiveBusy("busy")
    make(tmp_path, monkeypatch, busy).get("/api/snapshot", status=503)
