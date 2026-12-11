"""Key files encrypted for this Windows user (DPAPI), like the router and GitHub logins (review step 2.7, 2026-12-10).

sanad/data/groq.key and sanad/data/gemini.key were plain text: any program or backup could read the paid keys. Now they hold a
DPAPI blob only this Windows account can open. A plain-text file still works (a key pasted into the file by hand, or
one saved before 2026-12-10): `read_protecting` reads it and encrypts it in place. The value is never logged.
Another Windows account, or a reinstalled Windows, can't open the file: save the key again (Home → Setup).
"""
import logging
import os
from pathlib import Path

log = logging.getLogger("hub")

# every DPAPI blob starts with version 1 + the DPAPI provider GUID {df9d8cd0-1501-11d1-8c7a-00c04fc297eb}
DPAPI_MAGIC = b"\x01\x00\x00\x00\xd0\x8c\x9d\xdf\x01\x15\xd1\x11\x8c\x7a\x00\xc0\x4f\xc2\x97\xeb"


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(DPAPI_MAGIC)) == DPAPI_MAGIC
    except OSError:
        return False


def read(path: Path) -> str:
    """The secret in `path` (encrypted or plain text); "" when missing or unreadable."""
    try:
        blob = Path(path).read_bytes()
    except OSError:
        return ""
    if not blob.startswith(DPAPI_MAGIC):
        return blob.decode("utf-8", "replace").lstrip("﻿").strip()
    try:
        import win32crypt
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return data.decode("utf-8").strip()
    except Exception as e:                       # another Windows user's file, or damaged
        log.warning("%s can't be opened (saved by another Windows user, or damaged): %s", Path(path).name,
                    type(e).__name__)
        return ""


def write(path: Path, value: str, what: str) -> None:
    """Save `value` encrypted for this Windows user; the old file is replaced in one step."""
    import win32crypt
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(win32crypt.CryptProtectData(value.strip().encode("utf-8"), what, None, None, None, 0))
    os.replace(tmp, path)


def read_protecting(path: Path, what: str) -> str:
    """read(), and a plain-text key file is encrypted in place (same value) the first time it's read."""
    value = read(path)
    if value and not is_encrypted(path):
        try:
            write(path, value, what)
            log.info("%s is now encrypted for this Windows user", Path(path).name)
        except Exception as e:                   # still usable as it is; try again next time
            log.warning("couldn't encrypt %s: %s", Path(path).name, type(e).__name__)
    return value
