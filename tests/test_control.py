import copy

import pytest

from imocam.control import CameraControl, ControlError, light_is_on
from imocam.dahua import CameraError


def light(kind, mode="Auto", pct=0):
    return {"Correction": 50, "LightType": kind, "Mode": mode, "PercentOfMaxBrightness": pct,
            "Sensitive": 3}


def lighting():
    return [[light("InfraredLight"), light("WhiteLight", pct=100), light("AIMixLight")]
            for _ in range(3)]


SCHEME = [{"LightingMode": "AIMode"}] * 3
MOTION = {"Enable": True, "Level": 3, "EventHandler": {
    "RecordEnable": True, "RecordLatch": 10,
    "LightingLink": {"Enable": False, "FilckerIntevalTime": 5, "FilckerLightType": "WhiteLight",
                     "FilckerTimes": 5}}}


class FakeCam:
    def __init__(self, configs=None, fail_times=0):
        self.configs = configs if configs is not None else {
            "LightingScheme": copy.deepcopy(SCHEME), "Lighting_V2": lighting(),
            "MotionDetect": copy.deepcopy(MOTION), "LeSmartTrack": {"Enable": False}}
        self.sets, self.ptz_calls, self.fail_times, self.closed = [], [], fail_times, False

    def _maybe_fail(self):
        if self.fail_times:
            self.fail_times -= 1
            raise CameraError("dropped")

    def get_config(self, name):
        self._maybe_fail()
        if name not in self.configs:
            raise CameraError(f"{name}: read failed")  # what the SDK does for unknown names
        return copy.deepcopy(self.configs[name])

    def set_config(self, name, table):
        self._maybe_fail()
        self.sets.append(name)
        self.configs[name] = copy.deepcopy(table)

    def ptz(self, command, speed, stop):
        self._maybe_fail()
        self.ptz_calls.append((command, speed, stop))

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(tmp_path, cam=None, clock=None):
    cam = cam or FakeCam()
    return CameraControl(lambda: cam, tmp_path, clock=clock or Clock()), cam


def whites(cam):
    return [l["Mode"] for p in cam.configs["Lighting_V2"] for l in p if l["LightType"] == "WhiteLight"]


# --- lighting ------------------------------------------------------------------

def test_light_on_saves_then_switches(tmp_path):
    ctl, cam = make(tmp_path)
    assert ctl.light_state() == {"on": False, "detection": False, "tracking": False}
    ctl.light_on()
    assert all(s["LightingMode"] == "WhiteMode" for s in cam.configs["LightingScheme"])
    assert whites(cam) == ["Manual"] * 3
    others = [l for p in cam.configs["Lighting_V2"] for l in p if l["LightType"] != "WhiteLight"]
    assert all(l["Mode"] == "Auto" for l in others)
    assert (tmp_path / "run" / "light_restore.json").exists()
    assert ctl.light_state()["on"] is True


