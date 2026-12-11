"""Jarvis looks at the PC screen, only when asked (2026-11-26): "explain the thing at the top right of my screen".

capture() takes ONE screenshot of the monitor the mouse is on, crops it to the part the user named, marks the mouse
pointer with a red ring, and saves it as a JPEG in sanad/data/.jarvis/screen/ (git-ignored). Claude reads it (the local
model has no vision) and brain deletes it right after. Nothing here runs on its own: no timers, no background capture.
Tests fake capture() (tests/conftest.py); the pure parts (parse_region, region_box) are tested directly.
"""
import ctypes
import logging
import re
import time
import uuid

from config import JARVIS_CWD

log = logging.getLogger("screen")

SHOT_DIR = JARVIS_CWD / "screen"
MAX_SIDE = 1568            # Claude scales larger images down to about this anyway; small text stays readable
MOUSE_W, MOUSE_H = 1100, 750
REGIONS = ["full", "top_left", "top_right", "bottom_left", "bottom_right", "top", "bottom", "left", "right",
           "center", "mouse", "window"]
SPOKEN = {"full": "the whole screen", "top_left": "the top left of the screen", "top_right": "the top right of the "
          "screen", "bottom_left": "the bottom left of the screen", "bottom_right": "the bottom right of the screen",
          "top": "the top of the screen", "bottom": "the bottom of the screen", "left": "the left side of the screen",
          "right": "the right side of the screen", "center": "the middle of the screen",
          "mouse": "the area around the mouse pointer", "window": "the window in front"}
# fraction boxes (x0, y0, x1, y1) of the monitor; halves overlap a little so a thing on the line isn't cut
FRACTIONS = {"full": (0, 0, 1, 1), "top_left": (0, 0, .55, .55), "top_right": (.45, 0, 1, .55),
             "bottom_left": (0, .45, .55, 1), "bottom_right": (.45, .45, 1, 1), "top": (0, 0, 1, .55),
             "bottom": (0, .45, 1, 1), "left": (0, 0, .55, 1), "right": (.45, 0, 1, 1), "center": (.2, .2, .8, .8)}


def parse_region(text: str) -> str:
    """Which part of the screen the user means, from their words. Default: the whole screen."""
    t = " " + re.sub(r"[^a-z ]", " ", (text or "").lower()) + " "
    t = re.sub(r"\s+", " ", t)
    if re.search(r" (?:mouse|cursor|pointer|pointing|hovering)\b", t):
        return "mouse"
    top = re.search(r" (?:top|upper|up)\b", t)
    bottom = re.search(r" (?:bottom|lower|down)\b", t)
    left = re.search(r" left\b", t)
    right = re.search(r" right\b(?! now)", t)
    if top and right:
        return "top_right"
    if top and left:
        return "top_left"
    if bottom and right:
        return "bottom_right"
    if bottom and left:
        return "bottom_left"
    if top:
        return "top"
    if bottom:
        return "bottom"
    if left:
        return "left"
    if right:
        return "right"
    if re.search(r" (?:middle|center|centre)\b", t):
        return "center"
    # after the places: "explain this app in the middle down" is the bottom, not the window in front (2026-11-26)
    if re.search(r" (?:this|the|that|current|active|open) (?:window|app|program)\b", t) and " screen" not in t:
        return "window"
    return "full"


