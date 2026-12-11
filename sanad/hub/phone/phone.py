"""Phone status and controls over adb, for the admin page (battery, ACC limits, screen, screenshot)."""
import logging
import re
import subprocess
import time

from phone import device
from phone.adb_link import adb
from config import ADB, CREATE_NO_WINDOW

log = logging.getLogger("phone")

BATT_STATUS = {"1": "unknown", "2": "charging", "3": "discharging", "4": "not charging", "5": "full"}
BATT_HEALTH = {"1": "unknown", "2": "good", "3": "overheat", "4": "dead", "5": "over voltage",
               "6": "failure", "7": "cold"}
ACC_CONFIG = "/data/adb/vr25/acc-data/config.txt"

_cache: dict = {"ts": 0.0, "data": None}
_acc_cache: dict = {"ts": 0.0, "data": None}

# one adb round trip; sections split by @@
_INFO_SCRIPT = ("dumpsys battery; echo @@; cat /proc/uptime; echo @@; df /data; echo @@; "
                "grep -E '^(MemTotal|MemFree|MemAvailable|Buffers|Cached):' /proc/meminfo; echo @@; dumpsys power | grep -m1 mWakefulness=; "
                "echo @@; settings get system screen_brightness; echo @@; "
                "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null; echo @@; "
                # Samsung: charge cycles; batt_slate_mode 1 = ACC has paused charging (USB data stays on)
                "cd /sys/class/power_supply/battery && cat battery_cycle batt_slate_mode 2>/dev/null")


def linked() -> bool:
    try:
        return adb("get-state", timeout=4).stdout.strip() == "device"
    except Exception:
        return False


def _kv(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _acc() -> dict:
    """ACC charge limits (root). Cached for a minute: they rarely change."""
    if _acc_cache["data"] is not None and time.time() - _acc_cache["ts"] < 60:
        return _acc_cache["data"]
    data: dict = {}
    try:
        out = adb("shell", f"su -c 'grep -E \"^(capacity|chargingSwitch)=\" {ACC_CONFIG}; pgrep -f \"[a]ccd\" >/dev/null && echo RUNNING'",
                  timeout=8).stdout
        m = re.search(r"capacity=\((\S+) (\S+) (\S+) (\S+)", out)
        if m:
            data = {"shutdown": int(m[1]), "cooldown": int(m[2]), "resume": int(m[3]), "pause": int(m[4])}
        data["running"] = "RUNNING" in out
    except Exception as e:
        log.warning("acc read failed: %s", e)
    _acc_cache.update(ts=time.time(), data=data)
    return data


def info(max_age: float = 4) -> dict:
    if _cache["data"] is not None and time.time() - _cache["ts"] < max_age:
        return _cache["data"]
    if not linked():
        data = {"linked": False}
        _cache.update(ts=time.time(), data=data)
        return data
    try:
        parts = (adb("shell", _INFO_SCRIPT, timeout=10).stdout or "").split("@@")
        parts += [""] * (8 - len(parts))
        extra = parts[7].split()
        b = _kv(parts[0])
        level = int(b.get("level", "0") or 0)
        current = b.get("current now")
        up = float((parts[1].split() or ["0"])[0])
        df = (parts[2].strip().splitlines() or [''])[-1].split()
        mem = {k.lower(): int(v.split()[0]) for k, v in (l.split(":", 1) for l in parts[3].splitlines() if ":" in l)}
        wake = re.search(r"mWakefulness=(\w+)", parts[4])
        cpu_t = parts[6].strip()
        data = {
            "linked": True,
            "battery": {
                "level": level,
                "status": BATT_STATUS.get(b.get("status", ""), b.get("status", "")),
                "health": BATT_HEALTH.get(b.get("health", ""), b.get("health", "")),
                "temp": int(b.get("temperature", "0") or 0) / 10,
                "voltage": int(b.get("voltage", "0") or 0) / 1000,
                "current_ma": int(current) if current and current.lstrip("-").isdigit() else None,
                "usb": b.get("usb powered") == "true" or b.get("ac powered") == "true",
                "cycles": int(extra[0]) if len(extra) > 0 and extra[0].isdigit() else None,
                "paused": extra[1] == "1" if len(extra) > 1 else None,
            },
            # ACC needs root: on a phone that isn't rooted there's nothing to read (no su prompts, no warnings)
            "acc": _acc() if device.current().get("root") else {"no_root": True},
            "device": device.current(),
            "uptime_s": int(up),
            "storage": {"total_kb": int(df[1]), "used_kb": int(df[2]), "free_kb": int(df[3])} if len(df) >= 4
                       and df[1].isdigit() else None,
            "ram": {"total_kb": mem.get("memtotal", 0),     # old kernel: no MemAvailable -> free + caches
                    "free_kb": mem.get("memavailable") or mem.get("memfree", 0) + mem.get("cached", 0) + mem.get("buffers", 0)},
            "screen": (wake[1].lower() if wake else "unknown"),
            "brightness": int(parts[5].strip()) if parts[5].strip().isdigit() else None,
            "cpu_temp": (int(cpu_t) / (1000 if int(cpu_t) > 1000 else 1)) if cpu_t.lstrip("-").isdigit() else None,
        }
    except Exception as e:
        log.warning("phone info failed: %s", e)
        data = {"linked": True, "error": str(e)}
    _cache.update(ts=time.time(), data=data)
    return data


def screenshot() -> bytes:
    r = subprocess.run([str(ADB), "exec-out", "screencap", "-p"], capture_output=True, timeout=15,
                       stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
        raise RuntimeError((r.stderr or b"").decode(errors="ignore").strip() or "screencap failed")
    return r.stdout


def get_brightness() -> int | None:
    """Current screen brightness (1-255), e.g. after the user moved the quick-panel slider."""
    out = adb("shell", "settings get system screen_brightness").stdout.strip()
    return int(out) if out.isdigit() else None


def set_brightness(value: int) -> None:
    value = max(1, min(255, int(value)))
    adb("shell", f"settings put system screen_brightness_mode 0; settings put system screen_brightness {value}")
    _cache["ts"] = 0


def screen(on: bool) -> None:
    adb("shell", "input keyevent " + ("KEYCODE_WAKEUP" if on else "KEYCODE_SLEEP"))
    if on:                       # the lock screen would hide the page (and stop its mic)
        time.sleep(0.6)
        adb("shell", "wm dismiss-keyguard")
    _cache["ts"] = 0
