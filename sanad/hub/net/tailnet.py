"""Tailscale: lets the user's own devices reach the hub from outside the home (2026-11-26).

Tailscale gives each device a 100.64.0.0/10 address. That range is also ISP carrier-grade NAT space, so
server.LanOnly does NOT trust the whole range: it lets in only the addresses that `tailscale status`
lists for this PC and its tailnet peers (the user's own signed-in devices).
"""

import ipaddress
import json
import logging
import os
import shutil
import subprocess
import threading
import time

from config import CREATE_NO_WINDOW

log = logging.getLogger("sanad.tailnet")

CGNAT = ipaddress.ip_network("100.64.0.0/10")
REFRESH_SECONDS = 30          # an unknown 100.x client re-reads the peer list at most this often

_lock = threading.Lock()
_ips: frozenset[str] = frozenset()
_read_at = 0.0
_self_name = ""               # this PC's MagicDNS name (mypc.tail1234.ts.net), from the last `tailscale status`


def exe() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    path = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
    return path if os.path.exists(path) else None


def read_ips() -> frozenset[str]:
    """This PC's and every peer's Tailscale IPv4 addresses; empty when Tailscale is missing or logged out."""
    path = exe()
    if not path:
        return frozenset()
    try:
        out = subprocess.run([path, "status", "--json"], capture_output=True, timeout=5,
                             creationflags=CREATE_NO_WINDOW).stdout
        data = json.loads(out or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        log.warning("tailscale status failed: %s", e)
        return frozenset()
    global _self_name
    _self_name = str((data.get("Self") or {}).get("DNSName") or "").lower().rstrip(".")
    nodes = [data.get("Self") or {}] + list((data.get("Peer") or {}).values())
    ips = set()
    for node in nodes:
        for ip in node.get("TailscaleIPs") or []:
            try:
                if ipaddress.ip_address(ip) in CGNAT:
                    ips.add(ip)
            except ValueError:
                pass
    return frozenset(ips)


def is_member(ip: str) -> bool:
    """True when ip is one of the user's Tailscale devices. Blocking (may run `tailscale status`)."""
    global _ips, _read_at
    if ip in _ips:
        return True
    with _lock:
        if ip in _ips:
            return True
        if time.monotonic() - _read_at < REFRESH_SECONDS and _read_at:
            return False
        _ips = read_ips()
        _read_at = time.monotonic()
        return ip in _ips


def is_own_name(host: str) -> bool:
    """True when host is this PC's own MagicDNS name (mypc.tail1234.ts.net), the name Tailscale's apps show, so a
    laptop can open http://mypc.tail1234.ts.net:8765/remote (2026-12-11). Only this PC's exact name: a page can't
    rebind it (the tailnet's DNS answers it, not the page's owner). Blocking (may run `tailscale status`)."""
    global _ips, _read_at
    host = host.lower().rstrip(".")
    if not host.endswith(".ts.net"):
        return False
    if host == _self_name:
        return True
    with _lock:
        if time.monotonic() - _read_at < REFRESH_SECONDS and _read_at:
            return host == _self_name
        _ips = read_ips()
        _read_at = time.monotonic()
        return host == _self_name


def self_ip() -> str | None:
    """This PC's Tailscale IPv4, for showing the outside link."""
    path = exe()
    if not path:
        return None
    try:
        out = subprocess.run([path, "ip", "-4"], capture_output=True, text=True, timeout=5,
                             creationflags=CREATE_NO_WINDOW).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.splitlines()[0] if out else None
