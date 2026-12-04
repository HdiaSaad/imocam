"""ffmpeg helpers: remux camera files to mp4 (no re-encode) and make thumbnails."""
from __future__ import annotations

import subprocess
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(Exception):
    pass


def _ffmpeg(ffmpeg: Path, args: list[str]) -> None:
    try:
        r = subprocess.run([str(ffmpeg), "-v", "error", "-y", *args], capture_output=True,
                           timeout=120, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise MediaError(f"ffmpeg failed: {e}") from e
    if r.returncode != 0:
        raise MediaError(r.stderr.decode(errors="replace").strip()[-500:] or "ffmpeg failed")


def remux(src: Path, dest_mp4: Path, ffmpeg: Path) -> None:
    dest_mp4 = Path(dest_mp4)
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    part = dest_mp4.with_suffix(".part.mp4")
    try:
        _ffmpeg(ffmpeg, ["-i", str(src), "-c", "copy", "-movflags", "+faststart", str(part)])
        part.replace(dest_mp4)
    finally:
        part.unlink(missing_ok=True)


def thumbnail(mp4: Path, dest_jpg: Path, ffmpeg: Path, at_seconds: float = 3.0) -> None:
    dest_jpg = Path(dest_jpg)
    dest_jpg.parent.mkdir(parents=True, exist_ok=True)
    last: MediaError | None = None
    for at in (at_seconds, 0.0):
        dest_jpg.unlink(missing_ok=True)
        try:
            _ffmpeg(ffmpeg, ["-ss", str(at), "-i", str(mp4), "-frames:v", "1",
                             "-vf", "scale=640:-1", str(dest_jpg)])
        except MediaError as e:  # seeking past the end of a short clip fails
            last = e
            continue
        if dest_jpg.exists() and dest_jpg.stat().st_size > 0:
            return
    dest_jpg.unlink(missing_ok=True)
    raise last or MediaError(f"no frame extracted from {mp4}")
