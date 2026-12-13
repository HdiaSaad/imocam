from datetime import datetime, timedelta

from imocam.__main__ import FULL_SCAN_EVERY, needs_full_scan


def test_full_scan_at_start_then_hourly():
    t0 = datetime(2026, 12, 4, 12, 0)
    assert needs_full_scan(None, t0)
    assert not needs_full_scan(t0, t0 + timedelta(minutes=30))
    assert needs_full_scan(t0, t0 + FULL_SCAN_EVERY)


def test_full_scan_while_backlog_remains():
    t0 = datetime(2026, 12, 4, 12, 0)
    assert needs_full_scan(t0, t0 + timedelta(minutes=5), backlog=3)
    assert not needs_full_scan(t0, t0 + timedelta(minutes=5), backlog=0)


def test_listen_addresses():
    from imocam.__main__ import listen_addresses
    from imocam.config import Config
    assert listen_addresses(Config(camera_ip="x", password="p")) == "127.0.0.1:8765"
    # the LAN socket is LanListener's job (it follows the lan_access switch)
    assert listen_addresses(Config(camera_ip="x", password="p", lan_ip="192.168.1.9",
                                   web_password="long enough pw")) == "127.0.0.1:8765"


def test_make_control_refuses_wrong_mac(tmp_path, monkeypatch):
    import pytest
    from imocam import __main__ as m
    from imocam.config import Config
    from imocam.control import ControlError
    from imocam.state import ServiceState
    built = []
    monkeypatch.setattr(m, "ip_matches_mac", lambda *a, **k: False)
    monkeypatch.setattr(m, "DahuaClient", lambda *a, **k: built.append(a))
    ctl = m.make_control(Config(camera_ip="192.168.1.12", password="p", data_dir=tmp_path,
                                camera_mac="02-00-5e-10-20-30"), ServiceState(), watchdog=False)
    with pytest.raises(ControlError):
        ctl.light_state()
    assert built == []  # the password never left


def test_sync_loop_reads_settings_each_cycle(tmp_path, monkeypatch):
    import threading
    import imocam.__main__ as m
    from imocam.config import Config
    from imocam.settings import Settings
    from imocam.state import ServiceState
    settings = Settings(Config(camera_ip="192.168.1.12", password="pw", data_dir=tmp_path))
    stop, seen, waits = threading.Event(), [], []

    def fake_cycle(factory, index, cfg, state, now, **kw):
        seen.append(cfg.disk_cap_gb)
        if len(seen) == 1:
            settings.update({"disk_cap_gb": 33, "poll_seconds": 45})
    monkeypatch.setattr(m, "run_cycle", fake_cycle)

    class Stop:
        def is_set(self):
            return len(seen) >= 2

        def wait(self, s):
            waits.append(s)
    m.sync_loop(settings, None, ServiceState(), Stop())
    assert seen == [10, 33] and waits == [45, 45]


def test_web_server_has_threads_for_live_viewers():
    # Each live viewer holds a server thread for the whole stream.
    from imocam.__main__ import WEB_THREADS
    assert WEB_THREADS >= 32


def test_shutdown_stops_everything():
    import threading
    from imocam.__main__ import shutdown
    calls = []

    class Rec:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, attr):
            return lambda: calls.append((self.name, attr))
    stop = threading.Event()
    shutdown(stop, Rec("hub"), Rec("tray"), Rec("server"), hard_exit_after=None)
    assert stop.is_set()
    assert calls == [("hub", "stop_all"), ("tray", "stop"), ("server", "close")]


def test_wait_lock_option():
    from imocam.__main__ import parse_args
    assert parse_args([]).wait_lock == 0
    assert parse_args(["--wait-lock", "20"]).wait_lock == 20


def test_make_server_builds_a_real_server():
    from imocam.__main__ import make_server
    from imocam.config import Config
    server = make_server(lambda environ, start: [], Config(camera_ip="x", password="p", web_port=0))
    server.close()


def test_show_option():
    from imocam.__main__ import parse_args
    assert parse_args([]).show is False
    assert parse_args(["--show"]).show is True


def test_shutdown_runs_extra_steps_after_server():
    import threading
    from imocam.__main__ import shutdown
    calls = []

    class Rec:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, attr):
            return lambda: calls.append((self.name, attr))

    def boom():
        calls.append("boom")
        raise RuntimeError("x")
    shutdown(threading.Event(), Rec("hub"), Rec("tray"), Rec("server"), hard_exit_after=None,
             extra=(boom, lambda: calls.append("window")))
    assert calls[-3:] == [("server", "close"), "boom", "window"]


def _config_file(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f'[camera]\nip = "192.168.1.12"\npassword = "pw"\n'
                 f'[imocam]\ndata_dir = "{(tmp_path / "data").as_posix()}"\n', encoding="utf-8")
    return str(p)


def test_second_launch_shows_the_running_window(tmp_path, monkeypatch):
    from imocam import __main__ as m
    asked = []
    monkeypatch.setattr(m, "acquire_instance_lock", lambda d: None)
    monkeypatch.setattr(m, "request_show", lambda port: asked.append(port) or True)
    assert m.main(["--config", _config_file(tmp_path), "--show"]) == 0
    assert asked == [8765]


def test_second_launch_when_running_imocam_does_not_answer(tmp_path, monkeypatch):
    from imocam import __main__ as m
    monkeypatch.setattr(m, "acquire_instance_lock", lambda d: None)
    monkeypatch.setattr(m, "request_show", lambda port: False)
    assert m.main(["--config", _config_file(tmp_path)]) == 1


def test_stuck_imocam_is_reported_to_the_owner(tmp_path, monkeypatch):
    from imocam import __main__ as m
    told = []
    monkeypatch.setattr(m, "acquire_instance_lock", lambda d: None)
    monkeypatch.setattr(m, "request_show", lambda port: False)
    monkeypatch.setattr(m, "tell", told.append)
    assert m.main(["--config", _config_file(tmp_path), "--show"]) == 1
    assert len(told) == 1 and "Redémarrer" in told[0]


def test_tell_uses_a_message_box_without_console(monkeypatch):
    from imocam import __main__ as m
    boxes = []
    monkeypatch.setattr(m.sys, "stdout", None)
    monkeypatch.setattr(m, "_message_box", boxes.append)
    m.tell("hello")
    assert boxes == ["hello"]
