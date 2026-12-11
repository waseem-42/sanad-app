"""Sanad (سند) hub launcher: `uv run python main.py` (autostart and /admin restart run this file).
The app is in server.py (core) + routes_phone.py / routes_admin.py / routes_net.py (endpoints)."""
import socket
import sys
import time

import uvicorn

import datadir                      # no hub imports: config is imported only after the data folder migration

HUB_MUTEX = "Local\\Sanad.Hub"     # held while a hub runs; the Sanad window reads it as "a hub is starting / running"
_held = None                        # the handle, kept for the life of the process (Windows frees it when the process ends)


def wait_for_port(seconds: float = 20) -> None:
    """After /api/admin/restart the old hub may still hold the port for a moment."""
    from config import HOST, PORT
    end = time.time() + seconds
    while time.time() < end:
        with socket.socket() as s:
            try:
                s.bind((HOST, PORT))
                return
            except OSError:
                time.sleep(0.5)


def single_hub(wait_s: float = 0, name: str = HUB_MUTEX):
    """One hub per Windows session (2026-12-04): a second start (the Sanad window's "Start the hub", the Startup
    shortcut while one already runs) used to open hub.log, audio and adb, then fail on the port: two hubs fighting over
    the phone and the mic. Returns the mutex handle (keep it), or None when another hub holds it after wait_s
    (a restart's new hub waits for the old one to exit). Off Windows: always lets the hub run."""
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.WaitForSingleObject.restype = ctypes.c_uint32
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.CreateMutexW(None, False, name)
    if not handle:
        return True                     # can't tell: don't block the hub over it
    end = time.time() + wait_s
    while True:
        if k32.WaitForSingleObject(handle, 0) in (0, 0x80):      # WAIT_OBJECT_0, WAIT_ABANDONED (old hub crashed)
            return handle
        if time.time() >= end:
            k32.CloseHandle(handle)
            return None
        time.sleep(0.5)


if __name__ == "__main__":
    waiting = "--wait-port" in sys.argv
    _held = single_hub(25 if waiting else 0)
    if _held is None:
        print("Another Sanad hub is already running.", file=sys.stderr)
        sys.exit(0)
    # runtime state -> sanad/data/ (once; review step 3.4b): with the mutex held (no other hub uses the files) and
    # before config is imported (its paths are fixed then). server.init() writes what moved to hub.log.
    datadir.migrate()
    if waiting:
        wait_for_port()
    from config import HOST, PORT
    import server
    server.init()               # after the wait: hub.log, settings.json, history (importing it does nothing)
    uvicorn.run(server.app, host=HOST, port=PORT, log_level="warning")
