"""Keeps `adb reverse tcp:PORT tcp:PORT` alive so the phone reaches the hub at localhost."""
import asyncio
import json
import logging
import os
import re
import socket
import struct
import subprocess
import threading
import time

from config import ADB, PHONE_PROFILE_FILE, PHONE_WIFI_FILE, PORT, CREATE_NO_WINDOW

log = logging.getLogger("adb")
RULE = f"tcp:{PORT}"
_server_lock = threading.Lock()


def _server_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 5037), timeout=1):
            return True
    except OSError:
        return False


def ensure_server() -> None:
    """Start the adb daemon on its own, before any other adb call.

    Letting `adb get-state` auto-start it fails at PC boot: the daemon takes ~5 s to come up,
    our short timeout kills the client mid-start, the daemon dies with "cannot write ACK"
    and every later call says "protocol fault". It looped like that forever (2026-11-18).
    Here: no pipes (DEVNULL), own process group, 30 s timeout, one retry after kill-server.
    """
    if _server_up():
        return
    with _server_lock:
        for attempt in (1, 2):
            if _server_up():
                return
            if attempt == 2:
                subprocess.run([str(ADB), "kill-server"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=10, creationflags=CREATE_NO_WINDOW)
            try:
                r = subprocess.run(
                    [str(ADB), "start-server"], stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                    creationflags=CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
                log.info("adb server start (try %d): exit %s", attempt, r.returncode)
            except Exception as e:
                log.warning("adb server start (try %d) failed: %s", attempt, e)


def adb(*args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    if args and args[0] not in ("kill-server", "start-server"):
        ensure_server()
    return subprocess.run(
        [str(ADB), *args],
        # the phone speaks UTF-8: with Windows' default codepage, Arabic on screen (uiautomator dump) raised
        # UnicodeDecodeError, stdout came back None and the kiosk thought Chrome was already fullscreen (2026-11-22)
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
    )


def phone_shell(cmd: str, root: bool = False, timeout: float = 15) -> str:
    """Run a shell command on the phone. root=True wraps it in su -c."""
    if root:
        cmd = "su -c '" + cmd.replace("'", "'\\''") + "'"
    return adb("shell", cmd, timeout=timeout).stdout


# --- Wi-Fi fallback ---------------------------------------------------------------------------------------
# After a PC power-off the phone often drops off USB completely (no USB device at all, 2026-11-18/19/21) and
# only a real replug brings it back. Unrooted phones can't do the virtual replug the watchdog does. So: while
# the phone is on USB, adbd is also put on TCP 5555 (`adb tcpip`, lasts until the phone reboots) and its
# Wi-Fi IP is saved. When USB is missing, the hub connects over Wi-Fi (same adb key, still authorized),
# tries to bring USB back, and the panel/reverse run over Wi-Fi meanwhile.
# Every adb call (here, phone.py, phonestore.py, ...) picks the transport through ANDROID_SERIAL.
WIFI_PORT = 5555
WIFI_FILE = PHONE_WIFI_FILE   # {"ip": "...", "serial": "..."} (gitignored)
_wifi_ip: str | None = None
_armed: set[str] = set()                  # USB serials already checked for tcpip this hub run
_wifi_off_at: dict[str, float] = {}       # USB serial -> when its Wi-Fi was last seen off (re-checked every 5 min)
_last_connect = 0.0
_revived: str | None = None               # wifi transport we already tried a USB revive on
_using: str | None = None


def _load_wifi() -> None:
    global _wifi_ip
    try:
        _wifi_ip = json.loads(WIFI_FILE.read_text(encoding="utf-8")).get("ip")
    except Exception:
        _wifi_ip = None


def _save_wifi(ip: str, serial: str) -> None:
    global _wifi_ip
    _wifi_ip = ip
    try:
        WIFI_FILE.write_text(json.dumps({"ip": ip, "serial": serial}), encoding="utf-8")
    except Exception as e:
        log.warning("can't save %s: %s", WIFI_FILE.name, e)


# ------------------------------------------------------------------ which phone is Sanad's (2026-12-05)
# User: "when I plug any phone it puts me in Sanad web; sometimes I plug my S22 to do stuff with it, not for Sanad;
# make the PC app know which phone is his". Sanad's desk phone is remembered by serial (phone_profile.json "desk").
# Any other phone on USB is left alone: no adb reverse, no Sanad page, no settings, no adb-over-Wi-Fi, and stray adb
# calls can't reach it (ANDROID_SERIAL always names the desk phone). /admin → Phone lists it with "Use as Sanad's
# phone" (device.set_desk). No desk phone yet (first setup) = the first phone plugged in becomes it.
NO_PHONE = "sanad-desk-phone-not-here"    # ANDROID_SERIAL when the desk phone is away: adb fails instead of using another
_others: dict[str, float] = {}            # other USB phones seen: serial -> last seen (monotonic)
_desk_cache = (None, 0.0)


def desk() -> str:
    """The desk phone's serial ("" = none chosen yet)."""
    global _desk_cache
    try:
        m = PHONE_PROFILE_FILE.stat().st_mtime
    except OSError:
        return ""
    if _desk_cache[1] != m:
        try:
            _desk_cache = (str(json.loads(PHONE_PROFILE_FILE.read_text(encoding="utf-8")).get("desk") or ""), m)
        except Exception:
            _desk_cache = ("", m)
    return _desk_cache[0] or ""


def others() -> list[str]:
    """Other phones plugged in right now (seen in the last 30 s): Sanad leaves them alone."""
    now = time.monotonic()
    return sorted(s for s, t in _others.items() if now - t < 30)


def _devices() -> list[tuple[str, str]]:
    """The phones adb sees. An Android emulator (emulator-5554, used to test Sanad Pocket) is never the desk phone:
    it has no ":" in its name, so pick_transport took it for a USB phone when it was listed first and would set the
    panel up on it (2026-12-04)."""
    out = adb("devices", timeout=5).stdout.splitlines()[1:]
    return [tuple(l.split()[:2]) for l in out if len(l.split()) >= 2 and not l.split()[0].startswith("emulator-")]


def _use(serial: str | None) -> None:
    global _using
    # never unset: with no serial, a plain `adb shell` would run on whatever phone is plugged in (the user's S22)
    os.environ["ANDROID_SERIAL"] = serial or desk() or NO_PHONE
    if serial != _using:
        _using = serial
        if serial:
            log.info("phone transport: %s", "Wi-Fi " + serial if ":" in serial else "USB")


def _arm_wifi(usb: str) -> None:
    """Phone on USB: remember its Wi-Fi IP and make sure adbd also listens on TCP."""
    if usb in _armed or time.monotonic() - _wifi_off_at.get(usb, -1e9) < 300:
        return
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/",
                  adb("-s", usb, "shell", "ip -f inet addr show wlan0", timeout=5).stdout)
    if not m:                                  # check again in 5 min (Wi-Fi may come on later, e.g. after a reset)
        if usb not in _wifi_off_at:
            log.info("phone Wi-Fi is off: no Wi-Fi fallback if USB drops")
        _wifi_off_at[usb] = time.monotonic()
        return
    _armed.add(usb)
    _wifi_off_at.pop(usb, None)
    _save_wifi(m.group(1), usb)
    # persist.adb.tcp.port: set by the rooted watchdog, adbd already listens on Wi-Fi after a reboot
    ports = adb("-s", usb, "shell", "getprop service.adb.tcp.port; getprop persist.adb.tcp.port", timeout=5).stdout
    if str(WIFI_PORT) in ports.split():
        return
    r = adb("-s", usb, "tcpip", str(WIFI_PORT), timeout=10)   # restarts adbd; USB comes back in ~2 s
    log.info("adb over Wi-Fi on %s:%d -> %s", m.group(1), WIFI_PORT, (r.stdout + r.stderr).strip())
    adb("-s", usb, "wait-for-device", timeout=20)


def _wake(ip: str) -> None:
    """The phone's Wi-Fi dozes: the first adb handshake can take ~10 s and `adb connect` gives up at ~8 s
    (seen 2026-11-21); right after, it answers in 0.1 s. So send a raw CNXN first and wait for any reply."""
    try:
        c = int.from_bytes(b"CNXN", "little")
        data = b"host::\0"
        pkt = struct.pack("<6I", c, 0x01000000, 256 * 1024, len(data), sum(data), c ^ 0xFFFFFFFF) + data
        with socket.create_connection((ip, WIFI_PORT), timeout=5) as s:
            s.settimeout(15)
            s.sendall(pkt)
            s.recv(24)
    except OSError:
        pass


def _wifi_fallback(devs: dict[str, str]) -> str | None:
    """No phone on USB: connect over Wi-Fi (at most every 20 s) and try to bring USB back once."""
    global _last_connect, _revived
    if not _wifi_ip or not _wifi_is_desk():
        return None
    target = f"{_wifi_ip}:{WIFI_PORT}"
    if devs.get(target) == "offline":
        adb("disconnect", target, timeout=5)
    if devs.get(target) != "device" and time.monotonic() - _last_connect > 20:
        _last_connect = time.monotonic()
        _wake(_wifi_ip)
        r = adb("connect", target, timeout=20)
        if "connected" in r.stdout and "cannot" not in r.stdout:
            devs = dict(_devices())
    if devs.get(target) != "device":
        return None
    if _revived != target:
        _revived = target
        # unrooted: reset the USB function set; sometimes enough to re-enumerate, harmless if not
        adb("-s", target, "shell", "svc usb setFunctions; sleep 2; svc usb setFunctions mtp", timeout=15)
        log.info("phone on Wi-Fi only: USB not seen by the PC, asked the phone to restart its USB")
    return target


def _wifi_is_desk() -> bool:
    """The saved Wi-Fi address belongs to the desk phone (an old file may hold another phone's)."""
    d = desk()
    if not d:
        return True
    try:
        return json.loads(WIFI_FILE.read_text(encoding="utf-8")).get("serial") == d
    except Exception:
        return False


def pick_transport() -> str | None:
    devs = dict(_devices())
    d = desk()
    now = time.monotonic()
    for s, st in devs.items():
        if ":" not in s and d and s != d:
            if s not in others():
                log.info("another phone on USB (%s): not Sanad's phone, left alone", s[-4:])
            _others[s] = now
    usb = next((s for s, st in devs.items() if st == "device" and ":" not in s and (not d or s == d)), None)
    if usb:
        _arm_wifi(usb)
        for s in devs:
            if ":" in s:                      # back on USB: drop the Wi-Fi transport
                adb("disconnect", s, timeout=5)
        global _revived
        _revived = None
        return usb
    _armed.clear()                            # phone may reboot meanwhile (tcpip resets): check again later
    return _wifi_fallback(devs)


def ensure_reverse() -> bool:
    try:
        serial = pick_transport()
        _use(serial)
        if not serial:
            return False
        if RULE in adb("reverse", "--list", timeout=5).stdout:
            return True
        r = adb("reverse", RULE, RULE, timeout=5)
        ok = r.returncode == 0
        log.info("adb reverse %s -> %s", RULE, "ok" if ok else r.stderr.strip())
        return ok
    except Exception as e:  # adb missing, timeout, ...
        global _last_fail
        if isinstance(e, subprocess.TimeoutExpired):   # drop the long adb.exe path from the message
            msg = f"adb {' '.join(map(str, e.cmd[1:]))} timed out after {e.timeout:g} s"
        else:
            msg = str(e)
        if msg != _last_fail[0] or time.monotonic() - _last_fail[1] > 600:   # same failure: once per 10 min
            log.warning("adb check failed: %s", msg)
            _last_fail = (msg, time.monotonic())
        return False


_last_fail = ("", 0.0)


async def keep_alive(on_change) -> None:
    _load_wifi()
    last = None
    while True:
        ok = await asyncio.to_thread(ensure_reverse)
        if ok != last:
            last = ok
            await on_change(ok)
        await asyncio.sleep(10)
