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


class FakeWin:
    def __init__(self):
        self.calls = []
        self.x, self.y, self.width, self.height = 10, 10, 1280, 800

    def __getattr__(self, name):
        return lambda *a: self.calls.append(name)


def make_window(tmp_path, session_ending=lambda: False):
    from imocam.window import AppWindow
    w = AppWindow("http://127.0.0.1:8765/", tmp_path / "window.json",
                  session_ending=session_ending)
    w._window = FakeWin()
    return w


def test_close_is_cancelled_while_running(tmp_path):
    assert make_window(tmp_path)._on_closing() is False


def test_close_allowed_when_windows_shuts_down(tmp_path):
    assert make_window(tmp_path, session_ending=lambda: True)._on_closing() is True


def test_first_show_maximizes_without_restoring(tmp_path):
    save_geometry(tmp_path / "window.json", Geometry(10, 10, 1280, 800, maximized=True))
    w = make_window(tmp_path)
    w.show()
    assert w._window.calls == ["show", "maximize"]


def test_show_restores_a_minimized_window(tmp_path):
    w = make_window(tmp_path)
    w.show()
    w._on_minimized()
    w._window.calls.clear()
    w.show()
    assert w._window.calls == ["show", "restore"]


def test_show_does_not_unmaximize(tmp_path):
    w = make_window(tmp_path)
    w.show()
    w._on_maximized()
    w._window.calls.clear()
    w.show()
    assert w._window.calls == ["show"]


def test_reopening_right_after_closing_keeps_the_window(tmp_path):
    w = make_window(tmp_path)
    queued = []
    w._spawn = queued.append          # the hide runs later, on its own thread
    w.show()
    assert w._on_closing() is False   # owner clicks X
    w.show()                          # ...and "Ouvrir imocam" before the hide ran
    queued[0]()
    assert w.visible and "hide" not in w._window.calls


def test_closing_hides_the_window(tmp_path):
    w = make_window(tmp_path)
    queued = []
    w._spawn = queued.append
    w.show()
    w._on_closing()
    queued[0]()
    assert not w.visible and w._window.calls[-1] == "hide"


class FakeEvent(list):
    def __iadd__(self, fn):
        self.append(fn)
        return self


class FakeCore:
    def __init__(self):
        self.ContainsFullScreenElement = False
        self.ContainsFullScreenElementChanged = FakeEvent()


class FakeForm:
    def __init__(self):
        self.is_fullscreen, self.toggles = False, 0
        self.webview = type("W", (), {})()
        self.webview.CoreWebView2 = FakeCore()

    def toggle_fullscreen(self):
        self.toggles += 1
        self.is_fullscreen = not self.is_fullscreen


def test_page_full_screen_makes_the_window_full_screen(tmp_path):
    from imocam.window import hook_page_fullscreen
    form = FakeForm()
    core = form.webview.CoreWebView2
    assert hook_page_fullscreen(form) is True
    assert hook_page_fullscreen(form) is False     # hooked once only
    core.ContainsFullScreenElement = True          # page: requestFullscreen (button, double-click)
    core.ContainsFullScreenElementChanged[0](core, None)
    assert form.is_fullscreen
    core.ContainsFullScreenElement = False         # page: Échap / exitFullscreen
    core.ContainsFullScreenElementChanged[0](core, None)
    assert not form.is_fullscreen and form.toggles == 2
