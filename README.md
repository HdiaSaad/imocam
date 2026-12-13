# imocam

Private, home-only viewer for an IMOU (Dahua) camera. Shows the camera live and copies
its SD-card motion clips to this PC, without the IMOU cloud.

Setup:
1. `python -m venv .venv` then `.venv\Scripts\python -m pip install -r requirements.txt`
2. `copy config.example.toml config.toml` and set the camera password
3. `.\scripts\setup_sdk.ps1` (copies the Dahua DLL); ffmpeg must be installed (path in config)
4. `.venv\Scripts\python -m imocam --show`: imocam opens in its own window (WebView2,
   included in Windows 11); without WebView2 it opens in the browser
5. Optional: `.\scripts\install_autostart.ps1` (starts at logon, tray icon only) and
   `.\scripts\install_shortcuts.ps1` (desktop and Start-menu "imocam" shortcuts)

Closing the window keeps imocam running (clip copy, notifications); "Quitter" in the
tray icon stops it. Other devices on the home network can open imocam only while
"Accès depuis les autres appareils" is on in Paramètres (off by default; needs
`lan_ip` and `web_password` in config.toml, and `.\scripts\allow_lan.ps1`).
