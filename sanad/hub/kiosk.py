"""Put the phone into Sanad panel mode whenever it (re)connects: screen on, dim, Chrome on the panel page."""
import logging
import re
import time

from adb_link import adb
from config import PORT

log = logging.getLogger("kiosk")

URL = f"http://localhost:{PORT}/"
BRIGHTNESS = 40          # 0-255; AMOLED, keep it low
paused = False           # set while webcam mode owns the screen
asleep = False           # screen meant to be off (PC asleep/off, display off, night "off" style)
NEVER = "2147483647"     # screen_off_timeout "never"
opened_at = 0.0          # last setup_and_open() start (server.screen_keep_loop waits for it before reopening)


def sh(cmd: str) -> str:
    return adb("shell", cmd, timeout=15).stdout


def focus() -> str:
    # `dumpsys window windows` has no mCurrentFocus line on Android 10 (J6): the fullscreen tap never ran (2026-11-21)
    return sh("dumpsys window 2>/dev/null | grep -m1 mCurrentFocus") or ""


def url_bar_visible() -> bool:
    return toolbar_bottom() is not None


def toolbar_bottom() -> int | None:
    """Bottom edge (px) of Chrome's toolbar, or None when Chrome is already fullscreen."""
    sh("uiautomator dump /data/local/tmp/kiosk.xml")
    xml = sh("cat /data/local/tmp/kiosk.xml") or ""
    if "com.android.chrome:id/url_bar" not in xml:
        return None
    m = re.search(r'resource-id="com\.android\.chrome:id/control_container"[^>]*bounds="\[\d+,\d+\]\[\d+,(\d+)\]"', xml)
    return int(m.group(1)) if m else 0


def header_point(bottom: int) -> tuple[int, int]:
    """A harmless spot on the page header (the "سند" title row), just under Chrome's toolbar.
    Works for any screen: A7 1920x1080 @3x, J6 1480x720 @2x (2026-11-19)."""
    size = re.search(r"(\d+)x(\d+)", sh("wm size").split("Override")[-1])
    dens = re.search(r"(\d+)\s*$", sh("wm density").strip())
    w, h = (int(size.group(1)), int(size.group(2))) if size else (1920, 1080)
    scale = int(dens.group(1)) / 160 if dens else 3.0
    rot = re.search(r"mRotation=ROTATION_(\d+)", sh("dumpsys window | grep -m1 -o 'mRotation=ROTATION_[0-9]*'"))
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
    """PC off / asleep: screen off, normal timeout so a touch doesn't keep it lit forever."""
    global asleep
    asleep = True
    sh("settings put system screen_off_timeout 30000; svc power stayon false; input keyevent KEYCODE_SLEEP")
    log.info("phone screen off (PC asleep/off)")


def wake_phone() -> None:
    """Light wake (PC display back on): screen on with panel settings; the page is still open."""
    global asleep
    asleep = False
    sh(f"svc power stayon true; settings put system screen_off_timeout {NEVER}; input keyevent KEYCODE_WAKEUP")
    unlock()
    log.info("phone screen on")


def unlock() -> None:
    """After a sleep the swipe lock screen covers Chrome: the page is hidden and its mic stops.
    `wm dismiss-keyguard` removes it (no PIN on this phone; verified on Android 7, 2026-11-18)."""
    time.sleep(0.6)
    sh("wm dismiss-keyguard")


def setup_and_open() -> None:
    global asleep, opened_at
    if paused:
        return
    asleep = False
    opened_at = time.time()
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
    sh(f"am start -a android.intent.action.VIEW -d {URL} "
       "--es com.android.browser.application_id deck com.android.chrome")
    time.sleep(5)
    for _ in range(3):
        clear_popups()
        # the J6's Chrome 81 window is "com.google.android.apps.chrome.Main", not ChromeTabbedActivity (2026-11-22)
        if "com.android.chrome/" not in focus():
            time.sleep(2)
            continue
        bottom = toolbar_bottom()
        if bottom is None:
            break                                                # already fullscreen
        x, y = header_point(bottom)
        sh(f"input tap {x} {y}")     # header area: user gesture -> fullscreen + audio unlock
        time.sleep(2)
    clear_popups()
    sync_rotation()
    log.info("Sanad opened on phone")


def keep_awake() -> None:
    """Put "never" back if something lowered the screen timeout. J6, 2026-11-24: ~50 s after a phone boot Samsung's
    Device Care (com.samsung.android.lool) cut screen_off_timeout to 600000 (its 10 min maximum), after the kiosk
    had set "never". stayon doesn't help while ACC pauses charging (the phone isn't "plugged"), so the panel went
    dark 10 min after every touch and its mic stopped. The hub calls this every minute (server.screen_keep_loop)."""
    if paused or asleep:
        return
    now = sh("settings get system screen_off_timeout").strip()
    if now.isdigit() and now != NEVER:
        sh(f"settings put system screen_off_timeout {NEVER}")
        log.info("phone screen timeout was %s ms; set back to never", now)


def landscape_side() -> int | None:
    """The landscape side the screen shows now (1 or 3), else the saved one, else None."""
    m = re.search(r"mRotation=ROTATION_(\d+)", sh("dumpsys window | grep -m1 -o 'mRotation=ROTATION_[0-9]*'"))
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
