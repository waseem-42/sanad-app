"""Sanad Remote (2026-12-04): see and control this PC from Sanad itself, no other app. On the S22: Sanad Pocket -> Remote.
On a laptop: http://<this PC>:8765/remote in a browser (from outside the home over Tailscale, like /admin).

routes_remote.py serves the page (web/remote.*) and /ws/remote: while a signed-in viewer has the page open it sends
JPEG frames of one monitor (only when the picture changed) and the pointer position, and takes mouse / wheel / key /
text events back. The screen is captured ONLY during such a session: nothing runs in the background (the screen rule
in CLAUDE.md). The PC's /admin activity feed says when a session starts and ends.

Who may connect: the hub is LAN / tailnet only (server.LanOnly + SameOriginOnly) and /admin has no password (the
user's choice), so seeing and driving the PC needs one more key: the remote password (sanad/data/remote.key, gitignored,
never on a page, in a log or spoken; set_password / new_password). A right password gives that device a random token in an HttpOnly cookie; only its sha256 is
kept (sanad/data/remote_devices.json, gitignored). 5 wrong passwords in a row = 5 minutes locked. /admin -> PC -> Remote
lists the devices (Forget) and live sessions (End). A new password signs every device out.

Real side effects, all faked in tests/conftest.py and eval_jarvis.sandbox(): _grab (the screenshot), _monitors,
_cursor, actions._pointer (mouse) and actions._keybd / actions.type_text (keys). Running as the user, it can't see
the lock screen or Windows' admin (UAC) prompts. (RustDesk did this job for one day and was removed on 2026-12-04:
the user wants Sanad to be the only tool.)
"""
import ctypes
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
import threading
import time

from pc import actions
from config import REMOTE_DEVICES_FILE, REMOTE_KEY_FILE

log = logging.getLogger("remote_view")

DEVICES_FILE = REMOTE_DEVICES_FILE
KEY_FILE = REMOTE_KEY_FILE
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"   # no 0/O/1/l/I: typed on a phone
PASSWORD_RE = re.compile(r"[A-Za-z0-9!#$%&*+\-.:=?@^_~]{8,64}")
COOKIE = "sanad_remote"
TOKEN_DAYS = 180                       # a device that hasn't connected for this long must sign in again
MAX_DEVICES = 20
MAX_TRIES, LOCK_S = 5, 300             # wrong passwords in a row -> locked for 5 minutes
MAX_VIEWERS = 3
FPS = 20                               # was 15 while a frame took ~140 ms to capture (see _grab)
# width the picture is scaled down to (0 = as is), JPEG quality. "auto" picks by what the viewer's screen can show.
PRESETS = {"fast": (960, 45), "balanced": (1280, 62), "sharp": (1920, 75), "full": (0, 82)}
BUTTONS = ("left", "right", "middle")

_lock = threading.Lock()
_fails: list[float] = []
sessions: dict[str, "Session"] = {}


# ------------------------------------------------------------------ password + signed-in devices
def password_set() -> bool:
    try:
        return len(KEY_FILE.read_text(encoding="ascii").strip()) >= 8
    except (OSError, UnicodeDecodeError):
        return False


def set_password(password: str) -> str:
    """A new remote password (8-64 letters / digits / simple symbols). Every signed-in device must sign in again."""
    password = (password or "").strip()
    if not PASSWORD_RE.fullmatch(password):
        return "Use 8 to 64 letters, digits or simple symbols (no spaces or quotes)."
    KEY_FILE.write_text(password, encoding="ascii")
    forget_all()
    return "New remote password saved. Every device must sign in again."


def new_password() -> str:
    return set_password("".join(secrets.choice(ALPHABET) for _ in range(18)))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _load() -> list[dict]:
    try:
        devs = json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
        return [d for d in devs if isinstance(d, dict) and d.get("hash")] if isinstance(devs, list) else []
    except (OSError, ValueError):
        return []


def _save(devs: list[dict]) -> None:
    tmp = DEVICES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(devs, indent=1), encoding="utf-8")
    tmp.replace(DEVICES_FILE)


