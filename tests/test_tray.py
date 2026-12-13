from pathlib import Path

from imocam.state import ServiceState
from imocam.tray import Tray, icon_image, restart_argv


class Calls(list):
    def make(self, name):
        return lambda *a: self.append((name, *a))


def make_tray(online=True, notify=False):
    calls = Calls()
    state = ServiceState(camera_ip="192.168.1.18", camera_online=online)
    setting = {"notify": notify}

    def set_notify(v):
        setting["notify"] = v
        calls.append(("notify", v))
    tray = Tray("http://127.0.0.1:8765", state, lambda: setting["notify"], set_notify,
                restart=calls.make("restart"), quit=calls.make("quit"),
                open_url=calls.make("open"))
    return tray, calls


def test_tooltip_online_and_offline():
    assert make_tray(online=True)[0].tooltip() == "imocam — caméra en ligne · 192.168.1.18"
    assert make_tray(online=False)[0].tooltip() == "imocam — caméra injoignable"


def test_menu_entries_and_actions():
    tray, calls = make_tray()
    items = tray.items()
    assert [i.label for i in items] == ["Ouvrir imocam", "Notifications de détection", None,
                                        "Redémarrer", "Quitter"]
    assert items[0].default
    for i in items:
        if i.action:
            i.action()
    assert calls == [("open", "http://127.0.0.1:8765"), ("notify", True), ("restart",), ("quit",)]


def test_notify_item_mirrors_setting():
    tray, calls = make_tray(notify=True)
    item = tray.items()[1]
    assert item.checked()
    item.action()
    assert calls == [("notify", False)] and not item.checked()


def test_icon_colour_follows_camera():
    on, off = icon_image(True), icon_image(False)
    assert on.size == off.size == (64, 64)
    assert on.tobytes() != off.tobytes()


def test_restart_argv_uses_venv_pythonw(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.prefix", str(tmp_path))
    argv = restart_argv(Path("config.toml"))
    assert argv[0] == str(tmp_path / "Scripts" / "pythonw.exe")
    assert argv[1:4] == ["-m", "imocam", "--config"]
    assert Path(argv[4]).is_absolute() and argv[5:] == ["--wait-lock", "20"]


def test_restart_argv_show(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.prefix", str(tmp_path))
    assert restart_argv(Path("config.toml"), show=True)[-1] == "--show"
    assert "--show" not in restart_argv(Path("config.toml"))


def test_save_icon_writes_ico(tmp_path):
    from imocam.tray import save_icon
    save_icon(tmp_path / "sub" / "imocam.ico")
    assert (tmp_path / "sub" / "imocam.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
