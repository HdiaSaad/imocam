# imocam window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** imocam gets its own window (pywebview / WebView2) instead of a Chrome tab, and LAN access becomes a switch in Paramètres, off by default.

**Architecture:** The web server always listens on 127.0.0.1; a separate `LanListener` opens/closes the LAN socket when the `lan_access` setting changes, and the app refuses LAN requests while it is off. `webview.start()` owns the main thread with one hidden window that is shown on demand (tray, shortcut, `--show`, second launch via a local-only endpoint) and hidden instead of closed.

**Tech Stack:** Python 3.12, bottle, waitress, pystray, pywebview 6.x (EdgeChromium / WebView2), webtest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-app-window-design.md`

## Global Constraints

- Test command: `.venv\Scripts\python -m pytest -q` (whole suite green at every commit).
- Keep each file's existing line endings (CRLF or LF); new files LF.
- Setting key `lan_access`, label "Accès depuis les autres appareils", default `False`, stored in `data/settings.json`.
- Window title "imocam"; loads `http://127.0.0.1:<web_port>/`; geometry in `data/window.json`; default 1280×800 centred.
- Switching `lan_access` applies at once, without restart; off cuts LAN requests and LAN live streams already open.
- Closing the window hides it; only tray "Quitter" stops imocam.
- If pywebview/WebView2 cannot start: log it, keep running with today's behaviour (tray opens the browser).
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Switch turned off while a LAN device watches the live → its stream ends (Task 2 test).
2. Switch turned on with `lan_ip` empty in config.toml → refused with a message saying what to set (Task 1 test).
3. Switch turned on while the LAN IP is not on this PC (network down) → error logged, local access unaffected, no crash; turning it on later retries (Task 3 test).
4. Shortcut launched while imocam runs but its server does not answer → prints the "already running" message and exits 1, no hang (Task 4 test, timeout 3 s).
5. Saved window position on a monitor that is gone → window opens at the default centred size (Task 4 test).

---

### Task 1: `lan_access` setting

**Files:**
- Modify: `imocam/config.py` (Config field), `imocam/settings.py` (SPECS, refusal, help with address, change listeners)
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces: `Config.lan_access: bool = False`; `Settings.on_change(callback: Callable[[dict], None]) -> None` — callback gets the checked changes after each successful `update` (exceptions in a callback are logged, not raised); `Settings.update` refuses `lan_access=True` when `base.lan_ip` is empty.

- [ ] **Step 1: Failing tests**

```python
def test_lan_access_off_by_default(tmp_path):
    assert Settings(base(tmp_path)).config().lan_access is False

def test_lan_access_needs_lan_ip(tmp_path):
    with pytest.raises(SettingsError, match="lan_ip"):
        Settings(base(tmp_path)).update({"lan_access": True})   # base() has lan_ip=""

def test_lan_access_help_shows_address(tmp_path):
    cfg = replace(base(tmp_path), lan_ip="192.168.1.9", web_password="x" * 10)
    d = {s["key"]: s for s in Settings(cfg).describe()}
    assert "http://192.168.1.9:8765" in d["lan_access"]["help"]

def test_on_change_called_with_changes(tmp_path):
    s, seen = Settings(base(tmp_path)), []
    s.on_change(seen.append)
    s.update({"poll_seconds": 60})
    assert seen == [{"poll_seconds": 60}]
```

(Check `base()` in the test file builds a Config with `lan_ip` empty; adjust the helper call, not the assertions.)

- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_settings.py -q` — Expected: the 4 new tests FAIL.
- [ ] **Step 3: Implement.** `SPECS["lan_access"] = Spec("Accès depuis les autres appareils", "", bool, help=...)`; `describe()` fills the help: with `lan_ip` → "Les autres appareils ouvrent http://<lan_ip>:<web_port> (mot de passe demandé)."; without → "Indisponible : définir lan_ip et web_password dans config.toml." Refusal message for True without lan_ip: "définir lan_ip et web_password dans config.toml". Listeners called outside the lock.
- [ ] **Step 4: Run** the whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat: lan_access setting (off by default)`.

### Task 2: web app refuses LAN while off, cuts LAN live, local "show window" endpoint

**Files:**
- Modify: `imocam/web.py`
- Test: `tests/test_lan.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `Config.lan_access`, `current()` in `make_app`.
- Produces: `make_app(..., show_window: Callable[[], None] | None = None)`; `POST /api/window/show` → 204 after calling `show_window()`; 404 when `show_window` is None; 403 from a non-loopback address. `_Body(first, gen, keep_going: Callable[[], bool] = lambda: True)` stops (and closes `gen`) when `keep_going()` is False before yielding a chunk.

- [ ] **Step 1: Failing tests.** In `tests/test_lan.py` make `lan_cfg` pass `lan_access=True` (existing LAN tests keep their meaning). New:

```python
def test_lan_refused_when_access_off(tmp_path):
    cfg = replace(lan_cfg(tmp_path), lan_access=False)
    app = TestApp(make_app(cfg, ClipIndex(tmp_path / "i.db"), ServiceState()), extra_environ=LAN)
    app.get("/login", status=403)
    app.get("/api/status", status=403)