def device_name(user_agent: str) -> str:
    """A short name for the device list: "Sanad Pocket (Android)", "Chrome on Windows"..."""
    ua = user_agent or ""
    os_ = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                ("Mac OS", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if k in ua), "")
    if "SanadPocket" in ua:
        return "Sanad Pocket" + (f" ({os_})" if os_ else "")
    if "SanadDesktop" in ua:
        return "Sanad app" + (f" ({os_})" if os_ else "")
    app = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                                ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "A browser")
    return f"{app} on {os_}" if os_ else app


def locked_for() -> int:
    """Seconds until a password may be tried again (0 = now)."""
    with _lock:
        if len(_fails) < MAX_TRIES:
            return 0
        return max(0, int(_fails[-1] + LOCK_S - time.time()))


def login(password: str, user_agent: str = "", ip: str = "") -> tuple[bool, str, str | None]:
    """(ok, text for the page, token). The token goes into the device's cookie; only its hash is kept."""
    left = locked_for()
    if left:
        return False, f"Too many wrong passwords. Try again in {max(1, (left + 59) // 60)} min.", None
    try:
        real = KEY_FILE.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        real = ""
    if len(real) < 8:
        return False, "No remote password yet. Set one at the PC: Admin → PC → Remote.", None
    if not hmac.compare_digest(hashlib.sha256((password or "").encode("utf-8")).digest(),
                               hashlib.sha256(real.encode("utf-8")).digest()):
        with _lock:
            if len(_fails) >= MAX_TRIES:
                _fails.clear()                       # the lock ran out: a fresh count
            _fails.append(time.time())
            n = MAX_TRIES - len(_fails)
        log.warning("remote: wrong password from %s", ip)
        return False, "Wrong password." + (f" {n} more tries." if 0 < n < 3 else ""), None
    with _lock:
        _fails.clear()
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        devs = _load()
        devs.append({"id": secrets.token_hex(4), "name": device_name(user_agent), "hash": _hash(token),
                     "added": now, "seen": now, "ip": ip})
        _save(devs[-MAX_DEVICES:])
    log.info("remote: new device signed in from %s (%s)", ip, device_name(user_agent))
    return True, "Signed in.", token


def device_for(token: str | None) -> dict | None:
    """The signed-in device this cookie belongs to, or None (unknown, forgotten or unused for TOKEN_DAYS)."""
    if not token or len(token) > 200:
        return None
    h = _hash(token)
    now = int(time.time())
    with _lock:
        devs = _load()
        for d in devs:
            if hmac.compare_digest(d["hash"], h):
                if now - int(d.get("seen", 0)) > TOKEN_DAYS * 86400:
                    return None
                if now - int(d.get("seen", 0)) > 3600:       # don't write the file on every request
                    d["seen"] = now
                    _save(devs)
                return {k: v for k, v in d.items() if k != "hash"}
    return None


def devices() -> list[dict]:
    live = {s.device.get("id") for s in sessions.values()}
    return [{"id": d.get("id"), "name": d.get("name"), "added": d.get("added"), "seen": d.get("seen"),
             "ip": d.get("ip"), "live": d.get("id") in live} for d in _load()]


def forget(dev_id: str) -> bool:
    with _lock:
        devs = _load()
        keep = [d for d in devs if d.get("id") != dev_id]
        if len(keep) == len(devs):
            return False
        _save(keep)
    end_sessions(dev_id, "This device was signed out at the PC.")
    return True


def forget_all() -> None:
    """Every device must sign in again (after a new password)."""
    with _lock:
        if DEVICES_FILE.exists():
            _save([])
    end_sessions(None, "The remote password changed. Sign in again.")


# ------------------------------------------------------------------ the screen (only during a session)
class _DpiAware:
    """Real pixels on a scaled (125 % / 150 %) screen: this thread only, like actions._mouse."""

    def __enter__(self):
        self.old = None
        try:
            self.old = ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass

    def __exit__(self, *exc):
        if self.old:
            ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(self.old))


