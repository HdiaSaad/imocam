# imocam

Private viewer for **IMOU / Dahua** cameras on Windows (tested with an IPC-S41F).
It shows the live view and copies motion clips from the camera's SD card to the PC,
**without the IMOU cloud**: nothing leaves your home.

## Features

- **Desktop app with its own window** (Windows 11 WebView2) and a tray icon: open,
  notifications, restart, quit. Closing the window keeps imocam running in the background.
- **HD or Light live view**, shared: several screens watch one stream without loading the
  camera, and coming back to the window is instant.
- **Automatic clip copy** from the SD card to the PC, with a disk-space cap (oldest clips
  are removed beyond it).
- **Recordings**: clips by day, playback, download, delete.
- **Camera control**: pan/tilt (PTZ), HD snapshot, spotlight, motion-tracking status.
- **Camera settings**: human / vehicle detection, status LED, fast live start,
  compatible video (H.264, plays everywhere).
- **Windows notification** on each detection (optional).
- **Access from other devices** on the home network: off by default, password-protected.

The interface is in French.

## Install

Requirements: Windows 10/11, Python 3.12, [ffmpeg](https://ffmpeg.org/) and the IMOU PC
app (to copy the Dahua SDK DLL, which is not included here).

1. `python -m venv .venv` then `.venv\Scripts\python -m pip install -r requirements.txt`
2. `copy config.example.toml config.toml`, then fill in the camera's IP, password
   (safety code on its label), serial number and MAC address, and the ffmpeg path.
   `config.toml` is never committed.
3. `.\scripts\setup_sdk.ps1`: copies `dhnetsdk.dll` from the IMOU install.
4. `.venv\Scripts\python -m imocam --show`: imocam opens in its window. Without
   WebView2 it opens in the browser (http://127.0.0.1:8765).

Optional:

- `.\scripts\install_autostart.ps1`: start at logon (tray icon only).
- `.\scripts\install_shortcuts.ps1`: "imocam" shortcuts on the desktop and in the Start menu.

## Access from other devices

Off by default: only this PC sees the camera. To turn it on:

1. In `config.toml`, set `lan_ip` to the PC's fixed IP and a `web_password` of at least
   10 characters.
2. Open the port once, in an administrator PowerShell:
   `.\scripts\allow_lan.ps1 -LanIp <PC ip>` (`deny_lan.ps1` closes it again).
3. Turn on "Accès depuis les autres appareils" in Paramètres. Other devices open
   `http://<PC ip>:8765` and enter the password.

## Security

- The server listens on this PC only (`127.0.0.1`), plus the LAN IP only while access
  from other devices is on. It is never exposed to the Internet.
- Cross-site requests and DNS rebinding are refused. LAN connections need the password,
  with a lockout after repeated failures.
- Passwords stay in `config.toml` and are masked in the logs.
- imocam only logs in to the device whose MAC address matches.

## Development

`.venv\Scripts\python -m pip install -r requirements-dev.txt` then
`.venv\Scripts\python -m pytest -q`. Design documents and plans are in `docs/superpowers/`.

## Disclaimer

Personal project, not affiliated with IMOU or Dahua. The Dahua SDK belongs to its
publisher and is not distributed here.
