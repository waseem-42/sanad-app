"""Sanad Drive, Passwords on links and shared folders: the HMAC cookie value, PIN checks, wrong-guess rate limits.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import hashlib
import hmac
import logging
import secrets
import time

from drive import drive as D

log = logging.getLogger("drive")


def _secret() -> bytes:
    if not D._secret_val:
        with D._lock:
            try:
                D._secret_val = bytes.fromhex(D.SECRET_FILE.read_text().strip())
            except (OSError, ValueError):
                D._secret_val = b""
            if len(D._secret_val) < 32:
                D._secret_val = secrets.token_bytes(32)
                D.SECRET_FILE.write_text(D._secret_val.hex())
    return D._secret_val


def clean_pin(pin) -> str:
    """'' = no password. Raises ValueError for one that can't be typed reliably."""
    pin = str(pin or "").strip()
    if len(pin) > D.PIN_MAX_LEN or any(ord(c) < 32 for c in pin):
        raise ValueError(f"A password can be up to {D.PIN_MAX_LEN} characters.")
    return pin


def pin_auth(token: str, pin: str) -> str:
    """The cookie value that opens a link with this password ('' when it has none)."""
    if not pin:
        return ""
    return hmac.new(D._secret(), f"{token}\0{pin}".encode(), hashlib.sha256).hexdigest()[:40]


def pin_cookie(token: str) -> str:
    return "sp_" + hashlib.sha256(token.encode()).hexdigest()[:12]


def pin_blocked(token, ip) -> bool:
    now = time.time()
    with D._lock:
        a = [t for t in D._fails.get(("ip", ip), []) if now - t < 900]
        b = [t for t in D._fails.get(("link", token), []) if now - t < 3600]
        D._fails[("ip", ip)], D._fails[("link", token)] = a, b
        return len(a) >= D.PIN_IP_MAX or len(b) >= D.PIN_LINK_MAX


def pin_failed(token, ip):
    now = time.time()
    with D._lock:
        D._fails.setdefault(("ip", ip), []).append(now)
        D._fails.setdefault(("link", token), []).append(now)
        if len(D._fails) > 5000:       # never grows without bound
            for k in [k for k, v in D._fails.items() if not v or now - v[-1] > 3600]:
                del D._fails[k]