def test_light_off_restores_exactly(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.light_on()
    ctl.light_off()
    assert cam.configs["LightingScheme"] == SCHEME and cam.configs["Lighting_V2"] == lighting()
    assert not (tmp_path / "run" / "light_restore.json").exists()
    assert ctl.light_state()["on"] is False


def test_light_off_after_restart_uses_saved_file(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.light_on()
    ctl2, _ = make(tmp_path, cam)
    ctl2.light_off()
    assert cam.configs["LightingScheme"] == SCHEME and cam.configs["Lighting_V2"] == lighting()


def test_light_on_twice_keeps_first_saved_state(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.light_on()
    ctl.light_on()
    ctl.light_off()
    assert cam.configs["LightingScheme"] == SCHEME and whites(cam) == ["Auto"] * 3


def test_light_off_without_file_uses_fallback(tmp_path):
    cam = FakeCam()
    cam.configs["LightingScheme"] = [{"LightingMode": "WhiteMode"}] * 3
    for p in cam.configs["Lighting_V2"]:
        for l in p:
            if l["LightType"] == "WhiteLight":
                l["Mode"] = "Manual"
    ctl, _ = make(tmp_path, cam)
    assert ctl.light_state()["on"] is True  # switched on from the IMOU app
    ctl.light_off()
    assert cam.configs["LightingScheme"] == SCHEME and whites(cam) == ["Auto"] * 3


def test_light_is_on_needs_both():
    lit = lighting()
    for p in lit:
        for l in p:
            if l["LightType"] == "WhiteLight":
                l["Mode"] = "Manual"
    assert light_is_on([{"LightingMode": "WhiteMode"}] * 3, lit)
    assert not light_is_on(SCHEME, lit)
    assert not light_is_on([{"LightingMode": "WhiteMode"}] * 3, lighting())


def test_detection_toggle_touches_only_enable(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.set_detection_light(True)
    expected = copy.deepcopy(MOTION)
    expected["EventHandler"]["LightingLink"]["Enable"] = True
    assert cam.configs["MotionDetect"] == expected
    assert ctl.light_state()["detection"] is True
    ctl.set_detection_light(False)
    assert cam.configs["MotionDetect"] == MOTION


# --- motion tracking -----------------------------------------------------------

def test_light_state_reports_tracking(tmp_path):
    ctl, cam = make(tmp_path)
    cam.configs["LeSmartTrack"] = {"Enable": True}
    assert ctl.light_state()["tracking"] is True


def test_tracking_unknown_when_camera_lacks_it(tmp_path):
    ctl, cam = make(tmp_path)
    del cam.configs["LeSmartTrack"]
    assert ctl.light_state() == {"on": False, "detection": False, "tracking": None}


def test_imocam_has_no_way_to_switch_tracking():
    # The camera refuses LeSmartTrack writes from the local account
    # ("Authority:check failure"): tracking is switched in the IMOU app only.
    assert not hasattr(CameraControl, "set_tracking")


def test_reconnects_once_then_errors(tmp_path):
    opened = []

    def open_client():
        cam = FakeCam(fail_times=1 if not opened else 0)
        opened.append(cam)
        return cam
    ctl = CameraControl(open_client, tmp_path, clock=Clock())
    assert ctl.light_state()["on"] is False  # first client failed, second worked
    assert len(opened) == 2 and opened[0].closed

    def always_down():
        raise CameraError("unreachable")
    ctl2 = CameraControl(always_down, tmp_path, clock=Clock())
    with pytest.raises(ControlError):
        ctl2.light_state()


# --- moves -----------------------------------------------------------------------

def test_move_starts_once_and_confirms(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.move("left")
    ctl.move("left")
    assert cam.ptz_calls == [(2, 3, False)]


def test_new_direction_stops_previous(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.move("left")
    ctl.move("up")
    assert cam.ptz_calls == [(2, 3, False), (2, 3, True), (0, 3, False)]


def test_stop(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.move("left")
    ctl.move(None)
    ctl.move(None)
    assert cam.ptz_calls == [(2, 3, False), (2, 3, True)]


def test_deadman_stops_after_1_5s(tmp_path):
    clock = Clock()
    ctl, cam = make(tmp_path, clock=clock)
    ctl.move("right")
    clock.t = 1.0
    ctl.move("right")  # confirmation from the page
    clock.t = 2.4
    ctl.watchdog_tick()
    assert cam.ptz_calls == [(3, 3, False)]
    clock.t = 2.6
    ctl.watchdog_tick()
    assert cam.ptz_calls == [(3, 3, False), (3, 3, True)]
    ctl.watchdog_tick()
    assert len(cam.ptz_calls) == 2


def test_unknown_direction(tmp_path):
    ctl, _ = make(tmp_path)
    with pytest.raises(ValueError):
        ctl.move("diagonal")


def test_failed_start_does_not_leave_a_move_pending(tmp_path):
    ctl = CameraControl(lambda: (_ for _ in ()).throw(CameraError("down")), tmp_path, clock=Clock())
    with pytest.raises(ControlError):
        ctl.move("left")
    ctl.watchdog_tick()  # nothing to stop, no exception


# --- final review fixes --------------------------------------------------------------

def test_confirm_never_starts_a_move(tmp_path):
    # a late confirmation (out of order, after release) must not restart the camera
    ctl, cam = make(tmp_path)
    ctl.move("up")
    ctl.move(None)
    ctl.move("up", confirm=True)
    assert cam.ptz_calls == [(0, 3, False), (0, 3, True)]


def test_two_viewers_latest_wins(tmp_path):
    ctl, cam = make(tmp_path)
    ctl.move("up")            # viewer A
    ctl.move("left")          # viewer B takes over
    ctl.move("up", confirm=True)  # A's confirmation: ignored
    assert cam.ptz_calls == [(0, 3, False), (0, 3, True), (2, 3, False)]


def test_fail_fast_after_camera_error(tmp_path):
    clock, opens = Clock(), []

    def down():
        opens.append(1)
        raise CameraError("unreachable")
    ctl = CameraControl(down, tmp_path, clock=clock)
    with pytest.raises(ControlError):
        ctl.light_state()
    assert len(opens) == 2
    with pytest.raises(ControlError):
        ctl.light_state()
    assert len(opens) == 2  # no new login attempt for a few seconds
    clock.t = 5.1
    with pytest.raises(ControlError):
        ctl.light_state()
    assert len(opens) == 4


def test_busy_camera_answers_instead_of_queueing(tmp_path):
    import threading
    ctl, _ = make(tmp_path)
    ctl._busy_timeout = 0.05
    held, release = threading.Event(), threading.Event()

    def hold():
        with ctl._lock:
            held.set()
            release.wait(2)
    t = threading.Thread(target=hold)
    t.start()
    held.wait(1)
    try:
        with pytest.raises(ControlError, match="occupée"):
            ctl.light_state()
    finally:
        release.set()
        t.join()


class FlakyStops(FakeCam):
    def __init__(self, failing_stops):
        super().__init__()
        self.failing_stops = failing_stops

    def ptz(self, command, speed, stop):
        if stop and self.failing_stops:
            self.failing_stops -= 1
            raise CameraError("wifi drop")
        super().ptz(command, speed, stop)


def test_failed_watchdog_stop_is_retried(tmp_path):
    clock, cam = Clock(), FlakyStops(failing_stops=2)
    ctl, _ = make(tmp_path, cam, clock)
    ctl.move("right")
    clock.t = 2.0
    ctl.watchdog_tick()  # both stop attempts fail
    assert (3, 3, True) not in cam.ptz_calls
    clock.t = 7.5  # after the fail-fast pause
    ctl.watchdog_tick()
    assert cam.ptz_calls[-1] == (3, 3, True)
    ctl.watchdog_tick()
    assert cam.ptz_calls.count((3, 3, True)) == 1


def test_pending_stop_gives_up_after_30s(tmp_path):
    clock, cam = Clock(), FlakyStops(failing_stops=10 ** 6)
    ctl, _ = make(tmp_path, cam, clock)
    ctl.move("right")
    clock.t = 2.0
    ctl.watchdog_tick()
    clock.t = 40.0
    ctl.watchdog_tick()
    assert ctl._pending_stop is None


def test_light_off_when_already_off_without_file_changes_nothing(tmp_path):
    cam = FakeCam()
    cam.configs["LightingScheme"] = [{"LightingMode": "InfraredMode"}] * 3  # owner's own choice
    ctl, _ = make(tmp_path, cam)
    ctl.light_off()
    assert cam.sets == [] and cam.configs["LightingScheme"][0]["LightingMode"] == "InfraredMode"


# --- SD card (read only) -----------------------------------------------------------

class SdCam(FakeCam):
    def __init__(self, info):
        super().__init__()
        self.info = info

    def query_info(self, method):
        assert method == "storage.getDeviceAllInfo"
        return self.info


def test_sd_card_reports_size_and_state(tmp_path):
    info = {"info": [{"Name": "/dev/mmc0", "State": "Success", "Detail": [
        {"Path": "/mnt/sd", "TotalBytes": 15544451072, "UsedBytes": 4654891008, "IsError": False}]}]}
    ctl, cam = make(tmp_path, SdCam(info))
    assert ctl.sd_card() == {"present": True, "ok": True, "total": 15544451072, "used": 4654891008}
    assert cam.sets == []


def test_sd_card_missing_or_faulty(tmp_path):
    ctl, _ = make(tmp_path, SdCam({"info": []}))
    assert ctl.sd_card() == {"present": False, "ok": False, "total": 0, "used": 0}
    bad = {"info": [{"State": "Error", "Detail": [{"TotalBytes": 10, "UsedBytes": 1, "IsError": True}]}]}
    ctl, _ = make(tmp_path, SdCam(bad))
    assert ctl.sd_card()["ok"] is False


def test_recent_clips_lists_without_writing(tmp_path):
    from datetime import datetime
    calls = []

    class Q(FakeCam):
        def query(self, start, end):
            calls.append((start, end))
            return ["clip"]
    ctl, cam = make(tmp_path, Q())
    a, b = datetime(2026, 12, 5, 2), datetime(2026, 12, 5, 3)
    assert ctl.recent_clips(a, b) == ["clip"] and calls == [(a, b)] and cam.sets == []


# --- camera settings panel -----------------------------------------------------

SMART = {"Enable": False, "Sensitivity": "High", "ObjectTypes": {"Human": False, "Vehicle": False},
         "EventHandler": {"LightingLink": {"Enable": False}, "VoiceEnable": False}}


def encode(main_gop=48, sub_gop=60, main_codec="H.265"):
    return [{"MainFormat": [{"Video": {"Compression": main_codec, "FPS": 12, "GOP": main_gop,
                                       "BitRate": 1536}, "AudioEnable": False},
                            {"Video": {"Compression": main_codec, "FPS": 12, "GOP": main_gop}}],
             "ExtraFormat": [{"Video": {"FPS": 15, "GOP": sub_gop, "BitRate": 512}},
                             {"Video": {"FPS": 15, "GOP": sub_gop}}],
             "SnapFormat": [{"Video": {"Width": 1920}}]}]


def settings_cam():
    cam = FakeCam()
    cam.configs.update({"SmartMotionDetect": copy.deepcopy(SMART), "LightGlobal": {"Enable": True},
                        "Encode": encode()})
    return cam


def test_camera_settings_read(tmp_path):
    ctl, _ = make(tmp_path, settings_cam())
    assert ctl.camera_settings() == {"human": False, "vehicle": False, "led": True,
                                     "fast_live": False, "h264": False}


def test_human_vehicle_enable_follows_either(tmp_path):
    ctl, cam = make(tmp_path, settings_cam())
    ctl.set_camera_setting("human", True)
    ctl.set_camera_setting("vehicle", True)
    ctl.set_camera_setting("human", False)
    smart = cam.configs["SmartMotionDetect"]
    assert smart["Enable"] is True and smart["ObjectTypes"] == {"Human": False, "Vehicle": True}
    assert smart["Sensitivity"] == "High" and smart["EventHandler"] == SMART["EventHandler"]
    ctl.set_camera_setting("vehicle", False)
    assert cam.configs["SmartMotionDetect"] == SMART
    assert ctl.camera_settings()["human"] is False


def test_led_toggle_keeps_other_keys(tmp_path):
    ctl, cam = make(tmp_path, settings_cam())
    cam.configs["LightGlobal"] = {"Enable": True, "Other": 3}
    ctl.set_camera_setting("led", False)
    assert cam.configs["LightGlobal"] == {"Enable": False, "Other": 3}
    assert ctl.camera_settings()["led"] is False


def test_fast_live_sets_gop_to_fps_and_back(tmp_path):
    ctl, cam = make(tmp_path, settings_cam())
    ctl.set_camera_setting("fast_live", True)
    assert cam.configs["Encode"] == encode(main_gop=12, sub_gop=15)
    assert ctl.camera_settings()["fast_live"] is True
    ctl.set_camera_setting("fast_live", False)
    assert cam.configs["Encode"] == encode()  # back to 4 s: 48 @ 12 fps, 60 @ 15 fps


def test_unknown_camera_setting_rejected(tmp_path):
    ctl, cam = make(tmp_path, settings_cam())
    with pytest.raises(ValueError):
        ctl.set_camera_setting("siren", True)
    assert cam.sets == []


def test_h264_switches_the_hd_stream_and_back(tmp_path):
    ctl, cam = make(tmp_path, settings_cam())
    ctl.set_camera_setting("h264", True)
    assert cam.configs["Encode"] == encode(main_codec="H.264")  # same bitrate, sub untouched
    assert ctl.camera_settings()["h264"] is True
    ctl.set_camera_setting("h264", False)
    assert cam.configs["Encode"] == encode()