def test_lan_live_stops_when_access_switched_off(tmp_path):
    # Settings-backed app, FakeHub yielding 5 chunks; turn lan_access off after the first
    # chunk is read; the body yields no further chunk and the hub generator is closed.

def test_window_show_endpoint(tmp_path):   # tests/test_web.py, local client
    calls = []
    app = TestApp(make_app(cfg, idx, ServiceState(), show_window=lambda: calls.append(1)))
    app.post("/api/window/show", status=204); assert calls == [1]

def test_window_show_refused_from_lan(lan): lan.post("/api/window/show", headers=ORIGIN, status=403)
def test_window_show_404_without_window(tmp_path): app.post("/api/window/show", status=404)
```

- [ ] **Step 2: Run** `pytest tests/test_lan.py tests/test_web.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.** In `check_host`, right after the Host/Origin checks: `if not is_local() and not current().lan_access: abort(403, "accès réseau désactivé")`. For non-local live requests pass `keep_going=lambda: current().lan_access` to `_Body`.
- [ ] **Step 4: Run** whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat: LAN refused while access is off; local show-window endpoint`.

### Task 3: `LanListener` — LAN socket follows the setting

**Files:**
- Create: `imocam/lan.py`
- Modify: `imocam/__main__.py` (`make_server` loopback-only; drop the LAN fallback there)
- Test: `tests/test_lan_listener.py`, `tests/test_main.py`

**Interfaces:**
- Produces: `LanListener(app, cfg: Config, create=waitress.create_server, threads: int = WEB_THREADS)` with `apply(on: bool) -> None` (idempotent; on → create server on `f"{cfg.lan_ip}:{cfg.web_port}"` and `run()` it in a daemon thread named "lan-web"; off → `close()` it), `close() -> None`, property `listening -> bool`. `OSError` on create → logged, `listening` False, next `apply(True)` retries. `make_server(app, cfg)` → loopback only (`127.0.0.1:<web_port>`).

- [ ] **Step 1: Failing tests** with a fake `create(app, listen, threads)` returning an object with `run()` (blocks on an Event) and `close()`:
  - `test_apply_on_then_off` — on: create called once with `listen="192.168.1.9:8765"`, `listening`; off: `close()` called, not listening.
  - `test_apply_on_twice_creates_once`.
  - `test_lan_ip_missing_raises_oserror_logged_and_retried` — create raises `OSError` first, succeeds second: first `apply(True)` leaves `listening` False, second makes it True.
  - `tests/test_main.py`: `test_listen_addresses` / `test_make_server_builds_a_real_server` updated: `make_server` with `lan_ip` set listens on 127.0.0.1 only.
- [ ] **Step 2: Run** — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `imocam/lan.py`; `make_server` uses `listen=f"127.0.0.1:{cfg.web_port}"`; remove `listen_addresses` if nothing else uses it (update its test accordingly).
- [ ] **Step 4: Run** whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat: LAN listener opened and closed by the lan_access setting`.

### Task 4: window module (geometry, second-launch request, pywebview window)

**Files:**
- Create: `imocam/window.py`
- Modify: `requirements.txt` (add `pywebview>=6.2`)
- Test: `tests/test_window.py`

**Interfaces:**
- Produces:
  - `Geometry(x: int, y: int, width: int, height: int, maximized: bool = False)` dataclass.
  - `load_geometry(path: Path) -> Geometry | None` (missing/corrupt → None); `save_geometry(path: Path, g: Geometry) -> None` (atomic write).
  - `on_screen(g: Geometry, screens: list[tuple[int, int, int, int]]) -> bool` — True if the title bar area (top 40 px of the window, at least 100 px wide) intersects a screen `(x, y, w, h)`.
  - `request_show(web_port: int, timeout: float = 3.0, opener=urllib.request.urlopen) -> bool` — POST `http://127.0.0.1:<port>/api/window/show`; True on 204, False on any error/timeout.
  - `AppWindow(url: str, geometry_file: Path, title: str = "imocam")` with `available() -> bool` (pywebview importable), `run(show_at_start: bool) -> None` (main thread; blocks until `destroy`), `show()`, `hide()`, `destroy()`; thread-safe (callable from tray/web threads). Not unit-tested beyond construction: needs a desktop.
