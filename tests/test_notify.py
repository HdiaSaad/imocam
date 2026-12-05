from datetime import datetime, timedelta

from imocam.dahua import CameraError
from imocam.models import RemoteClip
from imocam.notify import DetectionWatcher, toast_script

T0 = datetime(2026, 12, 5, 2, 0, 0)


def clip(sec, name=None):
    start = T0 + timedelta(seconds=sec)
    return RemoteClip(sd_path=name or f"/mnt/sd/{sec}.dav", start=start,
                      end=start + timedelta(seconds=40), size_kb=1, rec_type=2)


class World:
    def __init__(self):
        self.now, self.clips, self.on, self.sent, self.queries, self.fail = T0, [], True, [], [], False

    def list_recent(self, start, end):
        self.queries.append((start, end))
        if self.fail:
            raise CameraError("down")
        return [c for c in self.clips if start <= c.start <= end]

    def watcher(self):
        return DetectionWatcher(self.list_recent, self.sent.append, lambda: self.on,
                                clock=lambda: self.now)


def test_notifies_each_new_detection_once():
    w = World()
    d = w.watcher()
    d.tick()
    w.clips.append(clip(30))
    w.now = T0 + timedelta(seconds=90)
    d.tick()
    d.tick()
    assert [c.sd_path for c in w.sent] == ["/mnt/sd/30.dav"]


def test_no_flood_of_old_clips_when_switched_on():
    w = World()
    w.clips = [clip(-600), clip(-60)]  # recorded before the box was ticked
    w.on = False
    d = w.watcher()
    d.tick()
    assert w.queries == []  # off: the camera is not asked anything
    w.on = True
    d.tick()
    w.clips.append(clip(10))
    w.now = T0 + timedelta(seconds=60)
    d.tick()
    assert [c.sd_path for c in w.sent] == ["/mnt/sd/10.dav"]


def test_switching_off_then_on_does_not_replay():
    w = World()
    d = w.watcher()
    d.tick()
    w.on = False
    w.clips.append(clip(20))
    w.now = T0 + timedelta(seconds=60)
    d.tick()
    w.on = True
    w.now = T0 + timedelta(seconds=120)
    d.tick()
    assert w.sent == []


def test_camera_error_is_skipped_and_catches_up():
    w = World()
    d = w.watcher()
    d.tick()
    w.fail = True
    w.clips.append(clip(15))
    w.now = T0 + timedelta(seconds=30)
    d.tick()
    w.fail = False
    w.now = T0 + timedelta(seconds=45)
    d.tick()
    assert [c.sd_path for c in w.sent] == ["/mnt/sd/15.dav"]


def test_window_looks_back_a_few_minutes():
    w = World()
    d = w.watcher()
    d.tick()
    start, end = w.queries[-1]
    assert end == T0 and timedelta(minutes=2) <= end - start <= timedelta(minutes=15)


def test_toast_script_escapes_text():
    s = toast_script("Mouvement <détecté> & \"x\" 'y'", "02:33:01", "http://127.0.0.1:8765/#enregistrements")
    assert "&lt;détecté&gt; &amp;" in s and "<détecté>" not in s
    assert "'y'" not in s  # single quotes doubled inside the PowerShell string
    assert 'launch="http://127.0.0.1:8765/#enregistrements"' in s
    assert 'activationType="protocol"' in s
