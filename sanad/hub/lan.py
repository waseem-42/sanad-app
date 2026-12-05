"""This PC's home network, found at run time (2026-12-05, for sharing Sanad: nothing hard-codes one house's router).

gateway() = the router (the default route's next hop, from Windows' own routing table), prefix() = its /24
("192.168.1."), the shape almost every home router hands out. Cached for a minute; "192.168.1.1" when the PC is
offline or the lookup fails. Tests replace gateway()."""
import ctypes
import socket
import struct
import time

FALLBACK = "192.168.1.1"
_cache = {"ip": "", "t": 0.0}


class _ROW(ctypes.Structure):           # MIB_IPFORWARDROW
    _fields_ = [(n, ctypes.c_ulong) for n in (
        "dest", "mask", "policy", "next_hop", "if_index", "type", "proto", "age", "next_hop_as",
        "metric1", "metric2", "metric3", "metric4", "metric5")]


def _lookup() -> str:
    row = _ROW()
    dest = struct.unpack("<L", socket.inet_aton("8.8.8.8"))[0]
    try:
        if ctypes.windll.iphlpapi.GetBestRoute(dest, 0, ctypes.byref(row)) != 0:
            return ""
    except (AttributeError, OSError):
        return ""
    ip = socket.inet_ntoa(struct.pack("<L", row.next_hop))
    return "" if ip in ("0.0.0.0", "") else ip


def gateway(max_age: float = 60) -> str:
    """The router's address, e.g. "192.168.1.1"."""
    if not _cache["ip"] or time.time() - _cache["t"] > max_age:
        _cache["ip"], _cache["t"] = _lookup() or FALLBACK, time.time()
    return _cache["ip"]


def prefix() -> str:
    """The home network's first three parts with a dot, e.g. "192.168.1."."""
    return gateway().rsplit(".", 1)[0] + "."


def is_home_device(ip: str) -> bool:
    """A well-formed IPv4 address on the router's /24 (not the network or broadcast address)."""
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() and (p == "0" or not p.startswith("0")) and int(p) <= 255 for p in parts):
        return False
    return ip.startswith(prefix()) and 0 < int(parts[3]) < 255