def _monitors() -> list[tuple[int, int, int, int]]:
    """Every monitor as (left, top, right, bottom) in real pixels, the primary one first."""
    rects: list[tuple] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_long * 4),
                              ctypes.c_void_p)

    def cb(_h, _dc, rect, _lp):
        rects.append(tuple(rect.contents))
        return 1
    with _DpiAware():
        ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(cb), None)
    rects.sort(key=lambda r: (r[0] != 0 or r[1] != 0, r[0], r[1]))     # the primary monitor sits at (0, 0)
    return rects or [(0, 0, 1920, 1080)]


def _cursor() -> tuple[int, int] | None:
    pt = (ctypes.c_long * 2)()
    with _DpiAware():
        if not ctypes.windll.user32.GetCursorPos(pt):
            return None
    return pt[0], pt[1]


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


class _BMI(ctypes.Structure):
    _fields_ = [("hdr", _BMIH), ("colors", ctypes.c_uint32 * 3)]


_gdi = threading.local()       # per thread: a screen DC + a bitmap of the monitor's size, kept between frames


def _gdi_api():
    """Own WinDLL handles with 64-bit-safe signatures (windll's are shared with other modules)."""
    if getattr(_gdi, "api", None) is None:
        u, g, H = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32"), ctypes.c_void_p
        u.GetDC.restype, u.GetDC.argtypes = H, [H]
        u.ReleaseDC.argtypes = [H, H]
        g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = H, [H]
        g.CreateCompatibleBitmap.restype, g.CreateCompatibleBitmap.argtypes = H, [H, ctypes.c_int, ctypes.c_int]
        g.SelectObject.restype, g.SelectObject.argtypes = H, [H, H]
        g.DeleteObject.argtypes = [H]
        g.DeleteDC.argtypes = [H]
        g.BitBlt.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, H, ctypes.c_int, ctypes.c_int,
                             ctypes.c_uint32]
        g.GetDIBits.argtypes = [H, H, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        _gdi.api = (u, g)
    return _gdi.api


def _gdi_free() -> None:
    u, g = _gdi_api()
    if getattr(_gdi, "mem", None):
        g.DeleteObject(_gdi.bmp)
        g.DeleteDC(_gdi.mem)
        u.ReleaseDC(None, _gdi.screen)
    _gdi.mem = _gdi.bmp = _gdi.screen = _gdi.size = None


def _grab(box: tuple[int, int, int, int]):
    """THE screenshot of a session (a PIL image). Faked in tests and the eval.
    One BitBlt of just this monitor into a bitmap kept between frames (~10x faster than PIL's ImageGrab, which
    copied the whole desktop and then cropped: 127 ms a frame at 2560x1440, the remote's lag, 2026-12-04)."""
    from PIL import Image
    l, t, r, b = box
    w, h = r - l, b - t
    u, g = _gdi_api()
    with _DpiAware():
        if getattr(_gdi, "size", None) != (w, h):
            if getattr(_gdi, "size", None):
                _gdi_free()
            _gdi.screen = u.GetDC(None)
            _gdi.mem = g.CreateCompatibleDC(_gdi.screen)
            _gdi.bmp = g.CreateCompatibleBitmap(_gdi.screen, w, h)
            g.SelectObject(_gdi.mem, _gdi.bmp)
            _gdi.buf = ctypes.create_string_buffer(w * h * 4)
            _gdi.size = (w, h)
        if not g.BitBlt(_gdi.mem, 0, 0, w, h, _gdi.screen, l, t, 0x00CC0020):      # SRCCOPY
            _gdi_free()                                    # the secure desktop (lock screen, UAC): start over next time
            raise OSError("can't copy the screen")
        bmi = _BMI()
        bmi.hdr.biSize, bmi.hdr.biWidth, bmi.hdr.biHeight = ctypes.sizeof(_BMIH), w, -h     # -h: top row first
        bmi.hdr.biPlanes, bmi.hdr.biBitCount = 1, 32
        if g.GetDIBits(_gdi.mem, _gdi.bmp, 0, h, _gdi.buf, ctypes.byref(bmi), 0) != h:
            _gdi_free()
            raise OSError("can't read the screen copy")
    return Image.frombuffer("RGB", (w, h), _gdi.buf, "raw", "BGRX", 0, 1)    # BGRX -> RGB: decoded into a new image


def encode(im, width: int, quality: int) -> tuple[bytes, bytes]:
    """(JPEG, signature): scaled down to `width` (0 = as is). The signature tells an unchanged picture apart."""
    from PIL import Image
    if width and im.width > width:
        f = im.width / width
        im = im.reduce(round(f)) if abs(f - round(f)) < 0.02 else im.resize((width, max(1, round(im.height / f))),
                                                                             Image.BILINEAR)
    if im.mode != "RGB":
        im = im.convert("RGB")
    sig = hashlib.blake2b(im.tobytes(), digest_size=16).digest()
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), sig