- [ ] **Step 1: Failing tests:** `test_geometry_roundtrip`, `test_corrupt_geometry_is_none`, `test_on_screen_true_on_primary` (`Geometry(100,100,1280,800)`, screens `[(0,0,1920,1080)]`), `test_off_screen_after_monitor_removed` (`Geometry(2500,100,1280,800)` with only `[(0,0,1920,1080)]` → False), `test_request_show_true_on_204` (fake opener), `test_request_show_false_on_timeout` (opener raises `TimeoutError`) and `..._false_on_refused` (`URLError`).
- [ ] **Step 2: Run** `pytest tests/test_window.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.** `pip install "pywebview>=6.2"` in the venv. AppWindow: `webview.settings["ALLOW_DOWNLOADS"] = True`; `create_window(title, url, hidden=True, width, height, x, y, min_size=(800, 500))` from saved geometry when `on_screen(...)` against `webview.screens`, else 1280×800 centred; `events.closing` handler saves geometry, hides, returns False (cancel) unless `destroy()` was requested; save geometry on hide/destroy; `webview.start(func, gui="edgechromium")` where func shows the window if `show_at_start`. Taskbar: set `SetCurrentProcessExplicitAppUserModelID("imocam")` and the form icon to `data/imocam.ico` when present (written by Task 6's helper; skip silently if missing).
- [ ] **Step 4: Run** whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat: imocam window module (pywebview) and second-launch request`.

### Task 5: wire it in `__main__`

**Files:**
- Modify: `imocam/__main__.py`, `imocam/tray.py` (`restart_argv(config, show=False)`)
- Test: `tests/test_main.py`, `tests/test_tray.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces: `--show` flag; `shutdown(stop, hub, tray, server, hard_exit_after=5.0, extra=())` — `extra` callables run after `server.close` (LAN listener close, window destroy), each guarded like the others; `restart_argv(config, show)` appends `--show` when True.

- [ ] **Step 1: Failing tests:**
  - `test_show_option` — `parse_args(["--show"]).show is True`, default False.
  - `test_shutdown_runs_extra_steps` — extra callables called after `server.close`, a raising one does not stop the next.
  - `test_second_launch_asks_running_instance` — lock unavailable (monkeypatch `acquire_instance_lock` → None), `request_show` monkeypatched True → `main(["--config", cfg, "--show"])` returns 0; with `request_show` False → returns 1.
  - `tests/test_tray.py::test_restart_argv_show` — `restart_argv(p, show=True)[-1] == "--show"`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** in `main`:
  - Lock taken → `request_show(cfg.web_port)` → print + return 0 if True, else today's message + return 1 (also when not `--show`: the shortcut and a plain second start both just bring the window up).
  - `server.run()` moves to a daemon thread "web"; `lan = LanListener(app, cfg)`; `lan.apply(settings.config().lan_access)`; `settings.on_change(lambda ch: "lan_access" in ch and lan.apply(ch["lan_access"]))`.
  - `window = AppWindow(f"http://127.0.0.1:{cfg.web_port}/", Path(cfg.data_dir) / "window.json")`; `make_app(..., show_window=window.show)`; tray `open_url=lambda _u: window.show()` when the window is available, else `webbrowser.open`.
  - Restart passes `show=` whether the window is visible.
  - Main thread: `window.run(show_at_start=args.show)` when available; on any exception from it or when unavailable: log and `stop.wait()` (fallback). Quit → `shutdown(..., extra=(lan.close, window.destroy))`.
- [ ] **Step 4: Run** whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat: imocam opens in its own window; LAN access follows the setting`.

### Task 6: shortcuts, icon, README, check on the real PC

**Files:**
- Create: `scripts/install_shortcuts.ps1`
- Modify: `imocam/tray.py` (`save_icon(path: Path) -> None` writing a multi-size .ico 16/32/48/64 from `icon_image(True)`), `README.md`
- Test: `tests/test_tray.py::test_save_icon_writes_ico` (file starts with `b"\x00\x00\x01\x00"`)

- [ ] **Step 1–4:** RED/GREEN for `save_icon`; imocam calls `save_icon(data/imocam.ico)` at start if missing.
- [ ] **Step 5:** `install_shortcuts.ps1`: Desktop and Start-menu `imocam.lnk` → `.venv\Scripts\pythonw.exe -m imocam --config "<repo>\config.toml" --show`, WorkingDirectory repo, IconLocation `<repo>\data\imocam.ico` (creates it via `python -c "from imocam.tray import save_icon; ..."` if missing). README: window, shortcuts script, the switch, "LAN off by default".
- [ ] **Step 6: Manual check** (restart imocam from the tray): window hidden at logon-style start; tray double-click shows it; X hides it and sync continues (log); shortcut shows the running window; live keeps playing after switching to another app and back; clip download lands in Téléchargements; switch on → `http://192.168.1.9:8765` reachable from another device, off → refused, and an open LAN live stops; size/position kept after restart; RAM of imocam + msedgewebview2 measured and reported.
- [ ] **Step 7: Commit** `feat: desktop and Start-menu shortcuts with the imocam icon`.
