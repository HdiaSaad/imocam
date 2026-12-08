# Tray icon — design (short)

Date: 2026-12-08. Status: approved by the owner in conversation.

## Intent
imocam runs hidden (pythonw, scheduled task at logon): the owner has no way to open,
restart or quit it. A notification-area icon gives them that.

## Goals / non-goals / anti-goals
- Goals: icon green (camera online) / grey (unreachable); tooltip "imocam — caméra en ligne ·
  <ip>" / "imocam — caméra injoignable"; double-click opens the page; menu: Ouvrir imocam,
  ✓ Notifications de détection, Redémarrer, Quitter.
- Non-goals: settings in the menu beyond notifications; a window.
- Anti-goals: Quitter leaving ffmpeg or the sync running; Redémarrer ending with no imocam.

## Approaches
1. **pystray + Pillow (chosen)** — common, short, menu logic testable apart from Windows.
2. Raw Win32 via ctypes — no dependency but ~150 lines of fragile code.

## Design
- `imocam/tray.py`: `Tray` holds the menu logic (pure, tested) and runs the pystray icon in
  its own thread, refreshing icon + tooltip every 5 s from `ServiceState`.
- Quit: stop event set, every live relay stopped (`RelayHub.stop_all()`), icon removed,
  waitress server closed (server built with `waitress.create_server`), hard exit after 5 s
  if anything hangs.
- Restart: start `<venv>\Scripts\pythonw.exe -m imocam --config <abs path> --wait-lock 20`
  detached, then Quit. The new process retries the instance lock for up to 20 s.
- Notifications item reads/writes the existing `notify_on_detection` setting.
