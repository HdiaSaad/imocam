import queue
import time

from imocam import live
from imocam.config import Config
from imocam.live import LiveBusy, LiveLimiter, LiveRelay, RelayHub, live_command, probe_codec
from tests.fmp4_helpers import INIT, frag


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


# ---- shared relay -------------------------------------------------------------------

class FakeProc:
    """ffmpeg stand-in: serves pushed chunks, b"" = end of output."""

    def __init__(self, chunks=()):
        self.stdout = self
        self.q = queue.Queue()
        for c in chunks:
            self.q.put(c)
        self.killed = False

    def read1(self, n):
        return self.q.get()

    def kill(self):
        self.killed = True
        self.q.put(b"")

    def poll(self):
        return 0 if self.killed else None

    def wait(self, timeout=None):
        return 0


class FakePopen:
    def __init__(self, make=lambda: FakeProc([INIT])):
        self.make, self.procs = make, []

    def __call__(self, *a, **k):
        self.procs.append(self.make())
        return self.procs[-1]


def wait_until(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


FRAGS = [frag(True, 1), frag(False, 2), frag(False, 3), frag(True, 4), frag(False, 5)]


def take(gen, n):
    return [next(gen) for _ in range(n)]


def test_second_viewer_shares_one_ffmpeg():
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    a, b = relay.subscribe(), relay.subscribe()
    assert take(a, 2) == [INIT, FRAGS[0]] and take(b, 2) == [INIT, FRAGS[0]]
    assert len(popen.procs) == 1
    relay.stop()


def test_late_viewer_starts_at_last_keyframe():
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    a = relay.subscribe()
    assert take(a, 2) == [INIT, FRAGS[0]]
    for f in FRAGS[1:]:
        popen.procs[0].q.put(f)
    assert take(a, 4) == FRAGS[1:]
    b = relay.subscribe()
    assert take(b, 3) == [INIT, FRAGS[3], FRAGS[4]]
    relay.stop()


def test_fragments_before_first_keyframe_are_skipped():
    popen = FakePopen(lambda: FakeProc([INIT, frag(False, 9), FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    assert take(relay.subscribe(), 2) == [INIT, FRAGS[0]]
    relay.stop()


def test_viewer_back_within_grace_reuses_ffmpeg():
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen, grace_s=0.3)
    a = relay.subscribe()
    take(a, 2)
    a.close()
    time.sleep(0.05)
    b = relay.subscribe()
    assert take(b, 2) == [INIT, FRAGS[0]]
    time.sleep(0.4)  # the cancelled grace timer must not kill it
    assert len(popen.procs) == 1 and not popen.procs[0].killed
    relay.stop()


def test_ffmpeg_stops_after_grace():
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen, grace_s=0.05)
    a = relay.subscribe()
    take(a, 2)
    a.close()
    wait_until(lambda: popen.procs[0].killed and not relay.running)
    take(relay.subscribe(), 2)
    assert len(popen.procs) == 2
    relay.stop()


def test_camera_unreachable_ends_quickly():
    popen = FakePopen(lambda: FakeProc([b""]))
    relay = LiveRelay(["ffmpeg"], popen=popen, start_timeout=0.5)
    t0 = time.monotonic()
    assert list(relay.subscribe()) == []
    assert time.monotonic() - t0 < 1.0
    assert list(relay.subscribe()) == [] and len(popen.procs) == 2


def test_start_timeout_when_camera_sends_nothing():
    popen = FakePopen(lambda: FakeProc([INIT]))  # connected, never a keyframe
    relay = LiveRelay(["ffmpeg"], popen=popen, start_timeout=0.2, grace_s=0.05)
    assert list(relay.subscribe()) == []
    wait_until(lambda: popen.procs[0].killed)


def test_ffmpeg_death_ends_all_viewers():
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    a, b = relay.subscribe(), relay.subscribe()
    take(a, 2), take(b, 2)
    popen.procs[0].q.put(b"")  # camera gone: ffmpeg exits
    assert list(a) == [] and list(b) == []
    wait_until(lambda: not relay.running)


def test_slow_viewer_dropped_others_continue(monkeypatch):
    monkeypatch.setattr(live, "VIEWER_QUEUE_MAX", 2)
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    a, b = relay.subscribe(), relay.subscribe()
    take(a, 2), take(b, 2)
    proc = popen.procs[0]
    more = FRAGS[1:] + [frag(False, 6), frag(False, 7)]  # > a's cached start + 2
    for f in more:  # b keeps up, a never reads
        proc.q.put(f)
        assert next(b) == f
    assert len(list(a)) <= 4  # what was queued before the drop, then the end
    relay.stop()


class FakeRelay:
    def __init__(self, command):
        self.command, self.stopped = command, False

    def subscribe(self):
        yield b"x"

    def stop(self):
        self.stopped = True


def test_hub_one_relay_per_quality():
    made = []
    hub = RelayHub(make_relay=lambda cmd, name: made.append(FakeRelay(cmd)) or made[-1],
                   probe=lambda cfg, q: "hevc")
    cfg = Config(camera_ip="192.168.1.18", password="pw")
    for q in ("sub", "sub", "main"):
        assert list(hub.stream(cfg, q)) == [b"x"]
    assert len(made) == 2


def test_hub_replaces_relay_when_ip_changes():
    made = []
    hub = RelayHub(make_relay=lambda cmd, name: made.append(FakeRelay(cmd)) or made[-1],
                   probe=lambda cfg, q: "hevc")
    list(hub.stream(Config(camera_ip="192.168.1.18", password="pw"), "sub"))
    list(hub.stream(Config(camera_ip="192.168.1.20", password="pw"), "sub"))
    assert len(made) == 2 and made[0].stopped and not made[1].stopped
    assert any("192.168.1.20" in a for a in made[1].command)


def test_long_gop_does_not_drop_new_viewer(monkeypatch):
    # The cached GOP is not "lag": a viewer joining a long GOP must keep receiving.
    monkeypatch.setattr(live, "VIEWER_QUEUE_MAX", 2)
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen)
    a = relay.subscribe()
    take(a, 2)
    for f in FRAGS[1:3]:
        popen.procs[0].q.put(f)
        assert next(a) == f
    b = relay.subscribe()
    assert next(b) == INIT  # joined; the cached GOP is still queued for b
    late = frag(False, 7)
    popen.procs[0].q.put(late)
    assert next(a) == late
    assert take(b, 4) == [*FRAGS[:3], late]
    relay.stop()


def test_gop_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(live, "GOP_MAX", 3)
    popen = FakePopen(lambda: FakeProc([INIT, FRAGS[0]]))
    relay = LiveRelay(["ffmpeg"], popen=popen, start_timeout=0.3)
    a = relay.subscribe()
    take(a, 2)
    for f in FRAGS[1:3]:
        popen.procs[0].q.put(f)
        next(a)
    popen.procs[0].q.put(frag(False, 8))  # 4th fragment without a keyframe: cache dropped
    next(a)
    assert list(relay.subscribe()) == []  # nothing to start on until the next keyframe
    relay.stop()


def test_start_timeout_kills_ffmpeg_at_once():
    popen = FakePopen(lambda: FakeProc([INIT]))  # connected, never a keyframe
    relay = LiveRelay(["ffmpeg"], popen=popen, start_timeout=0.2, grace_s=60)
    assert list(relay.subscribe()) == []
    wait_until(lambda: popen.procs[0].killed and not relay.running, timeout=1.0)


def test_hub_stop_all_stops_every_relay():
    made = []
    hub = RelayHub(make_relay=lambda cmd, name: made.append(FakeRelay(cmd)) or made[-1],
                   probe=lambda cfg, q: "hevc")
    cfg = Config(camera_ip="192.168.1.18", password="pw")
    list(hub.stream(cfg, "sub")), list(hub.stream(cfg, "main"))
    hub.stop_all()
    assert len(made) == 2 and all(r.stopped for r in made)


def test_bsf_follows_the_codec():
    cfg = Config(camera_ip="192.168.1.12", password="pw")
    main = live_command(cfg, "main", "h264")
    assert main[main.index("-bsf:v") + 1] == "h264_metadata"


def test_probe_codec_reads_ffprobe():
    cfg = Config(camera_ip="192.168.1.12", password="pw")
    calls = []

    class Out:
        def __init__(self, text):
            self.stdout = text

    def run(text):
        return lambda cmd, **kw: calls.append(cmd) or Out(text)
    assert probe_codec(cfg, "main", run=run("h264\n")) == "h264"
    assert probe_codec(cfg, "main", run=run("hevc\n")) == "hevc"
    assert calls[0][0].endswith("ffprobe.exe")
    calls.clear()
    assert probe_codec(cfg, "sub", run=run("hevc")) == "h264" and calls == []


def test_probe_codec_falls_back_when_ffprobe_fails():
    def run(cmd, **kw):
        raise OSError("no ffprobe")
    assert probe_codec(Config(camera_ip="x", password="p"), "main", run=run) == "hevc"


class EmptyRelay(FakeRelay):
    def subscribe(self):
        return iter(())


def test_hub_uses_the_probed_codec_once():
    made, probes = [], []
    hub = RelayHub(make_relay=lambda cmd, name: made.append(FakeRelay(cmd)) or made[-1],
                   probe=lambda cfg, q: probes.append(q) or "h264")
    cfg = Config(camera_ip="192.168.1.18", password="pw")
    list(hub.stream(cfg, "main")), list(hub.stream(cfg, "main"))
    assert probes == ["main"] and "h264_metadata" in made[0].command and len(made) == 1


def test_hub_probes_again_after_an_empty_stream():
    made, answers = [], ["hevc", "h264"]
    relays = [EmptyRelay, FakeRelay]
    hub = RelayHub(make_relay=lambda cmd, name: made.append(relays[len(made)](cmd)) or made[-1],
                   probe=lambda cfg, q: answers.pop(0))
    cfg = Config(camera_ip="192.168.1.18", password="pw")
    assert list(hub.stream(cfg, "main")) == []        # camera switched to H.264: ffmpeg fails
    assert list(hub.stream(cfg, "main")) == [b"x"]    # probed again, new command
    assert "h264_metadata" in made[1].command and made[0].stopped


def test_forget_codecs_makes_the_next_stream_probe():
    probes = []
    hub = RelayHub(make_relay=lambda cmd, name: FakeRelay(cmd),
                   probe=lambda cfg, q: probes.append(q) or "hevc")
    cfg = Config(camera_ip="192.168.1.18", password="pw")
    list(hub.stream(cfg, "main"))
    hub.forget_codecs()
    list(hub.stream(cfg, "main"))
    assert probes == ["main", "main"]
