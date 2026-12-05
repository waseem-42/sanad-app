"""The Sanad cloud in the Windows tray (2026-12-03): the PC app's always-there face.

- the icon is the cloud (hub/brand.py) and shows Jarvis's mood: idle, listening, thinking, typing, asleep at night
- Talk / Type (2026-12-05): the menu switches Jarvis between talking (mic + voice) and typing (no mic, text answers,
  for when the user has no headphones on); in Type mode the icon is the dark tile and the tooltip says "Type mode"
- click: open Sanad (the /admin app window); menu: Talk to Jarvis, Share shelf, the shared folder, copy the phone app's link,
  restart the hub, quit Sanad
- a Windows notification when the phone (Sanad Pocket) puts a file or note on the Share shelf

Runs in its own thread (pystray). server.lifespan starts it; nothing here is imported by the tests' hub fakes.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request

import brand
import share
from config import PORT

log = logging.getLogger("tray")
URL = f"http://localhost:{PORT}"
MOOD_OF = {"recording": "listen", "thinking": "think", "dictating": "listen", "loading": "sleep"}
LABEL = {"idle": "Ready", "listen": "Listening", "think": "Thinking", "sleep": "Resting", "happy": "Got it", "alert": "Heads up"}

_icon = None
_happy_until = 0.0


def edge() -> str | None:
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.isfile(p):
            return p
    return shutil.which("msedge")


def desktop_args(path: str) -> list[str]:
    """The Sanad window's arguments for an /admin path: "/admin#voice" -> ["--page=voice"] (the window opens that
    section, or brings the open window there). Only plain section names go through."""
    page = path.partition("#")[2].strip().lower()
    return [f"--page={page}"] if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", page) else []


def open_app(path: str = "/admin") -> None:
    """Open the native Sanad window when built; keep the browser fallback for source-only installs."""
    desktop = os.path.join(os.path.dirname(os.path.dirname(__file__)), "desktop", "build", "Sanad.exe")
    if os.path.isfile(desktop):
        subprocess.Popen([desktop] + desktop_args(path), creationflags=0x00000008)
        return
    exe = edge()
    if exe:
        subprocess.Popen([exe, f"--app={URL}{path}"], creationflags=0x00000008)    # DETACHED_PROCESS
    else:
        os.startfile(URL + path)


def _post(path: str) -> None:
    req = urllib.request.Request(URL + path, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        log.warning("tray %s: %r", path, e)


def _copy_pocket_link() -> None:
    import assist
    import ports
    ip = ports.lan_ip()
    assist.copy_to_clipboard(f"http://{ip}:{PORT}/pocket")
    if _icon:
        _icon.notify("Open it on your phone, then Add to Home screen.", "Pocket link copied")


def _on_share(item: dict) -> None:
    global _happy_until
    if item.get("from") != "phone" or _icon is None:
        return
    _happy_until = time.time() + 4
    title = "Note from your phone" if item.get("kind") == "text" else "From your phone"
    body = item.get("text", "")[:200] if item.get("kind") == "text" else f"{item.get('name')} is on the Share shelf"
    try:
        _icon.notify(body, title)
    except Exception as e:
        log.warning("tray notify: %r", e)


def _quit(icon, _item=None) -> None:
    log.info("quit from the tray")
    icon.stop()
    threading.Timer(0.3, os._exit, (0,)).start()


def start(get_state, is_night, get_mode=lambda: "talk", set_mode=lambda mode: None) -> bool:
    """get_state(): Jarvis's voice state ("idle", "recording", "thinking"...); is_night(): night mode on;
    get_mode() / set_mode(mode): Talk or Type. Returns False (and Sanad runs on without a tray) if pystray can't start."""
    global _icon
    try:
        import pystray
    except ImportError:
        log.warning("tray: pystray isn't installed (uv sync)")
        return False
    cache: dict[str, object] = {}

    def picture(mood: str, typing: bool = False):
        key = mood + (":type" if typing else "")
        if key not in cache:
            cache[key] = brand.image(64, mood, dark=typing)     # Type mode: blue cloud on a black tile
        return cache[key]

    menu = pystray.Menu(
        pystray.MenuItem("Open Sanad", lambda: open_app(), default=True),
        pystray.MenuItem("Talk to Jarvis", lambda: open_app("/admin#voice")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Talk (he listens and speaks)", lambda: set_mode("talk"),
                         checked=lambda item: get_mode() != "type", radio=True),
        pystray.MenuItem("Type (no mic, text answers)", lambda: set_mode("type"),
                         checked=lambda item: get_mode() == "type", radio=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Share shelf", lambda: open_app("/admin#share")),
        pystray.MenuItem("Open the shared folder", lambda: (share.SHARE_DIR.mkdir(exist_ok=True), os.startfile(share.SHARE_DIR))),
        pystray.MenuItem("Copy the phone app's link", _copy_pocket_link),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Restart Sanad", lambda: _post("/api/admin/restart")),
        pystray.MenuItem("Quit Sanad", _quit),
    )
    _icon = pystray.Icon("Sanad", picture("sleep"), "Sanad · Starting", menu)
    share.listeners.append(_on_share)

    def moods():
        shown = ""
        while True:
            try:
                state = get_state() or "idle"
                mood = "happy" if time.time() < _happy_until else MOOD_OF.get(state, "idle")
                if mood == "idle" and is_night():
                    mood = "sleep"
                typing = get_mode() == "type"
                if (mood, typing) != shown:
                    _icon.icon = picture(mood, typing)
                    _icon.title = "Sanad · " + ("Type mode · " if typing else "") + LABEL.get(mood, "Ready")
                    shown = (mood, typing)
            except Exception as e:
                log.warning("tray mood: %r", e)
            time.sleep(0.4)

    def run():
        try:
            _icon.run(setup=lambda i: (setattr(i, "visible", True), threading.Thread(target=moods, daemon=True).start()))
        except Exception as e:
            log.warning("tray stopped: %r", e)

    threading.Thread(target=run, name="tray", daemon=True).start()
    log.info("tray started")
    return True
