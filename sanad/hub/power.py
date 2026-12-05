"""Follow the PC's power state with a hidden window (Windows only sends these messages to top-level windows).

shutdown / restart / log off  -> "shutdown"      sleep / hibernate -> "suspend"     wake from sleep -> "resume"
monitor turns off / on        -> "display_off" / "display_on"
The handler runs on the window thread and must be quick (Windows gives a few seconds at shutdown).
"""
import ctypes
import ctypes.wintypes as w
import logging
import threading

log = logging.getLogger("power")

WM_QUERYENDSESSION, WM_ENDSESSION, WM_POWERBROADCAST = 0x11, 0x16, 0x218
PBT_APMSUSPEND, PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC, PBT_POWERSETTINGCHANGE = 0x4, 0x7, 0x12, 0x8013

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", ctypes.c_ubyte * 8)]


# GUID_CONSOLE_DISPLAY_STATE {6FE69556-704A-47A0-8F24-C28D936FDA47}: 0 off, 1 on, 2 dimmed
DISPLAY_STATE = GUID(0x6FE69556, 0x704A, 0x47A0, (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))


class POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", GUID), ("DataLength", w.DWORD), ("Data", w.DWORD)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", w.HINSTANCE), ("hIcon", w.HICON), ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = w.HWND
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.RegisterPowerSettingNotification.argtypes = [w.HANDLE, ctypes.POINTER(GUID), w.DWORD]
user32.RegisterPowerSettingNotification.restype = w.HANDLE

_keep = []   # keep ctypes callbacks alive


def start(handler) -> None:
    """handler(kind: str) is called on the power thread."""
    def run():
        last_display = [None]

        def safe(kind):
            try:
                log.info("PC power event: %s", kind)
                handler(kind)
            except Exception:
                log.exception("power handler failed (%s)", kind)

        def proc(hwnd, msg, wp, lp):
            if msg == WM_QUERYENDSESSION:
                return 1
            if msg == WM_ENDSESSION and wp:
                safe("shutdown")
                return 0
            if msg == WM_POWERBROADCAST:
                if wp == PBT_APMSUSPEND:
                    safe("suspend")
                elif wp in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                    if wp == PBT_APMRESUMEAUTOMATIC:          # sent once per wake; RESUMESUSPEND may follow
                        safe("resume")
                elif wp == PBT_POWERSETTINGCHANGE and lp:
                    s = ctypes.cast(lp, ctypes.POINTER(POWERBROADCAST_SETTING)).contents
                    state = s.Data
                    if last_display[0] is not None and state != last_display[0] and state in (0, 1):
                        safe("display_on" if state == 1 else "display_off")
                    last_display[0] = state
                return 1
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        wndproc = WNDPROC(proc)
        _keep.append(wndproc)
        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW(lpfnWndProc=wndproc, hInstance=hinst, lpszClassName="SanadPower")
        user32.RegisterClassW(ctypes.byref(wc))
        hwnd = user32.CreateWindowExW(0, "SanadPower", "Sanad power", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            log.warning("power window failed: %s", ctypes.get_last_error())
            return
        user32.RegisterPowerSettingNotification(hwnd, ctypes.byref(DISPLAY_STATE), 0)   # DEVICE_NOTIFY_WINDOW_HANDLE
        log.info("watching PC shutdown / sleep / display")
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    threading.Thread(target=run, name="power", daemon=True).start()
