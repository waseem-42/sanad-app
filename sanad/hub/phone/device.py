"""Which phone is plugged in, read from the phone itself, so nothing in Sanad is tied to one model.

`probe()` runs on every phone link (and from /admin): model, Android, Chrome, screen, storage, battery size,
root, ACC, memory card. The result is kept in sanad/data/phone_profile.json. When the serial differs from the last
phone, `prepare()` gets the new one ready (safe, non-destructive steps only) and the caller announces it.
Everything else asks `current()` instead of assuming a model (battery mAh, root, screen size...).
"""
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time

from phone.adb_link import NO_PHONE, PhoneCommandError, adb, checked_stdout
from config import CREATE_NO_WINDOW, PHONE_PROFILE_FILE, PHONE_TOOLS_DIR

log = logging.getLogger("device")

PROFILE_FILE = PHONE_PROFILE_FILE
INSTALL_WATCHDOG = PHONE_TOOLS_DIR / "install_watchdog.py"

# Samsung model numbers -> the names people know (anything else shows the model number)
NAMES = {"SM-A710F": "Galaxy A7 (2016)", "SM-J600F": "Galaxy J6", "SM-J600FN": "Galaxy J6"}

_state: dict = {"profile": None}
_profile_lock = threading.Lock()


def _sh(serial: str, cmd: str, timeout: float = 12) -> str:
    return checked_stdout(adb("-s", serial, "shell", cmd, timeout=timeout))


# one round trip; sections split by @@
_SCRIPT = ("getprop ro.serialno; getprop ro.product.manufacturer; getprop ro.product.model; "
           "getprop ro.build.version.release; getprop ro.build.version.sdk; getprop ro.build.display.id; echo @@; "
           "wm size; wm density; echo @@; "
           "dumpsys package com.android.chrome | grep -m1 versionName; echo @@; "
           "dumpsys batterystats 2>/dev/null | grep -m1 -oE 'Capacity: [0-9]+'; echo @@; "
           "df /data | tail -1; echo @@; ls /storage; echo @@; "
           "grep MemTotal /proc/meminfo")


def probe() -> dict | None:
    """Read the phone now. None when no phone is linked, or it went away half-way (unplugged during the ~10 adb calls:
    those raised out of here before and the hub's learn_phone task died with a traceback)."""
    try:
        return _probe()
    except Exception as e:
        log.warning("probe failed: %s", e)
        return None


def _probe() -> dict | None:
    transport = os.environ.get("ANDROID_SERIAL", NO_PHONE)
    parts = _sh(transport, _SCRIPT, 20).split("@@")
    if len(parts) < 7 or not parts[0].strip():
        return None
    props = [x.strip() for x in parts[0].strip().splitlines()] + [""] * 6
    serial, maker, model, android, sdk, build = props[:6]
    size = re.findall(r"(\d+)x(\d+)", parts[1])
    dens = re.findall(r"density: (\d+)", parts[1])
    w, h = (int(size[-1][0]), int(size[-1][1])) if size else (0, 0)
    chrome = re.search(r"versionName=(\S+)", parts[2])
    major = chrome.group(1).split(".")[0] if chrome else ""
    cap = re.search(r"Capacity: (\d+)", parts[3])
    df = parts[4].split()
    card = [x for x in parts[5].split() if re.fullmatch(r"[0-9A-F]{4}-[0-9A-F]{4}", x)]
    ram = re.search(r"(\d+)", parts[6])
    root = "uid=0" in _sh(transport, "su -c id 2>/dev/null; true", 8)
    acc = root and "yes" in _sh(transport, "su -c 'test -f /data/adb/vr25/acc-data/config.txt && echo yes'; true", 8)
    watchdog = root and "yes" in _sh(transport, "su -c 'test -f /data/adb/service.d/sanad-watch.sh && echo yes'; true", 8)
    if transport != os.environ.get("ANDROID_SERIAL") or desk() not in ("", serial):
        return None
    p = {
        "serial": serial, "maker": maker.title(), "model": model, "name": NAMES.get(model, f"{maker.title()} {model}".strip()),
        "android": android, "sdk": int(sdk) if sdk.isdigit() else None, "build": build,
        "chrome": chrome.group(1) if chrome else None,
        "chrome_major": int(major) if major.isdigit() else None,
        "screen": {"w": max(w, h), "h": min(w, h), "density": int(dens[-1]) if dens else None},
        "battery_mah": int(cap.group(1)) if cap else None,
        "data_gb": round(int(df[1]) / 1024 ** 2, 1) if len(df) > 1 and df[1].isdigit() else None,
        "ram_gb": round(int(ram.group(1)) / 1024 ** 2, 1) if ram else None,
        "card": bool(card), "root": root, "acc": acc, "watchdog": watchdog,
        "seen": int(time.time()),
    }
    _state["profile"] = p
    return p


