"""imocam's own window (WebView2 through pywebview) showing the same page as the browser.

One window, created hidden; shown from the tray, a shortcut or a second launch; closing
it only hides it (imocam keeps syncing). Its size and position are kept in window.json.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)
DEFAULT_SIZE = (1280, 800)
MIN_SIZE = (800, 500)
TITLE_BAR = 40  # px of the window top that must stay on a screen to grab it


@dataclass(frozen=True)
class Geometry:
    x: int
    y: int
    width: int
    height: int
    maximized: bool = False


def load_geometry(path: Path) -> Geometry | None:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        g = Geometry(**raw)
        if not all(isinstance(v, int) and not isinstance(v, bool)
                   for v in (g.x, g.y, g.width, g.height)):
            return None
        return g
    except (OSError, ValueError, TypeError):
        return None


def save_geometry(path: Path, g: Geometry) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(g)), encoding="utf-8")
    os.replace(tmp, path)


def on_screen(g: Geometry, screens: list[tuple[int, int, int, int]]) -> bool:
    """True if at least 100 px of the title bar lies on one of the screens."""
    for sx, sy, sw, sh in screens:
        overlap_w = min(g.x + g.width, sx + sw) - max(g.x, sx)
        overlap_h = min(g.y + TITLE_BAR, sy + sh) - max(g.y, sy)
        if overlap_w >= 100 and overlap_h > 0:
            return True
    return False


def hook_page_fullscreen(form) -> bool:
    """WebView2 only fills the window when the page goes full screen (live, clip player):
    make the window itself full screen and back. True when hooked, False if already done."""
    if getattr(form, "_imocam_fullscreen_hooked", False):
        return False
    core = form.webview.CoreWebView2

    def changed(sender, _args):
        try:
            if bool(sender.ContainsFullScreenElement) != bool(form.is_fullscreen):
                form.toggle_fullscreen()
        except Exception:
            log.exception("full screen sync failed")
    core.ContainsFullScreenElementChanged += changed
    form._imocam_fullscreen_hooked = True
    return True


def request_show(web_port: int, timeout: float = 3.0, opener=urllib.request.urlopen) -> bool:
    """Ask the imocam already running to show its window (second launch, shortcut)."""
    req = urllib.request.Request(f"http://127.0.0.1:{web_port}/api/window/show",
                                 data=b"", method="POST")
    try:
        with opener(req, timeout=timeout) as resp:
            return resp.status == 204
    except Exception:  # not answering, refused, timed out: not ours to show
        return False


class AppWindow:
    """Thread-safe: show/hide/destroy may be called from the tray or web threads."""

    def __init__(self, url: str, geometry_file: Path, title: str = "imocam",
                 icon: Path | None = None, session_ending=None):
        self._url, self._geometry_file, self._title, self._icon = url, Path(geometry_file), title, icon
        self._session_ending = session_ending or _session_ending
        self._window = None
        self._visible = False
        self._maximized = False
        self._minimized = False
        self._quitting = False
        self._show_pending = False
        self._shows = 0  # a show after a close cancels that close's pending hide
        self._spawn = lambda fn: threading.Thread(target=fn, name="window-hide", daemon=True).start()
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        try:
            import webview  # noqa: F401
            return True
        except Exception:
            log.exception("window unavailable (pywebview)")
            return False

    @property
    def visible(self) -> bool:
        return self._visible

    # -- the WebView2 window (not unit-tested: needs a desktop session) ------------------

    def run(self, show_at_start: bool, storage_dir: Path) -> None:
        """Main thread only; returns once destroy() was called."""
        import webview
        _set_app_id()
        webview.settings["ALLOW_DOWNLOADS"] = True
        size, pos = self._initial_placement(webview)
        self._window = webview.create_window(
            self._title, self._url, width=size[0], height=size[1],
            x=pos[0] if pos else None, y=pos[1] if pos else None,
            min_size=MIN_SIZE, hidden=True, background_color="#111111", text_select=True)
        self._window.events.closing += self._on_closing
        self._window.events.maximized += self._on_maximized
        self._window.events.minimized += self._on_minimized
        self._window.events.restored += self._on_restored
        self._window.events.loaded += self._on_loaded

        def ready():
            if show_at_start or self._show_pending:
                self.show()
        icon = str(self._icon) if self._icon and Path(self._icon).exists() else None
        webview.start(ready, gui="edgechromium", private_mode=False,
                      storage_path=str(storage_dir), icon=icon)

    def show(self) -> None:
        with self._lock:
            w = self._window
            if w is None:
                self._show_pending = True
                return
            first = not self._visible
            self._visible = True
            self._shows += 1
        w.show()
        if first and self._saved_maximized():
            w.maximize()
            self._maximized = True  # the maximized event arrives later, on its own thread
        elif self._minimized:
            w.restore()
            self._minimized = False

    def hide(self) -> None:
        with self._lock:
            w = self._window
            if w is None or not self._visible:
                return
            self._visible = False
        self._save()
        w.hide()

    def destroy(self) -> None:
        with self._lock:
            self._quitting = True
            w = self._window
        if w is None:
            return
        if self._visible:
            self._save()
        try:
            w.destroy()
        except Exception:
            log.exception("window destroy failed")

    # -- helpers ---------------------------------------------------------------------------

    def _on_loaded(self, *args):
        form = self._window.native

        def hook():  # WebView2 objects may only be touched on the window's own thread
            try:
                hook_page_fullscreen(form)
            except Exception:
                log.exception("page full screen not hooked")
        try:
            from System import Action  # type: ignore
            form.Invoke(Action(hook))
        except Exception:
            log.exception("page full screen not hooked")

    def _on_maximized(self, *args):
        self._maximized, self._minimized = True, False

    def _on_minimized(self, *args):
        self._minimized = True

    def _on_restored(self, *args):
        if not self._minimized:
            self._maximized = False
        self._minimized = False

    def _on_closing(self, *args):
        if self._quitting or self._session_ending():  # never block a Windows shutdown
            return True
        # Hide from another thread: hiding inside the closing event can deadlock WinForms.
        shows = self._shows
        self._spawn(lambda: self._hide_unless_reopened(shows))
        return False

    def _hide_unless_reopened(self, shows: int) -> None:
        with self._lock:
            if self._shows != shows:  # shown again (tray, shortcut) since the click on X
                return
        self.hide()

    def _save(self) -> None:
        w = self._window
        try:
            if self._maximized:
                old = load_geometry(self._geometry_file)
                g = (Geometry(old.x, old.y, old.width, old.height, True) if old
                     else Geometry(w.x, w.y, *DEFAULT_SIZE, True))
            else:
                g = Geometry(int(w.x), int(w.y), int(w.width), int(w.height), False)
            save_geometry(self._geometry_file, g)
        except Exception:
            log.debug("window geometry not saved", exc_info=True)

    def _saved_maximized(self) -> bool:
        g = load_geometry(self._geometry_file)
        return bool(g and g.maximized)

    def _initial_placement(self, webview):
        g = load_geometry(self._geometry_file)
        try:
            screens = [(s.x, s.y, s.width, s.height) for s in webview.screens]
        except Exception:
            screens = []
        if g and screens and on_screen(g, screens):
            return (max(g.width, MIN_SIZE[0]), max(g.height, MIN_SIZE[1])), (g.x, g.y)
        return DEFAULT_SIZE, None  # pywebview centres it


def _session_ending() -> bool:
    """True while Windows logs off or shuts down (SM_SHUTTINGDOWN)."""
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))
    except Exception:
        return False


def _set_app_id() -> None:
    """Group the window under imocam in the taskbar, not under Python."""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("imocam")
    except Exception:
        pass
