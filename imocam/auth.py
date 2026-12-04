"""Login for viewers on the home network (localhost needs none).

Sessions are signed cookies: `<expiry>.<nonce>.<hmac>`. The signing key mixes a random
secret kept in data/run/ with the web password, so sessions survive a restart and all
end when the password changes. Logging out revokes that one session server side
(data/run/revoked.txt), so a copy of the cookie stops working too.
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
        self._revoked_file = Path(data_dir) / "run" / "revoked.txt"
        self._revoked = self._load_revoked()

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()

    def new_session(self) -> str:
        payload = f"{int(self._clock()) + SESSION_DAYS * 86400}.{secrets.token_hex(8)}"
        return f"{payload}.{self._sign(payload)}"

    def _parse(self, cookie: str | None) -> tuple[int, str] | None:
        """(expiry, nonce) of a genuine, unexpired session, else None."""
        parts = (cookie or "").split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            return None
        expiry, nonce, sig = parts
        if int(expiry) <= self._clock() or not hmac.compare_digest(
                sig, self._sign(f"{expiry}.{nonce}")):
            return None
        return int(expiry), nonce

    def valid(self, cookie: str | None) -> bool:
        s = self._parse(cookie)
        with self._lock:
            return s is not None and s[1] not in self._revoked

    def revoke(self, cookie: str | None) -> None:
        s = self._parse(cookie)
        if s is None:
            return
        with self._lock:
            self._revoked[s[1]] = s[0]
            now = self._clock()  # forget revocations of sessions that expired anyway
            self._revoked = {n: e for n, e in self._revoked.items() if e > now}
            self._revoked_file.parent.mkdir(parents=True, exist_ok=True)
            self._revoked_file.write_text(
                "".join(f"{e} {n}\n" for n, e in self._revoked.items()), encoding="utf-8")

    def _load_revoked(self) -> dict[str, int]:
        try:
            lines = self._revoked_file.read_text(encoding="utf-8").split()
        except OSError:
            return {}
        return {n: int(e) for e, n in zip(lines[::2], lines[1::2]) if e.isdigit()}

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