def pick_preset(name: str, view_w: int = 0, css_w: int = 0) -> tuple[int, int]:
    if name in PRESETS:
        return PRESETS[name]
    view_w, css_w = int(view_w or 0), int(css_w or 0)     # "auto": the viewer's width in real pixels / CSS pixels
    if 0 < view_w <= 1000:
        return PRESETS["fast"]
    if 0 < css_w <= 1000:                      # a phone: 2340 real pixels on the S22, but a 6" screen; 1280 px frames
        return PRESETS["balanced"]             # are half the size of "sharp" and encode 3x faster (less lag)
    return PRESETS["sharp"] if view_w >= 1700 else PRESETS["balanced"]


# ------------------------------------------------------------------ one viewer
_VK_OK = set(range(0x08, 0xFF)) - {0x0A, 0x0B, 0x0E, 0x0F}
_EXT = {0xA3, 0xA5, 0x5C, 0x2C, 0x6F, 0x90}     # right Ctrl / Alt / Win, Print Screen, numpad /, Num Lock


def _kflags(vk: int, up: bool) -> int:
    return (1 if vk in actions._EXTENDED or vk in _EXT else 0) | (2 if up else 0)


class Session:
    """One open /remote page: which monitor, the picture size, and every key / button it holds down (all let go
    when it closes, so a dropped phone never leaves Ctrl or the mouse button pressed on the PC)."""

    def __init__(self, device: dict, ip: str):
        self.id = secrets.token_hex(4)
        self.device = device
        self.ip = ip
        self.since = int(time.time())
        self.mon = 0
        self.preset = "auto"
        self.view_w = 0
        self.css_w = 0
        self.box = _monitors()[0]
        self.last_sig: bytes | None = None
        self.ended: str | None = None          # a reason = the page is told and closed
        self.held_keys: set[int] = set()
        self.held_buttons: set[str] = set()

    # -- picture
    def monitors(self) -> list[dict]:
        return [{"w": r[2] - r[0], "h": r[3] - r[1]} for r in _monitors()]

    def frame(self) -> bytes | None:
        """A JPEG of the monitor, or None when nothing changed since the last one sent."""
        mons = _monitors()
        self.mon = min(self.mon, len(mons) - 1)
        self.box = mons[self.mon]
        width, quality = pick_preset(self.preset, self.view_w, self.css_w)
        jpg, sig = encode(_grab(self.box), width, quality)
        if sig == self.last_sig:
            return None
        self.last_sig = sig
        return jpg

    def pointer(self) -> list[float] | None:
        """The PC's pointer as fractions of this monitor (None = on another monitor)."""
        c = _cursor()
        l, t, r, b = self.box
        if not c or not (l <= c[0] < r and t <= c[1] < b):
            return None
        return [round((c[0] - l) / (r - l), 4), round((c[1] - t) / (b - t), 4)]

    def configure(self, msg: dict) -> None:
        if "mon" in msg:
            self.mon = max(0, min(int(msg.get("mon") or 0), len(_monitors()) - 1))
        if msg.get("preset") in ("auto", *PRESETS):
            self.preset = msg["preset"]
        if "view_w" in msg:
            self.view_w = max(0, min(int(msg.get("view_w") or 0), 10000))
        if "css_w" in msg:
            self.css_w = max(0, min(int(msg.get("css_w") or 0), 10000))
        self.last_sig = None                   # send a fresh picture right away

    # -- input
    def _px(self, msg: dict) -> tuple[int, int] | None:
        try:
            x, y = float(msg["x"]), float(msg["y"])
        except (KeyError, TypeError, ValueError):
            return None
        if x != x or y != y:                   # NaN
            return None
        l, t, r, b = self.box
        x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
        return min(l + round(x * (r - l)), r - 1), min(t + round(y * (b - t)), b - 1)

    def handle(self, msg: dict) -> None:
        """One event from the page: m(ove), d(own) / u(p) a button, w(heel), k(ey) down/up, t(ext)."""
        kind = msg.get("t")
        if kind == "m":
            p = self._px(msg)
            if p:
                actions._pointer("move", *p)
        elif kind in ("d", "u"):
            b = msg.get("b") if msg.get("b") in BUTTONS else "left"
            p = self._px(msg)
            if kind == "u" and b not in self.held_buttons:
                return
            actions._pointer(f"{b}_{'down' if kind == 'd' else 'up'}", *(p or (None, None)))
            (self.held_buttons.add if kind == "d" else self.held_buttons.discard)(b)
        elif kind == "w":
            p = self._px(msg)
            for axis, op in (("dy", "wheel"), ("dx", "hwheel")):
                try:
                    n = int(msg.get(axis) or 0)
                except (TypeError, ValueError):
                    n = 0
                if n:
                    actions._pointer(op, *(p or (None, None)), data=max(-2400, min(2400, n)))
                    p = None
        elif kind == "k":
            try:
                vk = int(msg.get("vk"))
            except (TypeError, ValueError):
                return
            if vk not in _VK_OK:
                return
            up = bool(msg.get("up"))
            if up and vk not in self.held_keys:
                return
            actions._keybd(vk, _kflags(vk, up))
            (self.held_keys.discard if up else self.held_keys.add)(vk)
        elif kind == "t":
            text = str(msg.get("s") or "")[:2000]
            if text:
                actions.type_text(text)

    def release_all(self) -> None:
        for vk in list(self.held_keys):
            actions._keybd(vk, _kflags(vk, True))
        for b in list(self.held_buttons):
            actions._pointer(f"{b}_up")
        self.held_keys.clear()
        self.held_buttons.clear()


