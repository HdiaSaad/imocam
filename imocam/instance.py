"""Make sure only one imocam runs at a time (waitress would otherwise share the port)."""
from __future__ import annotations

import msvcrt
from pathlib import Path
from typing import IO


def acquire_instance_lock(data_dir: Path) -> IO | None:
    """Returns an open, locked file to keep for the process lifetime, or None if another
    imocam already holds it. The OS releases the lock if the process dies."""
    path = Path(data_dir) / "run" / "imocam.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    return f
