"""Load imocam settings from config.toml."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path
from urllib.parse import quote


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    camera_ip: str
    password: str
    username: str = "admin"
    camera_serial: str = ""
    camera_mac: str = ""
    camera_port: int = 37777
    rtsp_port: int = 554
    data_dir: Path = Path("data")
    disk_cap_gb: float = 10
    min_free_gb: float = 2
    poll_seconds: int = 90
    backfill_days: int = 30
    web_port: int = 8765
    ffmpeg_path: Path = Path(r"C:\ffmpeg-2026-04-16\bin\ffmpeg.exe")
    sdk_dir: Path = Path("sdk")
    lan_ip: str = ""         # this PC's fixed LAN IP: also serve the UI there
    web_password: str = ""   # required when lan_ip is set (LAN viewers must log in)
    notify_on_detection: bool = False  # Windows notification on this PC per detection
    lan_access: bool = False  # serve the LAN IP too (switch in Paramètres)


_CAMERA_KEYS = {"ip": "camera_ip", "username": "username", "password": "password",
                "port": "camera_port", "rtsp_port": "rtsp_port",
                "serial": "camera_serial", "mac": "camera_mac"}
_PATH_FIELDS = ("data_dir", "ffmpeg_path", "sdk_dir")


def load_config(path: Path) -> Config:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e

    values: dict = {}
    for key, field in _CAMERA_KEYS.items():
        if key in raw.get("camera", {}):
            values[field] = raw["camera"][key]
    known = {f.name for f in fields(Config)}
    for key, val in raw.get("imocam", {}).items():
        if key not in known:
            raise ConfigError(f"unknown setting [imocam].{key}")
        values[key] = val

    for required in ("camera_ip", "password"):
        if not values.get(required):
            raise ConfigError(f"missing [camera] {required}")

    if values.get("lan_ip") and len(values.get("web_password", "")) < 10:
        raise ConfigError("[imocam] lan_ip needs a web_password of at least 10 characters")
    if "camera_mac" in values:
        values["camera_mac"] = values["camera_mac"].strip().lower().replace(":", "-")
    cfg = Config(**values)
    base = path.parent
    resolved = {}
    for name in _PATH_FIELDS:
        p = Path(getattr(cfg, name))
        resolved[name] = p if p.is_absolute() else base / p
    return replace(cfg, **resolved)


def rtsp_url(cfg: Config, subtype: int) -> str:
    user = quote(cfg.username, safe="")
    pw = quote(cfg.password, safe="")
    return (f"rtsp://{user}:{pw}@{cfg.camera_ip}:{cfg.rtsp_port}"
            f"/cam/realmonitor?channel=1&subtype={subtype}")