def saved() -> dict:
    try:
        data = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def desk() -> str:
    """Sanad's own phone (its serial); other phones plugged in are left alone (adb_link.pick_transport)."""
    return str(saved().get("desk") or "")


def set_desk(serial: str) -> None:
    """Make this phone Sanad's desk phone (/admin → Phone → Use as Sanad's phone). The next link sets it up."""
    with _profile_lock:
        data = saved()
        data["desk"] = serial
        _save(data)


def _save(data: dict) -> None:
    pending = PROFILE_FILE.with_suffix(".tmp")
    try:
        pending.write_text(json.dumps(data, indent=2), encoding="utf-8")
        pending.replace(PROFILE_FILE)
    finally:
        pending.unlink(missing_ok=True)


def current() -> dict:
    """The last phone that was probed (this run, else from disk). {} if none ever."""
    return _state["profile"] or saved().get("current") or {}


def remember(p: dict) -> bool:
    """Save the profile; True when it's a different phone from the last one, or prepare() didn't finish on it."""
    with _profile_lock:
        old = saved()
        serial = p.get("serial")
        if not serial or old.get("desk") not in (None, "", serial):
            return False
        prev = old.get("current") or {}
        needs_setup = prev.get("serial") != serial or prev.get("prepared") is False
        if needs_setup:
            p.setdefault("prepared", False)
        elif "prepared" in prev:
            p.setdefault("prepared", prev["prepared"])
        known = old.get("known") or {}
        known[serial] = {k: p.get(k) for k in ("name", "model", "android", "seen")}
        try:
            _save({"current": p, "known": known, "desk": serial})
        except OSError as e:
            log.warning("can't save %s: %s", PROFILE_FILE.name, e)
        return needs_setup


def prepare(p: dict) -> list[str]:
    """Get a phone ready for Sanad. Safe to repeat; never removes apps or wipes anything.
    Returns what it did (for the activity feed)."""
    done = []
    transport = os.environ.get("ANDROID_SERIAL", NO_PHONE)
    try:
        if desk() != p.get("serial") or _sh(transport, "getprop ro.serialno", 5).strip() != p.get("serial"):
            raise PhoneCommandError("desk phone changed during setup")
        _sh(transport, "pm grant com.android.chrome android.permission.RECORD_AUDIO; "
            "pm grant com.android.chrome android.permission.CAMERA; "
            "dumpsys deviceidle whitelist +com.android.chrome >/dev/null; "
            "settings put global stay_on_while_plugged_in 7; "
            "settings put global wifi_scan_always_enabled 0; settings put global ble_scan_always_enabled 0")
        done.append("Chrome may use the mic and camera; screen stays on while plugged in")
    except (subprocess.TimeoutExpired, OSError) as e:         # unplugged half-way: the next new link tries again
        log.warning("preparing the phone failed: %s", type(e).__name__)
        p["prepared"] = False                                   # remember() treats it as new on the next link
        done.append("couldn't finish getting it ready (it stopped answering); it tries again on the next link")
        return done
    p["prepared"] = True
    if p.get("root") and not p.get("watchdog") and INSTALL_WATCHDOG.exists():
        try:
            r = subprocess.run([sys.executable, str(INSTALL_WATCHDOG)], capture_output=True, text=True, timeout=60,
                               encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                               env=dict(os.environ, ANDROID_SERIAL=transport),
                               creationflags=CREATE_NO_WINDOW)
            ok, why = r.returncode == 0, (r.stderr or r.stdout or "")[-300:]
        except (subprocess.TimeoutExpired, OSError) as e:
            ok, why = False, type(e).__name__
        if ok:
            p["watchdog"] = True
            done.append("installed the watchdog (screen off if the PC disappears)")
        else:
            log.warning("watchdog install failed: %s", why)
            p["prepared"] = False
            done.append("couldn't install the screen watchdog. Sanad will retry on the next link")
    return done


def summary(p: dict) -> str:
    bits = [p.get("name") or "phone", f"Android {p.get('android')}" if p.get("android") else ""]
    if p.get("chrome_major"):
        bits.append(f"Chrome {p['chrome_major']}")
    bits.append("rooted" if p.get("root") else "not rooted")
    return ", ".join(b for b in bits if b)
