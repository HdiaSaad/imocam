from imocam import live
from imocam.config import Config
from imocam.live import LiveBusy, LiveLimiter, live_command


def test_live_command_copies_without_reencode():
    cmd = live_command(Config(camera_ip="192.168.1.12", password="a@b"), "sub")
    joined = " ".join(cmd)
    assert "rtsp://admin:a%40b@192.168.1.12:554/cam/realmonitor?channel=1&subtype=1" in cmd
    assert cmd[cmd.index("-c:v") + 1] == "copy" and "-an" in cmd
    assert "empty_moov" in joined and cmd[-1] == "pipe:1"  # fragmented MP4 for streaming


def test_live_command_main_uses_subtype_0():
    cmd = live_command(Config(camera_ip="192.168.1.12", password="pw"), "main")
    assert any(a.endswith("subtype=0") for a in cmd)


def test_limiter_refuses_beyond_max():
    lim = LiveLimiter(max_viewers=1)
    with lim.slot():
        try:
            with lim.slot():
                raise AssertionError("second viewer should be refused")
        except LiveBusy:
            pass
    with lim.slot():  # released after the first viewer left
        pass


def test_stream_live_kills_ffmpeg_when_viewer_leaves(monkeypatch):
    class FakeProc:
        def __init__(self):
            self.stdout = self
            self.killed = False
            self.chunks = [b"a", b"b", b"c"]

        def read1(self, n):  # read() would wait for a full 64 KiB: latency
            return self.chunks.pop(0) if self.chunks else b""

        def poll(self):
            return None if not self.killed else 0

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    proc = FakeProc()
    monkeypatch.setattr(live.subprocess, "Popen", lambda *a, **k: proc)
    gen = live.stream_live(Config(camera_ip="x", password="p"), "sub", LiveLimiter())
    assert next(gen) == b"a"
    gen.close()  # browser disconnected
    assert proc.killed


def test_sub_stream_cleans_h264_parameter_sets():
    # This camera pads SPS/PPS with zero bytes; without h264_metadata the MP4 is unplayable.
    cmd = live_command(Config(camera_ip="192.168.1.12", password="pw"), "sub")
    assert cmd[cmd.index("-bsf:v") + 1] == "h264_metadata"
    main = live_command(Config(camera_ip="192.168.1.12", password="pw"), "main")
    assert main[main.index("-bsf:v") + 1] == "hevc_metadata"  # HD stream: RPS errors otherwise


def test_live_command_has_rtsp_io_timeout():
    # Without it, a camera that vanishes mid-stream blocks the read (and the viewer slot) forever.
    cmd = live_command(Config(camera_ip="192.168.1.12", password="pw"), "sub")
    assert cmd.index("-timeout") < cmd.index("-i") and cmd[cmd.index("-timeout") + 1] == "5000000"


def test_live_command_is_low_latency():
    # One fragment per frame and no input buffering: the browser can show each frame as
    # soon as it arrives instead of waiting for the next keyframe (~1.3 s on this camera).
    cmd = live_command(Config(camera_ip="192.168.1.12", password="pw"), "sub")
    i = cmd.index("-i")
    assert cmd[cmd.index("-fflags") + 1] == "nobuffer" and cmd.index("-fflags") < i
    assert "frag_every_frame" in cmd[cmd.index("-movflags") + 1]
