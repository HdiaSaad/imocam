"""Find the camera again when DHCP gives it a new IP: scan the /24 for the Dahua port and
accept only the host whose serial matches the configured one."""
from __future__ import annotations

import ipaddress
import logging
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


def subnet_hosts(ip: str) -> list[str]:
    net = ipaddress.ip_network(f"{ip}/24", strict=False)
    return [str(h) for h in net.hosts() if str(h) != ip]


def _open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan_port(hosts: list[str], port: int, timeout: float = 0.3, workers: int = 64) -> list[str]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda h: _open(h, port, timeout), hosts))
    return [h for h, ok in zip(hosts, results) if ok]


def find_camera(known_ip: str, port: int, serial: str,
                read_serial: Callable[[str], str | None]) -> str | None:
    if not serial:
        log.warning("camera serial not configured - cannot rediscover the camera safely")
        return None
    candidates = scan_port(subnet_hosts(known_ip), port)
    log.info("rediscovery: %d hosts with port %d open", len(candidates), port)
    for host in candidates:
        if read_serial(host) == serial:
            log.info("camera %s found at %s", serial, host)
            return host
    return None


def _ip_file(data_dir: Path) -> Path:
    return Path(data_dir) / "run" / "camera_ip.txt"


def load_saved_ip(data_dir: Path) -> str | None:
    f = _ip_file(data_dir)
    return f.read_text(encoding="utf-8").strip() or None if f.exists() else None


def save_ip(data_dir: Path, ip: str) -> None:
    f = _ip_file(data_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(ip, encoding="utf-8")
