"""Is an app using the PC microphone or camera right now? (the same data as the taskbar mic / camera icons).
Idea taken from PhoneBox's "On air" widget. Windows privacy consent store: an entry whose last use started but
has not stopped. Desktop apps must still be running (a crash leaves the entry behind)."""
import logging
import time
import winreg

import psutil

log = logging.getLogger("onair")

BASE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
# always-on audio routers / helpers: not a "call"
DEFAULT_IGNORE = ["voicemeeter", "voicemeeterpro", "voicemeeter8", "voicemeeter8x64", "voicemeeterpro_x64",
                  "audiodg", "nvcontainer", "nvidia broadcast", "python", "pythonw", "sanad", "ffmpeg"]


def _subkeys(key):
    i = 0
    while True:
        try:
            yield winreg.EnumKey(key, i)
        except OSError:
            return
        i += 1


def _in_use(key) -> int:
    try:
        start = winreg.QueryValueEx(key, "LastUsedTimeStart")[0]
        stop = winreg.QueryValueEx(key, "LastUsedTimeStop")[0]
    except OSError:
        return 0
    return start if stop == 0 and start > 0 else 0


def apps_using(capability: str, running: set[str], ignore: set[str]) -> list[str]:
    out: list[str] = []
    stale = (int(time.time()) + 11644473600 - 12 * 3600) * 10_000_000     # FILETIME 12 h ago
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, BASE + "\\" + capability)
    except OSError:
        return out
    with root:
        for name in _subkeys(root):
            try:
                sub = winreg.OpenKey(root, name)
            except OSError:
                continue
            with sub:
                if name == "NonPackaged":
                    for exe in _subkeys(sub):
                        try:
                            with winreg.OpenKey(sub, exe) as k:
                                if not _in_use(k):
                                    continue
                        except OSError:
                            continue
                        friendly = exe.replace("#", "\\").rsplit("\\", 1)[-1].removesuffix(".exe")
                        if friendly.lower() in running and friendly.lower() not in ignore:
                            out.append(friendly)
                else:
                    start = _in_use(sub)
                    if start and start > stale:
                        friendly = name.split("_")[0].split(".")[-1]
                        if friendly.lower() not in ignore:
                            out.append(friendly)
    return sorted(set(out), key=str.lower)


def read(ignore: list[str]) -> dict:
    running = set()
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "").lower()
        running.add(n.removesuffix(".exe"))
    ig = {x.lower() for x in ignore}
    return {"mic": apps_using("microphone", running, ig), "cam": apps_using("webcam", running, ig)}
