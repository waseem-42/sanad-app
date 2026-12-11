"""Keeps `adb reverse tcp:PORT tcp:PORT` alive so the phone reaches the hub at localhost."""
import asyncio
import ipaddress
import json
import logging
import os
import re
import socket
import struct
import subprocess
import threading
import time

from config import ADB, PHONE_PROFILE_FILE, PHONE_WIFI_FILE, PORT, CREATE_NO_WINDOW, atomic_write_json, read_json

log = logging.getLogger("adb")
RULE = f"tcp:{PORT}"
_server_lock = threading.Lock()
SERVER_RETRY_S = 30            # after a failed adb server start, adb calls fail at once for this long
_server_failed = (0.0, 0)      # (when the last start failed (monotonic), failures in a row)


class AdbDown(OSError):
    """adb isn't installed, or its server won't start. Raised at once instead of every caller waiting ~70 s."""


class PhoneCommandError(OSError):
    """ADB ran but the requested operation failed."""


def checked_stdout(result: subprocess.CompletedProcess) -> str:
    if result.returncode:
        raise PhoneCommandError(f"adb command failed (exit {result.returncode})")
    return result.stdout or ""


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
    When both tries fail, every adb call raises AdbDown for SERVER_RETRY_S (2026-12-06): before, each caller (link
    check, /admin phone info, kiosk...) ran its own two tries, up to ~70 s per call, and logged a warning each time.
    """
    global _server_failed
    if _server_up():
        return
    if not ADB.exists():
        raise AdbDown("adb isn't installed on this PC")
    with _server_lock:
        if _server_failed[1] and time.monotonic() - _server_failed[0] < SERVER_RETRY_S:
            raise AdbDown("adb isn't running on the PC (trying again shortly)")
        for attempt in (1, 2):
            if _server_up():
                _server_failed = (0.0, 0)
                return
            try:
                if attempt == 2:
                    subprocess.run([str(ADB), "kill-server"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=10, creationflags=CREATE_NO_WINDOW)
                r = subprocess.run(
                    [str(ADB), "start-server"], stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                    creationflags=CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
                log.info("adb server start (try %d): exit %s", attempt, r.returncode)
            except Exception as e:
                if not _server_failed[1]:                  # a long outage logs once, not every 30 s
                    log.warning("adb server start (try %d) failed: %s", attempt, e)
        if _server_up():
            _server_failed = (0.0, 0)
            return
        _server_failed = (time.monotonic(), _server_failed[1] + 1)
        raise AdbDown("adb isn't running on the PC (trying again shortly)")


def adb(*args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    if args and args[0] not in ("kill-server", "start-server"):
        ensure_server()
    env = os.environ.copy()
    env.setdefault("ANDROID_SERIAL", NO_PHONE)
    return subprocess.run(
        [str(ADB), *args],
        # the phone speaks UTF-8: with Windows' default codepage, Arabic on screen (uiautomator dump) raised
        # UnicodeDecodeError, stdout came back None and the kiosk thought Chrome was already fullscreen (2026-11-22)
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, env=env,
    )


# --- Wi-Fi fallback ---------------------------------------------------------------------------------------
# After a PC power-off the phone often drops off USB completely (no USB device at all, 2026-11-18/19/21) and
# only a real replug brings it back. Unrooted phones can't do the virtual replug the watchdog does. So: while
# the phone is on USB, adbd is also put on TCP 5555 (`adb tcpip`, lasts until the phone reboots) and its
# Wi-Fi IP is saved. When USB is missing, the hub connects over Wi-Fi (same adb key, still authorized),
# tries to bring USB back, and the panel/reverse run over Wi-Fi meanwhile.
# Every adb call (here, phone.py, phonestore.py, ...) picks the transport through ANDROID_SERIAL.
WIFI_PORT = 5555
WIFI_FILE = PHONE_WIFI_FILE   # {"ip": "...", "serial": "..."} (gitignored)
CONNECT_GAP = (20.0, 120.0)               # Wi-Fi connect tries: every 20 s, doubling to every 2 min while it fails
_wifi_ip: str | None = None
_armed: set[str] = set()                  # USB serials already checked for tcpip this hub run
_wifi_checked_at: dict[str, float] = {}
_wifi_serial: str | None = None
_last_connect: float | None = None
_connect_gap = CONNECT_GAP[0]
_revived: str | None = None               # wifi transport we already tried a USB revive on
_using: str | None = None
_link_revision = 0                        # incremented if a reverse rule is recreated in-place


def _load_wifi() -> None:
    global _wifi_ip, _wifi_serial
    saved = read_json(WIFI_FILE, {}, dict)          # damaged = <name>.bad + a logged error
    try:
        _wifi_ip = str(ipaddress.IPv4Address(saved["ip"]))
        _wifi_serial = saved["serial"] if isinstance(saved["serial"], str) else None
    except (ValueError, KeyError, TypeError):       # no file yet, or no usable IP in it
        _wifi_ip = _wifi_serial = None


def _save_wifi(ip: str, serial: str) -> None:
    global _wifi_ip, _wifi_serial, _last_connect, _connect_gap
    if (ip, serial) == (_wifi_ip, _wifi_serial):
        return
    _wifi_ip, _wifi_serial = ip, serial
    _last_connect, _connect_gap = None, CONNECT_GAP[0]
    try:
        atomic_write_json(WIFI_FILE, {"ip": ip, "serial": serial})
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
        m = PHONE_PROFILE_FILE.stat().st_mtime_ns
    except FileNotFoundError:
        return _desk_cache[0] or ""
    if _desk_cache[1] != m:
        try:
            _desk_cache = (str(json.loads(PHONE_PROFILE_FILE.read_text(encoding="utf-8")).get("desk") or ""), m)
        except (OSError, ValueError, AttributeError):
            pass                              # a failed read must never select another phone
    return _desk_cache[0] or ""


def others() -> list[str]:
    """Other phones plugged in right now (seen in the last 30 s): Sanad leaves them alone."""
    now = time.monotonic()
    return sorted(s for s, t in _others.items() if now - t < 30)


def _is_usb(serial: str) -> bool:
    """A USB transport. Network ones are "ip:port", or an mDNS name for Android 11+ wireless debugging
    ("adb-<serial>-xyz._adb-tls-connect._tcp", e.g. the user's S22): never take those for a USB phone."""
    return ":" not in serial and "._tcp" not in serial


def _devices() -> list[tuple[str, str]]:
    """The phones adb sees. An Android emulator (emulator-5554, used to test Sanad Pocket) is never the desk phone:
    it has no ":" in its name, so pick_transport took it for a USB phone when it was listed first and would set the
    panel up on it (2026-12-04)."""
    out = checked_stdout(adb("devices", timeout=5))
    return [(fields[0], fields[1]) for line in out.partition("List of devices attached")[2].splitlines()
            if len(fields := line.split()) >= 2 and not fields[0].startswith("emulator-")]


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
    now = time.monotonic()
    if now - _wifi_checked_at.get(usb, now if usb in _armed else -1e9) < 60:
        return
    _wifi_checked_at[usb] = now                # refresh DHCP even if USB never drops
    def sh(cmd):
        return checked_stdout(adb("-s", usb, "shell", cmd, timeout=5))

    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", sh("ip -f inet addr show wlan0"))
    if not m:                                  # Wi-Fi may come on later
        return
    _save_wifi(m.group(1), usb)
    # persist.adb.tcp.port: set by the rooted watchdog, adbd already listens on Wi-Fi after a reboot
    ports = sh("getprop service.adb.tcp.port; getprop persist.adb.tcp.port")
    if str(WIFI_PORT) in ports.split():
        return
    checked_stdout(adb("-s", usb, "tcpip", str(WIFI_PORT), timeout=10))  # restarts adbd
    try:
        adb("-s", usb, "wait-for-device", timeout=8)
    except subprocess.TimeoutExpired:          # the reverse check below will retry at the normal cadence
        log.info("phone not back on USB after adb tcpip")


def _wake(ip: str) -> None:
    """The phone's Wi-Fi dozes: the first adb handshake can take ~10 s and `adb connect` gives up at ~8 s
    (seen 2026-11-21); right after, it answers in 0.1 s. So send a raw CNXN first and wait for any reply."""
    try:
        c = int.from_bytes(b"CNXN", "little")
        data = b"host::\0"
        pkt = struct.pack("<6I", c, 0x01000000, 256 * 1024, len(data), sum(data), c ^ 0xFFFFFFFF) + data
        with socket.create_connection((ip, WIFI_PORT), timeout=3) as s:
            s.settimeout(8)
            s.sendall(pkt)
            s.recv(24)
    except OSError:
        pass


def _wifi_target() -> str | None:
    return f"{_wifi_ip}:{WIFI_PORT}" if _wifi_ip else None


def _wifi_identity(target: str) -> tuple[bool, bool]:
    """Verify a saved address still points to the desk phone, and read its USB cable state if available."""
    out = checked_stdout(adb("-s", target, "shell",
                             "getprop ro.serialno; cat /sys/class/sec/switch/attached_dev 2>/dev/null; true",
                             timeout=5)).splitlines()
    return bool(out) and out[0].strip() == desk(), any(line.strip() == "UNKNOWN" for line in out[1:])


def _wifi_fallback(devs: dict[str, str], usb_present: bool = False) -> str | None:
    """No phone on USB: connect over Wi-Fi and try to bring USB back once. Connect tries back off from every 20 s to
    every 2 min while the phone can't be reached (PC on for days with the phone away: no endless adb connect spam)."""
    global _last_connect, _revived, _connect_gap
    if not _wifi_ip or not _wifi_is_desk():
        return None
    target = _wifi_target()
    listed = devs.get(target)
    if listed != "device":
        _revived = None
        if listed == "unauthorized":
            _set("wifi_unauthorized")
            return None
        if _last_connect is not None and time.monotonic() - _last_connect < _connect_gap:
            _set("wifi_failed")
            return None
        prior_attempt = _last_connect is not None
        _last_connect = time.monotonic()
        if prior_attempt:
            _connect_gap = min(_connect_gap * 2, CONNECT_GAP[1])
        try:
            if listed == "offline":
                adb("disconnect", target, timeout=5)
            _wake(_wifi_ip)
            adb("connect", target, timeout=12)
            listed = dict(_devices()).get(target)
        except (subprocess.TimeoutExpired, OSError):
            log.info("adb connect %s timed out", target)
        if listed != "device":
            _set("wifi_unauthorized" if listed == "unauthorized" else "wifi_failed")
            return None
    try:
        belongs, unknown = _wifi_identity(target)
    except (subprocess.TimeoutExpired, OSError):
        _set("wifi_failed")
        return None
    if not belongs:
        _set("wifi_other")
        return None
    _connect_gap = CONNECT_GAP[0]
    _last_connect = None
    if not usb_present and not unknown and _revived != target:
        _revived = target
        # unrooted: reset the USB function set; sometimes enough to re-enumerate, harmless if not
        try:
            adb("-s", target, "shell", "svc usb setFunctions; sleep 2; svc usb setFunctions mtp", timeout=15)
            log.info("phone on Wi-Fi only: USB not seen by the PC, asked the phone to restart its USB")
        except (subprocess.TimeoutExpired, OSError):
            log.info("phone on Wi-Fi only: the USB restart request timed out")
    _set("wifi", TEXTS["unknown_cable"] if unknown else "")
    return target


def _wifi_is_desk() -> bool:
    """The saved Wi-Fi address belongs to the desk phone (an old file may hold another phone's)."""
    d = desk()
    if not d:
        return False
    if (_wifi_ip, _wifi_serial) != (None, None):
        return _wifi_serial == d
    try:
        return json.loads(WIFI_FILE.read_text(encoding="utf-8")).get("serial") == d
    except Exception:
        return False


# ------------------------------------------------------------------ link status (2026-12-06)
# Why the phone isn't linked, in words, for /admin's activity feed (and a toast on the panel when it moves between
# USB and Wi-Fi, when the page still works): keep_alive hands the changes worth telling to `on_status` (set by
# routes_phone). `status()` is the current one.
TEXTS = {
    "usb": "Phone linked over USB.",
    "wifi": "USB link unavailable. The panel is running over Wi-Fi.",
    "unknown_cable": "The phone misread the USB cable. Unplug and reconnect it to restore USB.",
    "back_usb": "Phone back on USB.",
    "no_adb": "adb isn't installed on this PC: Home → Setup installs it.",
    "adb_down": "adb isn't answering on this PC; trying again.",
    "unauthorized": "The phone asks to allow USB debugging: tap Allow on the phone.",
    "offline": "The phone is on USB but not answering: replug the cable if it stays like this.",
    "other_phone": "Only another phone is plugged in; Sanad's phone isn't connected.",
    "no_phone": "Phone not connected: check the USB cable.",
    "wifi_failed": "Phone not on USB and not reachable over Wi-Fi: check the cable and the phone's Wi-Fi.",
    "wifi_unauthorized": "The phone needs permission for Wi-Fi ADB. Connect it by USB and tap Allow.",
    "wifi_other": "The saved Wi-Fi address belongs to another device. Reconnect Sanad's phone over USB.",
    "reverse_failed": "Phone found, but the link to the panel couldn't be made; retrying.",
    "error": "Checking the phone failed; retrying.",
}
UP = ("usb", "wifi")
_status: dict = {"code": "starting", "ok": False, "transport": None, "text": "Looking for the phone…", "detail": "",
                 "since": 0.0}
on_status = None                          # async fn(status dict): set by routes_phone (activity feed + panel toast)
_panel_problem = ""


def panel_problem(text: str) -> None:
    global _panel_problem
    _panel_problem = text


def _set(code: str, detail: str = "") -> None:
    if _status["code"] == code and _status.get("detail") == detail:
        return
    text = TEXTS.get(code, TEXTS["error"])
    _status.update(code=code, ok=code in UP, transport=code if code in UP else None, detail=detail,
                   text=text + (f" ({detail})" if detail else ""), since=time.time())


def status() -> dict:
    """The phone link now: {"code", "ok", "transport" ("usb" / "wifi" / None), "text", "detail", "since"}."""
    st = dict(_status)
    problem = _panel_problem
    if st["ok"] and problem:
        st["text"] = f'{st["text"]} {problem}'
        st["detail"] = f'{st["detail"]} {problem}'.strip()
        st["panel_problem"] = True
    return st


def pick_transport(devs: dict[str, str] | None = None) -> str | None:
    if devs is None:
        devs = dict(_devices())
    d = desk()
    now = time.monotonic()
    for s, last_seen in list(_others.items()):
        if now - last_seen >= 30 or s == d:
            _others.pop(s, None)
    for s in devs:
        if _is_usb(s) and d and s != d:
            if s not in others():
                log.info("another phone on USB (%s): not Sanad's phone, left alone", s[-4:])
            _others[s] = now
    mine = {s: st for s, st in devs.items() if _is_usb(s) and (not d or s == d)}
    usb = next((s for s, st in mine.items() if st == "device"), None)
    if usb:
        return usb
    bad = next(iter(mine.values()), None)     # the desk phone is on USB but not usable
    if bad == "unauthorized":
        _set("unauthorized")
    elif bad:
        _set("offline", "" if bad == "offline" else bad)
    elif _wifi_ip and _wifi_is_desk():
        return _wifi_fallback(devs)
    elif any(s in devs for s in others()):
        _set("other_phone")
    else:
        _set("no_phone")
    if bad and _wifi_ip and _wifi_is_desk():
        problem = status()
        wifi = _wifi_fallback(devs)
        if not wifi:
            _set(problem["code"], problem["detail"])
        return wifi
    return None


def _has_rule(listing: str) -> bool:
    """`adb reverse --list` lines look like "UsbFfs tcp:8765 tcp:8765" (exact match: "tcp:87650" is not ours)."""
    return any(l.split()[-2:] == [RULE, RULE] for l in (listing or "").splitlines())


def _reverse(serial: str) -> bool:
    global _link_revision
    listing = adb("-s", serial, "reverse", "--list", timeout=5)
    if listing.returncode == 0 and _has_rule(listing.stdout):
        return True
    r = adb("-s", serial, "reverse", RULE, RULE, timeout=5)
    if r.returncode != 0:
        return False
    _link_revision += 1
    log.info("adb reverse %s restored", RULE)
    return True


def ensure_reverse() -> bool:
    global _last_fail, _revived, _last_connect
    try:
        devs = dict(_devices())
        serial = pick_transport(devs)
        if not serial:
            _use(None)
            return False
        if _is_usb(serial):
            try:
                _arm_wifi(serial)
            except (subprocess.TimeoutExpired, OSError):
                log.info("Wi-Fi fallback setup did not finish; will retry")
            try:
                usb_ready = _reverse(serial)
            except (subprocess.TimeoutExpired, PhoneCommandError):
                usb_ready = False
            if usb_ready:
                _use(serial)
                _set("usb")
                _revived, _last_connect = None, None
                target = _wifi_target()
                # Leave unrelated wireless debugging sessions alone, including an address reused by another phone.
                if target and devs.get(target) == "device" and _wifi_is_desk():
                    try:
                        if _wifi_identity(target)[0]:
                            adb("disconnect", target, timeout=5)
                    except (subprocess.TimeoutExpired, OSError):
                        pass                 # a dropped Wi-Fi transport cannot invalidate the working USB link
                return True
            serial = _wifi_fallback(devs, usb_present=True)
        if serial and _reverse(serial):
            _use(serial)
            return True
        _use(None)
        _set("reverse_failed")
        return False
    except Exception as e:  # adb missing, timeout, ...
        _use(None)
        if isinstance(e, subprocess.TimeoutExpired):   # drop the long adb.exe path from the message
            msg = f"adb timed out after {e.timeout:g} s"
        else:
            msg = str(e)
        if isinstance(e, AdbDown):
            _set("no_adb" if "installed" in msg else "adb_down")
        else:
            _set("error", msg[:120])
        if msg != _last_fail[0] or time.monotonic() - _last_fail[1] > 600:   # same failure: once per 10 min
            log.warning("adb check failed: %s", msg)
            _last_fail = (msg, time.monotonic())
        return False


_last_fail = ("", 0.0)
CHECK_EVERY = 10                          # seconds between link checks


class _Notifier:
    """Which status changes are worth telling. Up states (USB, Wi-Fi) at once; a down state only once it held for two
    checks (a replug passes through "offline" for a second); the same text at most once a minute (flapping)."""

    def __init__(self):
        self.shown: tuple | None = None   # code and detail last told (a normal start isn't news)
        self.seen: tuple | None = None
        self.last: dict[str, float] = {}  # text -> when told

    def pick(self, st: dict) -> dict | None:
        code = st["code"]
        key, prev_seen = (code, st.get("detail")), self.seen
        self.seen = key
        if key == self.shown or code == "starting":
            return None
        if code not in UP and prev_seen != key:
            return None
        before, self.shown = self.shown[0] if self.shown else None, key
        if code == "usb" and before is None and not st.get("detail"):
            return None                   # the hub started with the phone on USB: nothing to report
        out = dict(st)
        if code == "usb" and before == "wifi" and not st.get("detail"):
            out["text"], out["toast"] = TEXTS["back_usb"], True
        else:
            out["toast"] = True           # any still-connected panel can display this
        now = time.monotonic()
        if now - self.last.get(out["text"], -1e9) < 60:
            return None
        self.last[out["text"]] = now
        return out


async def keep_alive(on_change, on_status_fn=None) -> None:
    """Checks the link every CHECK_EVERY s, forever. on_change(ok) when it goes up / down (the hub reopens the panel
    on up); on_status_fn (else the module's on_status) gets the status changes worth telling. Nothing here may end
    the loop: before, an exception from on_change ended the task and the panel stayed dead until a hub restart."""
    _load_wifi()
    last = None
    note = _Notifier()
    while True:
        try:
            ok = await asyncio.to_thread(ensure_reverse)
        except Exception:                 # ensure_reverse catches its own; this is the last guard
            log.exception("phone link check failed")
            ok = False
        link = (_using, _link_revision) if ok else False
        if link != last:
            try:
                await on_change(ok)
            except Exception:
                log.exception("phone link change handler failed")
            else:
                last = link
        tell = note.pick(status())
        hook = on_status_fn or on_status
        if tell and hook:
            try:
                await hook(tell)
            except Exception:
                log.exception("phone link status handler failed")
        await asyncio.sleep(CHECK_EVERY)
