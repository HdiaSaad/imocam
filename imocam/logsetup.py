"""Logging to data/imocam.log with secrets redacted."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote


class RedactFilter(logging.Filter):
    def __init__(self, secrets: list[str]):
        super().__init__()
        forms = set()
        for s in secrets:
            if s:
                forms.update({s, quote(s, safe=""), quote(s)})
        self._forms = sorted(forms, key=len, reverse=True)

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for f in self._forms:
            msg = msg.replace(f, "***")
        record.msg, record.args = msg, None
        return True


def setup_logging(data_dir: Path, secrets: list[str]) -> None:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    redact = RedactFilter(secrets)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(data_dir / "imocam.log", maxBytes=1_000_000, backupCount=3,
                            encoding="utf-8")]
    if sys.stderr is not None:  # pythonw has no console
        handlers.append(logging.StreamHandler())
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(redact)
        root.addHandler(h)
