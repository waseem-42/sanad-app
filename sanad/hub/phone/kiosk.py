"""Put the phone into Sanad panel mode whenever it (re)connects: screen on, dim, Chrome on the panel page."""
import logging
import os
import re
import subprocess
import threading
import time

from phone.adb_link import NO_PHONE, PhoneCommandError, adb, checked_stdout, panel_problem
from config import PORT

log = logging.getLogger("kiosk")

URL = f"http://localhost:{PORT}/"
BRIGHTNESS = 40          # 0-255; AMOLED, keep it low
paused = False           # set while webcam mode owns the screen
asleep = False           # screen meant to be off (PC asleep/off, display off, night "off" style)
NEVER = "2147483647"     # screen_off_timeout "never"
opened_at = 0.0          # last successful opening (loops.screen_keep_loop waits before reopening)
# one panel opening at a time: the link coming up, PC resume, /admin "Open" and the screen-keep loop could each start
# one (~15 s of taps each) and two at once tapped over each other (2026-12-06)
_open_lock = threading.Lock()
_opening = threading.local()
_retry_open = False
_panel_expected = False
PHONE_GONE = (subprocess.TimeoutExpired, OSError)    # adb timed out / missing / its server down (adb_link.AdbDown)


def sh(cmd: str, timeout: float = 15) -> str:
    serial = getattr(_opening, "serial", None)
    if serial is not None and (serial != os.environ.get("ANDROID_SERIAL") or paused or asleep):
        raise PhoneCommandError("panel opening interrupted")
    target = ("-s", serial) if serial else ()
    return checked_stdout(adb(*target, "shell", cmd, timeout=timeout))


def reachable() -> bool:
    """The desk phone answers adb right now (one quick call, so a missing phone costs no 15 s of sleeps and taps)."""
    try:
        serial = getattr(_opening, "serial", None)
        target = ("-s", serial) if serial else ()
        return checked_stdout(adb(*target, "get-state", timeout=5)).strip() == "device"
    except PHONE_GONE:
        return False


def focus() -> str:
    # `dumpsys window windows` has no mCurrentFocus line on Android 10 (J6): the fullscreen tap never ran (2026-11-21)
    return sh("dumpsys window 2>/dev/null | grep -m1 mCurrentFocus; true") or ""   # no match is not a failure


def toolbar_bottom() -> int | None:
    """Bottom edge (px) of Chrome's toolbar, or None when Chrome is already fullscreen."""
    xml = sh("f=/data/local/tmp/kiosk.xml; rm -f \"$f\"; uiautomator dump \"$f\" >/dev/null; cat \"$f\" 2>/dev/null; true")
    if not xml.lstrip().startswith("<?xml"):
        # uiautomator often can't dump an animated screen ("could not get idle state"): treat it as fullscreen,
        # as before, instead of failing the whole opening (it would retry every minute)
        log.info("Chrome toolbar couldn't be read; assuming fullscreen")
        return None
    if "com.android.chrome:id/url_bar" not in xml:
        return None
    m = re.search(r'resource-id="com\.android\.chrome:id/control_container"[^>]*bounds="\[\d+,\d+\]\[\d+,(\d+)\]"', xml)
    return int(m.group(1)) if m else 0                         # URL bar shown, toolbar edge unknown: tap the top


def header_point(bottom: int) -> tuple[int, int] | None:
    """A harmless spot on the page header (the "سند" title row), just under Chrome's toolbar.
    Works for any screen: A7 1920x1080 @3x, J6 1480x720 @2x (2026-11-19)."""
    size = re.search(r"(\d+)x(\d+)", sh("wm size").split("Override")[-1])
    dens = re.search(r"(\d+)\s*$", sh("wm density").strip())
    if not size or not dens:
        return None
    w, h = int(size.group(1)), int(size.group(2))
    scale = int(dens.group(1)) / 160
    rot = re.search(r"mRotation=ROTATION_(\d+)", sh("dumpsys window | grep -m1 -o 'mRotation=ROTATION_[0-9]*'; true"))
    upright = bool(rot) and rot.group(1) in ("0", "180")   # auto-rotate is on: the page may open in portrait
    width = min(w, h) if upright else max(w, h)
    return int(width * 0.6), bottom + int(12 * scale)


def clear_popups() -> None:
    f = focus()
    if "StatusBar" in f:
        sh("service call statusbar 2")            # collapse shade
    elif "PopupWindow" in f:
        sh("input keyevent KEYCODE_ESCAPE")       # Chrome menu etc.


def sleep_phone() -> None:
    """PC off / asleep: screen off, normal timeout so a touch doesn't keep it lit forever.
    Runs at shutdown (server.on_power: must finish in a few seconds), so a short timeout and never an exception."""
    global asleep
    asleep = True
    try:
        sh("settings put system screen_off_timeout 30000; svc power stayon false; input keyevent KEYCODE_SLEEP", 6)
        log.info("phone screen off (PC asleep/off)")
    except PHONE_GONE as e:
        log.info("phone screen off skipped: phone not answering (%s)", type(e).__name__)


def wake_phone() -> None:
    """Light wake (PC display back on): screen on with panel settings; the page is still open."""
    global asleep, _retry_open, _panel_expected
    asleep = False
    _panel_expected = True
    try:
        sh(f"svc power stayon true; settings put system screen_off_timeout {NEVER}; input keyevent KEYCODE_WAKEUP")
        unlock()
        log.info("phone screen on")
    except PHONE_GONE as e:
        _retry_open = True
        panel_problem("The phone screen couldn't be woken. Sanad will retry.")
        log.info("phone screen on skipped: phone not answering (%s)", type(e).__name__)


