"""Login for viewers on the home network (localhost needs none).

Sessions are signed cookies: `<expiry>.<hmac>`. The signing key mixes a random secret
kept in data/run/ with the web password, so sessions survive a restart and all end
when the password changes.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from pathlib import Path

COOKIE = "imocam_session"
SESSION_DAYS = 30
MAX_FAILURES, BLOCK_SECONDS = 5, 15 * 60


def _secret(data_dir: Path) -> bytes:
    path = Path(data_dir) / "run" / "session.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
    return path.read_bytes()


class WebAuth:
    def __init__(self, data_dir: Path, password: str, clock=time.time):
        self._pw = password.encode()
        self._key = hmac.new(_secret(data_dir), self._pw, hashlib.sha256).digest()
        self._clock = clock
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _sign(self, expiry: str) -> str:
        return hmac.new(self._key, expiry.encode(), hashlib.sha256).hexdigest()

    def new_session(self) -> str:
        expiry = str(int(self._clock()) + SESSION_DAYS * 86400)
        return f"{expiry}.{self._sign(expiry)}"

    def valid(self, cookie: str | None) -> bool:
        if not cookie or "." not in cookie:
            return False
        expiry, sig = cookie.split(".", 1)
        return (expiry.isdigit() and int(expiry) > self._clock()
                and hmac.compare_digest(sig, self._sign(expiry)))

    def blocked(self, ip: str) -> bool:
        now = self._clock()
        with self._lock:
            recent = [t for t in self._fails.get(ip, []) if now - t < BLOCK_SECONDS]
            self._fails[ip] = recent
            return len(recent) >= MAX_FAILURES

    def check_password(self, ip: str, password: str) -> bool:
        ok = hmac.compare_digest(password.encode(), self._pw)
        if not ok:
            with self._lock:
                self._fails.setdefault(ip, []).append(self._clock())
        return ok
