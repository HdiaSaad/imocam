# imocam window (app instead of a Chrome tab) — design

Date: 2026-12-13 · Status: approved in conversation, doc awaiting approval

## Intent

imocam is opened today in a Chrome tab. Chrome's memory saver discards background
tabs, so coming back to imocam reloads the page and the live starts from black. The
owner finds that unprofessional and wants imocam to be an application with its own
window. Access from other devices (the web page) becomes an option switched from
inside the application.

## Goals

- imocam has its own window (title "imocam", imocam icon in the taskbar) showing the
  existing interface (`imocam/static`), never discarded or reloaded behind the owner's back.
- At Windows logon imocam starts as today (scheduled task, `pythonw -m imocam`) with
  only the tray icon, no window.
- The window opens from: the tray icon (double-click / "Ouvrir imocam"), and a
  shortcut "imocam" on the desktop and in the Start menu. If imocam already runs, the
  shortcut shows the existing window (no second imocam).
- Closing the window (X) hides it; sync, live relays, detection notifications go on.
  Only "Quitter" in the tray stops imocam.
- The window remembers its size and position (and maximised state) between openings
  and restarts.
- New switch "Accès depuis les autres appareils" in Paramètres, **off by default**.
  - Off: imocam listens on 127.0.0.1 only; no device on the network reaches it.
  - On: it also listens on the LAN IP (`lan_ip`), with the existing password login;
    the switch shows the address to type on other devices (`http://<lan_ip>:<web_port>`).
  - Switching applies at once, without restarting imocam. Switching off also cuts
    LAN viewers already connected (a live stream in progress included).
  - The choice is kept (data/settings.json) across restarts.

## Non-goals

- No rewrite of the interface: the window shows the same pages as the browser.
- No "Ouvrir dans le navigateur" button (owner chose the switch, option 2).
- The late detection notification is a separate project, done right after this one;
  making a click on the notification open the window belongs to that project.
- No installer/packaging (exe): imocam stays a Python app run from its venv.

## Anti-goals

- The window must not bring back the reset problem (reload / black live on return).
- Hiding the window must never stop clip sync or notifications.
- With the switch off, nothing must be reachable from the LAN — not even the login page.

## Constraints and facts

- Windows 11, WebView2 runtime installed (158.x). Python 3.12 venv, waitress (32
  threads), bottle, pystray tray in its own thread.
- `config.toml` has `lan_ip = "192.168.1.9"` and a `web_password`; `web.py` already
  requires login for non-loopback clients, checks Host/Origin, and `allowed_hosts`
  include `lan_ip`. Firewall rules come from `scripts/allow_lan.ps1` / `deny_lan.ps1`.
  - Consequence the owner accepted: after this change LAN access is **off** until
    switched on, so the other machines lose access until then.
  - `lan_ip` empty in config → the switch is shown disabled with a hint
    ("définir lan_ip et web_password dans config.toml").
- `__main__.main` currently runs `server.run()` on the main thread and exits with
  "already running" when the instance lock is taken.
- The page offers downloads (`<a download>`: clip, screenshot): they must work in the
  window (pywebview needs downloads explicitly allowed).
- Keep each file's line endings (repo mixes CRLF and LF).

## Approaches

- **A. Window in the imocam process with pywebview (WebView2)** — chosen. Reuses the
  whole interface; small dependency (pywebview, pythonnet); real app window with its
  own title and icon; WebView2 does not discard pages.
- B. Edge in `--app` mode — almost free, but it stays Edge (Edge icon, Edge's own
  sleeping tabs), likely the same reset problem. Rejected.
- C. Native Qt interface — full rewrite, and video needs QtWebEngine (~150 MB)
  anyway; same result as A at many times the cost. Rejected.

## Design decided

- `webview.start()` runs on the main thread (pywebview requires it); the web server
  moves to its own thread; tray stays in its thread.
- One window, created hidden at start; shown/focused on demand; the close event is
  cancelled and the window hidden instead. "Quitter" destroys it and ends `start()`.
  Hidden, WebView2 keeps its processes (~100–200 MB RAM): accepted for an instant
  reopen (my call; see "Left to the builder").
- Window loads `http://127.0.0.1:<web_port>/` (local client: no login, `remote` false in app.js).
- Second launch (shortcut while imocam runs): the instance lock is taken → instead of
  only printing, ask the running imocam to show its window through a local-only
  endpoint (loopback and Host check like the rest of the API, POST), then exit 0.
- LAN access: two listeners — the loopback server always runs; a separate LAN server
  is created when the switch is on and closed when off. A request from a non-loopback
  address while the switch is off is refused (403) in `before_request` so keep-alive
  connections opened before switching off are cut too; live streams to LAN viewers
  end at the next fragment.
- Setting: `lan_access: bool = False` in `Config`/`SPECS` (label "Accès depuis les
  autres appareils"), changed through the existing `/api/settings`; the server side
  reacts to the change (start/stop the LAN listener).
- Shortcuts: `scripts/install_shortcuts.ps1` (desktop + Start menu, `pythonw -m imocam
  --config ... --show`) with an `.ico` made from `tray.icon_image`; the scheduled
  task keeps starting imocam without `--show`.
- `--show` flag: when imocam starts (or is asked by a second launch) with it, the
  window is shown.
- Window geometry saved to `data/window.json` on hide/quit, restored on show; ignored
  if off-screen (monitor removed).

- Tray: "Ouvrir imocam" (default, double-click) shows the window instead of opening the
  browser; the other entries stay.
- My calls: "Redémarrer" reopens the window if it was visible (passes `--show`); if
  pywebview/WebView2 cannot start, imocam logs it and falls back to today's behaviour
  (tray opens the browser) rather than failing.

## Left to the builder

- Exact pywebview APIs/versions (events.closing, hide/show, `settings['ALLOW_DOWNLOADS']`),
  and where downloads land (Téléchargements folder is the expected place).
- How the LAN server is started/stopped (separate `waitress.create_server` on a thread
  is the expected shape), its thread count, and how the settings change reaches it.
- Whether to destroy the WebView instead of hiding it to save RAM, if measurement shows
  hidden WebView2 costs much more than ~200 MB — keep the same behaviour for the owner.
- Window minimum size, initial size (e.g. 1280×800 centred) when no geometry is saved.