def unlock() -> None:
    """After a sleep the swipe lock screen covers Chrome: the page is hidden and its mic stops.
    `wm dismiss-keyguard` removes it (no PIN on this phone; verified on Android 7, 2026-11-18)."""
    time.sleep(0.6)
    sh("wm dismiss-keyguard")


def setup_and_open() -> bool:
    """Open the Sanad panel on the phone (fullscreen Chrome). False when it didn't run: webcam mode owns the screen,
    another opening is already running, or the phone isn't answering (the next link-up / screen check retries)."""
    global asleep, opened_at, _retry_open, _panel_expected
    if paused:
        return False
    if not _open_lock.acquire(blocking=False):
        log.info("Sanad is already being opened on the phone")
        return False
    try:
        _panel_expected = _retry_open = True
        asleep = False
        _opening.serial = os.environ.get("ANDROID_SERIAL") or NO_PHONE
        if not reachable():
            log.info("can't open Sanad on the phone: it isn't answering adb")
            panel_problem("The phone didn't answer when opening the panel. Sanad will retry.")
            return False
        _open()
        opened_at = time.time()
        _retry_open = False
        panel_problem("")
        return True
    except PHONE_GONE as e:                  # unplugged half-way: the next link-up opens it again
        log.warning("opening Sanad on the phone stopped: %s", type(e).__name__)
        if not asleep and not paused:
            panel_problem("Chrome couldn't open the panel. Sanad will retry.")
        return False
    finally:
        del _opening.serial
        _open_lock.release()


def _open() -> None:
    sh("svc power stayon true")                                  # only applies while "plugged in"...
    sh(f"settings put system screen_off_timeout {NEVER}")        # ...and ACC pauses charging, so never time out
    sh("settings put secure sleep_timeout -1")
    sh("settings put system screen_brightness_mode 0")
    sh(f"settings put system screen_brightness {BRIGHTNESS}")
    sh("dumpsys deviceidle whitelist +com.android.chrome")       # don't doze the page
    # Auto-rotate stays ON (user, 2026-11-21): the screen turns with the phone everywhere; in fullscreen the page
    # locks "landscape" (= sensorLandscape, either side up). user_rotation (the side we last saw) only matters if
    # someone turns auto-rotate off. No on-screen nav bar over the page (Android 10 still honours policy_control)
    side = landscape_side() or 1
    sh(f"settings put system accelerometer_rotation 1; settings put system user_rotation {side}; "
       "settings put global policy_control immersive.navigation=com.android.chrome")
    sh("input keyevent KEYCODE_WAKEUP")
    unlock()
    # same application_id => Chrome reuses one tab instead of opening a new one each time
    # (kept as "deck" from before the rename: a new id would open a second tab with a second mic)
    result = sh(f"am start -a android.intent.action.VIEW -d {URL} "
                "--es com.android.browser.application_id deck com.android.chrome")
    if "Error:" in result or "Error type" in result:
        raise PhoneCommandError("Chrome could not open the panel")
    time.sleep(5)
    for _ in range(3):
        clear_popups()
        # the J6's Chrome 81 window is "com.google.android.apps.chrome.Main", not ChromeTabbedActivity (2026-11-22)
        if "com.android.chrome" not in focus():
            time.sleep(2)
            continue
        bottom = toolbar_bottom()
        if bottom is None:
            break                                                # already fullscreen
        point = header_point(bottom)
        if not point:
            break
        sh(f"input tap {point[0]} {point[1]}")  # user gesture: fullscreen and audio
        time.sleep(2)
    clear_popups()
    if "com.android.chrome" not in focus():
        raise PhoneCommandError("Chrome did not become active")
    sync_rotation()
    log.info("Sanad opened on phone")


def keep_awake() -> None:
    """Put "never" back if something lowered the screen timeout. J6, 2026-11-24: ~50 s after a phone boot Samsung's
    Device Care (com.samsung.android.lool) cut screen_off_timeout to 600000 (its 10 min maximum), after the kiosk
    had set "never". stayon doesn't help while ACC pauses charging (the phone isn't "plugged"), so the panel went
    dark 10 min after every touch and its mic stopped. The hub calls this every minute (loops.screen_keep_loop)."""
    if paused or asleep:
        return
    if _retry_open:
        setup_and_open()
        return
    now = sh("settings get system screen_off_timeout").strip()
    if now.isdigit() and now != NEVER:
        sh(f"settings put system screen_off_timeout {NEVER}")
        log.info("phone screen timeout was %s ms; set back to never", now)
    if _panel_expected and now != NEVER and not _open_lock.locked():
        wakefulness = sh("dumpsys power | grep -m1 mWakefulness=; true")
        if re.search(r"mWakefulness=(?:Asleep|Dozing)\b", wakefulness) and not asleep and not paused:
            wake_phone()


def landscape_side() -> int | None:
    """The landscape side the screen shows now (1 or 3), else the saved one, else None."""
    m = re.search(r"mRotation=ROTATION_(\d+)", sh("dumpsys window | grep -m1 -o 'mRotation=ROTATION_[0-9]*'; true"))
    now = {90: 1, 270: 3}.get(int(m.group(1))) if m else None
    if now:
        return now
    saved = sh("settings get system user_rotation").strip()
    return int(saved) if saved in ("1", "3") else None


def sync_rotation() -> None:
    """The page turned the screen with the sensor: remember that side for when fullscreen ends."""
    side = landscape_side()
    if side and sh("settings get system user_rotation").strip() != str(side):
        sh(f"settings put system user_rotation {side}")
