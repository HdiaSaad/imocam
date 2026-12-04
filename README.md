# imocam

Private, home-only viewer for an IMOU (Dahua) camera. Shows the camera live and copies
its SD-card motion clips to this PC, without the IMOU cloud.

Setup:
1. `python -m venv .venv` then `.venv\Scripts\python -m pip install -r requirements.txt`
2. `copy config.example.toml config.toml` and set the camera password
3. `.\scripts\setup_sdk.ps1` (copies the Dahua DLL); ffmpeg must be installed (path in config)
4. `.venv\Scripts\python -m imocam` then open http://127.0.0.1:8765
5. Optional: `.\scripts\install_autostart.ps1`
