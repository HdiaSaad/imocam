"""Find the camera again when DHCP gives it a new IP.

Scan the /24 for the Dahua port, keep only hosts whose MAC address (read from the ARP
table, no login) matches the camera, and only then log in to confirm the serial. The
password is never sent to a device that is not already identified by its MAC."""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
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


_ARP_LINE = re.compile(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\s")


def normalize_mac(mac: str) -> str:
    return mac.strip().lower().replace(":", "-")


def parse_arp(output: str) -> dict[str, str]:
    table = {}
    for line in output.splitlines():
        m = _ARP_LINE.match(line)
        if m:
            table[m.group(1)] = normalize_mac(m.group(2))
    return table


def arp_table() -> dict[str, str]:
    r = subprocess.run(["arp", "-a"], capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return parse_arp(r.stdout)


def ip_matches_mac(ip: str, mac: str, port: int,
                   arp: Callable[[], dict[str, str]] = arp_table,
                   probe: Callable[..., list[str]] | None = None) -> bool:
    """True if the device at `ip` has the camera's MAC (checked before sending the
    password). Connecting first fills the ARP cache. Without a configured MAC: True."""
    if not mac:
        return True
    (probe or scan_port)([ip], port)
    return arp().get(ip) == normalize_mac(mac)


def find_camera(known_ip: str, port: int, serial: str,
                read_serial: Callable[[str], str | None], mac: str = "",
                arp: Callable[[], dict[str, str]] = arp_table) -> str | None:
    if not serial or not mac:
        log.warning("camera serial/mac not configured - rediscovery disabled")
        return None
    mac = normalize_mac(mac)
    open_hosts = scan_port(subnet_hosts(known_ip), port)  # also fills the ARP cache
    table = arp()
    candidates = [h for h in open_hosts if table.get(h) == mac]
    log.info("rediscovery: %d hosts with port %d open, %d with the camera's MAC",
             len(open_hosts), port, len(candidates))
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