def region_box(region: str, mon: tuple, cursor: tuple | None = None, window: tuple | None = None) -> tuple:
    """(left, top, right, bottom) to crop, in screen pixels, inside the monitor rect `mon`."""
    ml, mt, mr, mb = mon
    w, h = mr - ml, mb - mt
    if region == "window" and window:
        l, t, r, b = window
        box = (max(l, ml), max(t, mt), min(r, mr), min(b, mb))
        if box[2] - box[0] > 50 and box[3] - box[1] > 50:
            return box
        region = "full"
    if region == "mouse" and cursor:
        cx = min(max(cursor[0] - MOUSE_W // 2, ml), max(ml, mr - MOUSE_W))
        cy = min(max(cursor[1] - MOUSE_H // 2, mt), max(mt, mb - MOUSE_H))
        return (cx, cy, min(cx + MOUSE_W, mr), min(cy + MOUSE_H, mb))
    fx0, fy0, fx1, fy1 = FRACTIONS.get(region, FRACTIONS["full"])
    return (ml + round(w * fx0), mt + round(h * fy0), ml + round(w * fx1), mt + round(h * fy1))


# ------------------------------------------------------------ the real capture (Windows)
def _physical():
    """Monitors, cursor and front window in real pixels (the hub isn't DPI-aware; screenshots are)."""
    import win32api
    import win32gui
    user32 = ctypes.windll.user32
    old = None
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # per-monitor aware v2, this thread only
    except (AttributeError, OSError):
        pass
    try:
        mons = [win32api.GetMonitorInfo(h)["Monitor"] for h, _, _ in win32api.EnumDisplayMonitors()]
        cursor = win32api.GetCursorPos()
        try:
            window = win32gui.GetWindowRect(win32gui.GetForegroundWindow())
        except Exception:
            window = None
    finally:
        if old:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    return mons, cursor, window


def pointer_words(fx: float, fy: float) -> str:
    """Where the pointer is in the image, in words, for a model that gets no ring (the local one talks about it)."""
    col = "left" if fx < 0.34 else "right" if fx > 0.66 else "middle"
    row = "top" if fy < 0.34 else "bottom" if fy > 0.66 else "middle"
    spot = "center" if col == row == "middle" else f"{row} {col}".replace("middle middle", "center")
    return f"The user's mouse pointer is near the {spot} of this image."


def plain_path(path: str) -> str:
    """The same screenshot without the red ring (saved next to it when a ring was drawn)."""
    return path[:-4] + "-plain.jpg"


def capture(region: str = "full") -> tuple[str, str, bool]:
    """Blocking. One screenshot -> (jpg path, what it shows in words, mouse ring drawn). With a ring, a copy
    without it is saved at plain_path(path) and the pointer's place in words in `last_pointer` (for the local model,
    which says "a red circle highlighting..." instead of ignoring the ring, 2026-11-26)."""
    global last_pointer
    from PIL import ImageDraw, ImageGrab
    region = region if region in REGIONS else "full"
    mons, cursor, window = _physical()
    mon = next((m for m in mons if m[0] <= cursor[0] < m[2] and m[1] <= cursor[1] < m[3]), mons[0])
    img = ImageGrab.grab(all_screens=True)
    vx, vy = min(m[0] for m in mons), min(m[1] for m in mons)          # the image starts at the virtual screen corner
    l, t, r, b = region_box(region, mon, cursor, window)
    shot = img.crop((l - vx, t - vy, r - vx, b - vy)).convert("RGB")
    ring = l <= cursor[0] < r and t <= cursor[1] < b
    plain = None
    last_pointer = ""
    if ring:                                       # screenshots don't include the pointer: show where it is
        plain = shot.copy()
        last_pointer = pointer_words((cursor[0] - l) / max(1, r - l), (cursor[1] - t) / max(1, b - t))
        d = ImageDraw.Draw(shot)
        x, y = cursor[0] - l, cursor[1] - t
        for rad, width in ((26, 4), (30, 2)):
            d.ellipse((x - rad, y - rad, x + rad, y + rad), outline=(255, 0, 0), width=width)
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    for old in list(SHOT_DIR.glob("*.png")) + list(SHOT_DIR.glob("*.jpg")):   # never kept (a crash may leave one)
        if time.time() - old.stat().st_mtime > 60:
            old.unlink(missing_ok=True)
    path = SHOT_DIR / f"shot-{uuid.uuid4().hex[:8]}.jpg"
    for im, where_to in ((shot, path), (plain, plain_path(str(path)))):
        if im is None:
            continue
        if max(im.size) > MAX_SIDE:
            scale = MAX_SIDE / max(im.size)
            im = im.resize((round(im.width * scale), round(im.height * scale)))
        im.save(where_to, "JPEG", quality=85)      # ~140 KB: quick to send (2026-11-26)
    log.info("screenshot of %s (%dx%d)", region, *shot.size)
    return str(path), SPOKEN.get(region, "the screen"), ring


last_pointer = ""


# ------------------------------------------------------------ clicking things the user names (2026-11-26)
def grab_plain(region: str = "full"):
    """Blocking. One screenshot for finding something to click: (PIL image without any ring, its box (l, t, r, b) in
    screen pixels). Not saved anywhere. Tests fake this (conftest)."""
    from PIL import ImageGrab
    region = region if region in REGIONS else "full"
    mons, cursor, window = _physical()
    mon = next((m for m in mons if m[0] <= cursor[0] < m[2] and m[1] <= cursor[1] < m[3]), mons[0])
    img = ImageGrab.grab(all_screens=True)
    vx, vy = min(m[0] for m in mons), min(m[1] for m in mons)
    box = region_box(region, mon, cursor, window)
    return img.crop((box[0] - vx, box[1] - vy, box[2] - vx, box[3] - vy)).convert("RGB"), box


FRAME_SIDE = 1280         # screen sharing with Gemini Live: big enough to read text, small to send (~100 KB)


def grab_frame(region: str = "full") -> bytes:
    """Blocking. One JPEG of the monitor the mouse is on (or the part named), for Gemini Live's video input while
    the user shares their screen in a live call (gemini_live.LiveCall.share) or asks it to look. Not saved anywhere.
    Tests fake this (conftest)."""
    import io
    img, _box = grab_plain(region)
    if max(img.size) > FRAME_SIDE:
        scale = FRAME_SIDE / max(img.size)
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=70)
    return out.getvalue()


def pointer_place() -> tuple[tuple[int, int], str]:
    """Blocking. Where the mouse pointer is: (x, y) in screen pixels, and in words on its monitor ("near the bottom
    right of the screen"). Tests fake this (conftest)."""
    mons, cursor, _ = _physical()
    ml, mt, mr, mb = next((m for m in mons if m[0] <= cursor[0] < m[2] and m[1] <= cursor[1] < m[3]), mons[0])
    words = pointer_words((cursor[0] - ml) / max(1, mr - ml), (cursor[1] - mt) / max(1, mb - mt))
    words = words.replace("this image", "the screen").replace("The user's mouse pointer is ", "")
    return (int(cursor[0]), int(cursor[1])), words.rstrip(".")


def mark(img, x: int, y: int):
    """A copy with a red ring at (x, y): what Jarvis clicked, for his conversation in /admin and the naming check."""
    from PIL import ImageDraw
    out = img.copy()
    d = ImageDraw.Draw(out)
    for rad, width in ((16, 3), (20, 2)):
        d.ellipse((x - rad, y - rad, x + rad, y + rad), outline=(255, 0, 0), width=width)
    return out


# ------------------------------------------------------------ copies for the Jarvis chat in /admin (2026-11-26)
SEEN_DIR = JARVIS_CWD / "seen"     # git-ignored with .jarvis; served only to /admin (LAN) by routes_admin
SEEN_KEEP = 30                     # the last 30 looks...
SEEN_DAYS = 7                      # ...and none older than a week
SEEN_SIDE = 960
SEEN_NAME = re.compile(r"^[0-9a-f]{12}\.jpg$")


def keep_for_chat(path: str) -> str | None:
    """A small copy of what Jarvis looked at, for his conversation in /admin (the user asked to see it there).
    Returns its file name, None if there was nothing to copy. Old copies are removed here."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            if max(im.size) > SEEN_SIDE:
                scale = SEEN_SIDE / max(im.size)
                im = im.resize((round(im.width * scale), round(im.height * scale)))
            SEEN_DIR.mkdir(parents=True, exist_ok=True)
            name = uuid.uuid4().hex[:12] + ".jpg"
            im.save(SEEN_DIR / name, "JPEG", quality=72)
    except (OSError, ValueError):
        return None
    prune_seen()
    return name


def prune_seen(now: float | None = None) -> None:
    now = time.time() if now is None else now
    files = sorted(SEEN_DIR.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True) if SEEN_DIR.exists() else []
    for k, p in enumerate(files):
        if k >= SEEN_KEEP or now - p.stat().st_mtime > SEEN_DAYS * 86400:
            p.unlink(missing_ok=True)