def open_session(device: dict, ip: str) -> Session | None:
    with _lock:
        if len(sessions) >= MAX_VIEWERS:
            return None
        s = Session(device, ip)
        sessions[s.id] = s
    return s


def close_session(s: Session) -> None:
    try:
        s.release_all()
    finally:
        with _lock:
            sessions.pop(s.id, None)


def end_sessions(dev_id: str | None = None, why: str = "Ended at the PC.") -> int:
    """Close live sessions (all, or one device's). The page shows `why`."""
    n = 0
    for s in list(sessions.values()):
        if dev_id is None or s.device.get("id") == dev_id:
            s.ended = why
            n += 1
    return n


def live() -> list[dict]:
    return [{"id": s.id, "device": s.device.get("name"), "ip": s.ip, "since": s.since} for s in sessions.values()]


def describe(enabled: bool, tailscale: str | None = None) -> str:
    """Jarvis / status: is Sanad Remote on, how to reach it, who's connected (never the password)."""
    if not enabled:
        return "Remote control is off. Say 'turn on remote desktop' to let your phone or laptop control this PC."
    who = live()
    now = (f" {', '.join(sorted({w['device'] or 'A device' for w in who}))} is connected right now."
           if who else " Nobody is connected right now.")
    away = f" From outside, use Tailscale: {tailscale}:8765/remote on a laptop." if tailscale else ""
    return ("Remote control is on. On your phone open Sanad and tap Remote; on a laptop open this PC's "
            "address with :8765/remote." + away + now)

