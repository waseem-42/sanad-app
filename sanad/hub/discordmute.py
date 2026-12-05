"""Is the user muted in Discord? Read from Discord's own tray icon.

Discord has no local API for this without an approved OAuth app (RPC `rpc.voice.read`), so we look at the icon.
While in a voice channel, Discord's tray icon is a green ring (mic on) or a mic with a red slash (muted / deafened);
outside a call it is the normal logo. We find the icon with UI Automation (taskbar notification area, a button
whose name contains "Discord"), copy those few pixels from the screen and count saturated red vs green pixels.

The icon keeps the red slash after leaving a call while muted, so "in a call" comes from Discord's audio
sessions instead (an Active render/capture session = in a call; see _discord_streaming).
read() -> "live" | "muted" | None. None = not in a call, or the icon is hidden in the overflow (^) menu.
When something covers the taskbar (full-screen game) the screen copy would see the game, so we ask the taskbar
to draw itself instead (PrintWindow with PW_RENDERFULLCONTENT; tested with Overwatch full screen).
Must run on EXEC (one thread with COM initialised and per-monitor DPI awareness, so UIA rects = screen pixels)."""
import ctypes
import logging
import time
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("discord")

_uia = None
_cond = None
_rect: tuple[int, int, int, int] | None = None
_rect_at = 0.0
RECT_TTL = 10.0          # re-find the icon this often (tray icons move when others appear / disappear)
MIN_PIXELS = 6           # saturated pixels needed to call it red / green (a 40x60 tray button, icon ~24 px)


def _init_thread() -> None:
    import comtypes          # importing it first in this thread already initialises COM here
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass                 # already initialised (any apartment works for these calls)
    try:
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except Exception:
        pass


EXEC = ThreadPoolExecutor(max_workers=1, thread_name_prefix="discord", initializer=_init_thread)


def _setup() -> None:
    global _uia, _cond
    if _uia is not None:
        return
    import comtypes.client as cc
    cc.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U
    _uia = cc.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
    _cond = _uia.CreatePropertyCondition(U.UIA_AutomationIdPropertyId, "NotifyItemIcon")


def _find_rect() -> tuple[int, int, int, int] | None:
    import win32gui
    _setup()
    tray = win32gui.FindWindow("Shell_TrayWnd", None)
    if not tray:
        return None
    from comtypes.gen import UIAutomationClient as U
    root = _uia.ElementFromHandle(tray)
    items = root.FindAll(U.TreeScope_Descendants, _cond)
    for i in range(items.Length):
        el = items.GetElement(i)
        if "discord" in (el.CurrentName or "").lower():
            r = el.CurrentBoundingRectangle
            w, h = r.right - r.left, r.bottom - r.top
            if w > 4 and h > 4:
                return r.left, r.top, w, h
    return None


def _grab(x: int, y: int, w: int, h: int) -> bytes:
    import win32con
    import win32gui
    import win32ui
    hdc = win32gui.GetDC(0)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    mem.SelectObject(bmp)
    try:
        mem.BitBlt((0, 0), (w, h), src, (x, y), win32con.SRCCOPY)
        return bmp.GetBitmapBits(True)          # BGRA rows
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(0, hdc)


def _grab_taskbar(x: int, y: int, w: int, h: int) -> bytes | None:
    """The icon's pixels from the taskbar itself (PrintWindow, full content): works while a full-screen game
    covers the taskbar, where a screen copy would only see the game."""
    import win32gui
    import win32ui
    tray = win32gui.FindWindow("Shell_TrayWnd", None)
    if not tray:
        return None
    l, t, r, b = win32gui.GetWindowRect(tray)
    tw, th = r - l, b - t
    x, y = x - l, y - t
    if tw <= 0 or th <= 0 or x < 0 or y < 0 or x + w > tw or y + h > th:
        return None
    hdc = win32gui.GetWindowDC(tray)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, tw, th)
    mem.SelectObject(bmp)
    try:
        if not ctypes.windll.user32.PrintWindow(tray, mem.GetSafeHdc(), 2):    # PW_RENDERFULLCONTENT
            return None
        bits = bmp.GetBitmapBits(True)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(tray, hdc)
    return b"".join(bits[(row * tw + x) * 4:(row * tw + x + w) * 4] for row in range(y, y + h))


