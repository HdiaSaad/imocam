"""imocam window: remembered geometry, and the second launch asking the running imocam."""
import urllib.error

from imocam.window import Geometry, load_geometry, on_screen, request_show, save_geometry


def test_geometry_roundtrip(tmp_path):
    g = Geometry(10, 20, 1280, 800, maximized=True)
    save_geometry(tmp_path / "window.json", g)
    assert load_geometry(tmp_path / "window.json") == g


def test_missing_or_corrupt_geometry_is_none(tmp_path):
    assert load_geometry(tmp_path / "nope.json") is None
    (tmp_path / "w.json").write_text("{not json")
    assert load_geometry(tmp_path / "w.json") is None
    (tmp_path / "w2.json").write_text('{"x": "a"}')
    assert load_geometry(tmp_path / "w2.json") is None


def test_on_screen_true_on_primary():
    assert on_screen(Geometry(100, 100, 1280, 800), [(0, 0, 1920, 1080)])


def test_on_screen_on_second_monitor():
    assert on_screen(Geometry(2000, 100, 1280, 800), [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)])


def test_off_screen_after_monitor_removed():
    assert not on_screen(Geometry(2500, 100, 1280, 800), [(0, 0, 1920, 1080)])


def test_title_bar_above_screen_is_off_screen():
    assert not on_screen(Geometry(100, -700, 1280, 800), [(0, 0, 1920, 1080)])


class Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_request_show_true_on_204():
    seen = []

    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), timeout))
        return Resp(204)
    assert request_show(8765, opener=opener) is True
    assert seen == [("http://127.0.0.1:8765/api/window/show", "POST", 3.0)]


def test_request_show_false_on_timeout():
    def opener(req, timeout):
        raise TimeoutError()
    assert request_show(8765, opener=opener) is False


def test_request_show_false_when_refused():
    def opener(req, timeout):
        raise urllib.error.URLError("refused")
    assert request_show(8765, opener=opener) is False
