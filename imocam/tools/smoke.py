"""Manual check against the real camera: python -m imocam.tools.smoke [--download]"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path

from imocam.config import load_config
from imocam.dahua import DahuaClient
from imocam.media import remux


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--download", action="store_true")
    args = ap.parse_args()
    cfg = load_config(Path(args.config))
    now = datetime.now()
    with DahuaClient(cfg.sdk_dir, cfg.camera_ip, cfg.camera_port, cfg.username,
                     cfg.password) as cam:
        print("login OK, serial:", cam.serial)
        clips = cam.query(now - timedelta(days=2), now)
        print(f"{len(clips)} clips in the last 2 days")
        for c in clips[-10:]:
            print(f"  {c.start} -> {c.end}  {c.size_kb} KB  {c.sd_path}")
        print("empty-range query:", len(cam.query(datetime(2020, 1, 1), datetime(2020, 1, 1, 23, 59, 59))))
        if args.download and clips:
            dav = cfg.data_dir / "smoke.dav"
            cam.download(clips[-1], dav)
            remux(dav, cfg.data_dir / "smoke.mp4", cfg.ffmpeg_path)
            dav.unlink()
            print("wrote", cfg.data_dir / "smoke.mp4")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