def _visible(x: int, y: int, w: int, h: int) -> bool:
    """The taskbar really is what's on screen at the icon (not a full-screen app on top of it)."""
    import win32gui
    try:
        top = win32gui.GetAncestor(win32gui.WindowFromPoint((x + w // 2, y + h // 2)), 2)   # GA_ROOT
        return win32gui.GetClassName(top) == "Shell_TrayWnd"
    except Exception:
        return False


def classify(bgra: bytes) -> str | None:
    red = green = 0
    for i in range(0, len(bgra) - 3, 4):
        b, g, r = bgra[i], bgra[i + 1], bgra[i + 2]
        hi, lo = max(r, g, b), min(r, g, b)
        if hi - lo <= 50:
            continue
        if r == hi:
            red += 1
        elif g == hi:
            green += 1
    if red >= MIN_PIXELS and red >= green:
        return "muted"
    if green >= MIN_PIXELS:
        return "live"
    return None


_enum = None
_active_n = 0            # consecutive reads with a Discord audio stream running / not running
_idle_n = 0
IN_CALL_AFTER = 2        # reads (s) of an active stream before we call it a call (a notification sound is ~1 s)
LEFT_AFTER = 3           # reads (s) with no active stream before we call the call over


def _discord_streaming() -> bool:
    """Discord has an audio stream running (speakers or mic). True during a call, even muted / deafened;
    outside a call its sessions sit Inactive. Needed because the tray icon keeps the red mute slash after you
    leave a call while muted (the mute setting stays on)."""
    global _enum
    import comtypes
    import psutil
    from pycaw.pycaw import IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator
    from pycaw.constants import CLSID_MMDeviceEnumerator
    if _enum is None:
        _enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator,
                                          comtypes.CLSCTX_INPROC_SERVER)
    for flow in (0, 1):                                   # render, capture
        devs = _enum.EnumAudioEndpoints(flow, 1)          # DEVICE_STATE_ACTIVE
        for i in range(devs.GetCount()):
            mgr = devs.Item(i).Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None) \
                .QueryInterface(IAudioSessionManager2)
            sessions = mgr.GetSessionEnumerator()
            for j in range(sessions.GetCount()):
                c = sessions.GetSession(j).QueryInterface(IAudioSessionControl2)
                if c.GetState() != 1:                     # AudioSessionStateActive
                    continue
                try:
                    if "discord" in psutil.Process(c.GetProcessId()).name().lower():
                        return True
                except Exception:
                    pass
    return False


_in_call = False


def in_call() -> bool:
    """_discord_streaming() with a little hysteresis (called once a second)."""
    global _active_n, _idle_n, _in_call
    if _discord_streaming():
        _active_n, _idle_n = _active_n + 1, 0
    else:
        _active_n, _idle_n = 0, _idle_n + 1
    if _active_n >= IN_CALL_AFTER:
        _in_call = True
    elif _idle_n >= LEFT_AFTER:
        _in_call = False
    return _in_call


def read() -> str | None:
    global _rect, _rect_at
    if not in_call():
        return None
    now = time.time()
    if _rect is None or now - _rect_at > RECT_TTL:
        _rect, _rect_at = _find_rect(), now
    if _rect is None:
        return None
    if _visible(*_rect):
        bits = _grab(*_rect)                      # cheap: just the icon's pixels from the screen
    else:
        bits = _grab_taskbar(*_rect)              # covered (full-screen game): ask the taskbar to draw itself
        if bits is None:
            return None
    state = classify(bits)
    if state is None:
        _rect_at = 0.0          # maybe the icon moved: look it up again next time
    return state
