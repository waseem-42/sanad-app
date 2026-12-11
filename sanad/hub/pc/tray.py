"""The Sanad cloud in the Windows tray (2026-12-03): the PC app's always-there face.

- the cloud (hub/brand.py) shows Jarvis's mood; a keyboard replaces it while voice typing is active
- Talk / Type (2026-12-05): the menu switches Jarvis between talking (mic + voice) and typing (no mic, text answers,
  for when the user has no headphones on); in Type mode the icon is the dark tile and the tooltip says "Type mode"
- click: open Sanad (the /admin app window). Right-click menu (2026-12-06, rebuilt each time it opens so it's live):
  status lines on top (Jarvis's mood + mode, the desk phone's link, Claude / Codex waiting for an answer), Open Sanad,
  Talk to Jarvis, Go to > every /admin section, Talk / Type, Files + the files folder, copy the Pocket link,
  restart (with a notification), quit. Drawn dark in the app's colours with icons by traymenu.py (2026-12-06).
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
from drive import share
from config import APP_DIR, PORT

log = logging.getLogger("tray")
URL = f"http://localhost:{PORT}"
MOOD_OF = {"recording": "listen", "thinking": "think", "dictating": "dictate", "loading": "sleep"}
LABEL = {"idle": "Ready", "listen": "Listening", "think": "Thinking", "dictate": "Voice typing",
         "sleep": "Resting", "happy": "Got it", "alert": "Heads up"}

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
    """Open the native Sanad window when built; keep the browser fallback for source-only installs.
    Never raises (it runs from menu clicks): each way that fails falls through to the next one."""
    desktop = str(APP_DIR / "desktop" / "build" / "Sanad.exe")
    if os.path.isfile(desktop):
        try:
            subprocess.Popen([desktop] + desktop_args(path), creationflags=0x00000008)
            return
        except OSError as e:
            log.warning("tray: Sanad.exe didn't start (%r), using the browser", e)
    try:
        exe = edge()
        if exe:
            subprocess.Popen([exe, f"--app={URL}{path}"], creationflags=0x00000008)    # DETACHED_PROCESS
        else:
            os.startfile(URL + path)
    except OSError as e:
        log.warning("tray: couldn't open %s (%r)", path, e)


def _post(path: str) -> None:
    req = urllib.request.Request(URL + path, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        log.warning("tray %s: %r", path, e)


# Go to > : the /admin sections, in the sidebar's order (the Sanad window opens them with --page=<tab>)
SECTIONS = (("Home", "overview"), ("Buttons", "buttons"), ("Jarvis", "voice"), ("Brain", "brain"),
            ("Phone", "phone"), ("Files", "share"), ("PC", "system"), ("Remote", "remote"))


# Segoe Fluent Icons glyphs shown in the menu's left column (traymenu.py draws them)
ICONS = {"Open Sanad": "\uE8A7", "Talk to Jarvis": "\uE720", "Go to": "\uE700", "Files (Share and Drive)": "\uE8B7",
         "Open the files folder": "\uE838", "Copy the Sanad Pocket link": "\uE71B", "Restart Sanad": "\uE72C",
         "Quit Sanad": "\uE7E8", "Home": "\uE80F", "Buttons": "\uE8A9", "Jarvis": "\uE720", "Brain": "\uEA80",
         "Phone": "\uE8EA", "Files": "\uE8B7", "PC": "\uE7F4", "Remote": "\uE774"}


def look(text: str) -> tuple[str, str, str]:
    """How the dark menu draws a line: (icon glyph, status dot colour, kind). Status lines get a coloured dot:
    Jarvis listening orange / thinking blue / resting grey / else green; the phone green on USB, yellow on Wi-Fi,
    red when gone; Claude / Codex waiting orange."""
    if text.startswith("Jarvis · "):
        mood = text.split(" · ")[1]
        return "", {"Listening": "listen", "Thinking": "accent", "Voice typing": "accent",
                    "Resting": "dim", "Starting": "dim"}.get(mood, "ok"), "status"
    if text.startswith("Phone · "):
        return "", "bad" if "not" in text else "warn" if "Wi-Fi" in text else "ok", "status"
    if text.startswith("Claude / Codex"):
        return "", "orange", "status"
    return ICONS.get(text, ""), "", ""


def mood_for(state: str, night: bool, share_received: bool) -> str:
    mood = MOOD_OF.get(state, "idle")
    if share_received and mood != "dictate":
        return "happy"
    return "sleep" if mood == "idle" and night else mood


def status_lines(mood: str, typing: bool, status: dict) -> dict:
    """The menu's top lines: "Jarvis · Ready · Talk mode", "Phone · connected by USB" (when the hub knows), and
    "Claude / Codex is waiting for you" (only when a permission or question waits). Missing lines are ""."""
    phone = ""
    if "phone" in status:
        phone = "Phone · " + (("connected by Wi-Fi" if status.get("wifi") else "connected by USB")
                              if status["phone"] else "not connected")
    n = int(status.get("waiting") or 0)
    return {"jarvis": f"Jarvis · {LABEL.get(mood, 'Ready')} · {'Type' if typing else 'Talk'} mode", "phone": phone,
            "waiting": (f"Claude / Codex: {n} waiting for you" if n > 1 else "Claude / Codex is waiting for you") if n else ""}


def _restart() -> None:
    if _icon:
        try:
            _icon.notify("Sanad will be back in a few seconds.", "Restarting Sanad")
        except Exception:
            pass
    threading.Thread(target=_post, args=("/api/admin/restart",), daemon=True).start()


def _copy_pocket_link() -> None:
    try:
        from jarvis import assist
        from net import ports
        ip = ports.lan_ip()
        assist.copy_to_clipboard(f"http://{ip}:{PORT}/pocket")
        if _icon:
            _icon.notify("Open it on your phone, then Add to Home screen.", "Pocket link copied")
    except Exception as e:                      # no network / no clipboard: say so instead of failing silently
        log.warning("tray: pocket link: %r", e)
        if _icon:
            try:
                _icon.notify("Couldn't copy the link. Open Sanad > Phone to get it.", "Pocket link")
            except Exception:
                pass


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


def start(get_state, is_night, get_mode=lambda: "talk", set_mode=lambda mode: None, get_status=lambda: {}) -> bool:
    """get_state(): Jarvis's voice state ("idle", "recording", "thinking"...); is_night(): night mode on;
    get_mode() / set_mode(mode): Talk or Type; get_status(): {"phone": linked, "wifi": over Wi-Fi ADB, "waiting": n}.
    Returns False (and Sanad runs on without a tray) if pystray can't start."""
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
            cache[key] = brand.keyboard(64) if mood == "dictate" else brand.image(64, mood, dark=typing)
        return cache[key]

    def mood_now() -> str:
        return mood_for(get_state(), is_night(), time.time() < _happy_until)

    shown_lines = {"jarvis": "Jarvis · Starting", "phone": "", "waiting": ""}

    def refresh_lines() -> None:
        try:
            status = get_status() or {}
        except Exception as e:                  # never let a status read break the menu
            log.warning("tray status: %r", e)
            status = {}
        shown_lines.update(status_lines(mood_now(), get_mode() == "type", status))

    def line(key: str, action=None):
        """A status line: greyed text, or (with an action) a clickable one."""
        return pystray.MenuItem(lambda _item: shown_lines[key], action or (lambda: None), enabled=action is not None,
                                visible=lambda _item: bool(shown_lines[key]))

    def go(tab: str):
        return lambda: open_app(f"/admin#{tab}")

    def open_folder():
        try:
            share.SHARE_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(share.SHARE_DIR)
        except OSError as e:
            log.warning("tray: files folder: %r", e)

    menu = pystray.Menu(
        line("jarvis"),
        line("phone"),
        line("waiting", lambda: open_app("/admin#overview")),        # Home → AI sessions
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open Sanad", lambda: open_app(), default=True),
        pystray.MenuItem("Talk to Jarvis", go("voice")),
        pystray.MenuItem("Go to", pystray.Menu(*[pystray.MenuItem(name, go(tab)) for name, tab in SECTIONS])),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Talk: he listens and speaks", lambda: set_mode("talk"),
                         checked=lambda item: get_mode() != "type", radio=True),
        pystray.MenuItem("Type: no mic, text answers", lambda: set_mode("type"),
                         checked=lambda item: get_mode() == "type", radio=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Files (Share and Drive)", go("share")),
        pystray.MenuItem("Open the files folder", open_folder),
        pystray.MenuItem("Copy the Sanad Pocket link", _copy_pocket_link),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Restart Sanad", _restart),
        pystray.MenuItem("Quit Sanad", _quit),
    )

    try:                                        # Sanad's dark menu (traymenu.py); the plain one if that fails
        from pc import traymenu
        Icon = traymenu.icon_class(pystray.Icon, look, refresh_lines)
        dark = traymenu
    except Exception as e:
        log.warning("tray: plain menu (%r)", e)
        dark = None

        class Icon(pystray.Icon):
            """Rebuilds the menu right before it opens (pystray builds the Windows menu once)."""
            def _on_notify(self, wparam, lparam):
                if lparam == 0x0205 and hasattr(self, "_update_menu"):     # WM_RBUTTONUP
                    try:
                        refresh_lines()
                        self._update_menu()
                    except Exception as e:
                        log.warning("tray menu: %r", e)
                return super()._on_notify(wparam, lparam)

    _icon = Icon("Sanad", picture("sleep"), "Sanad · Starting", menu)
    share.listeners.append(_on_share)

    def moods():
        shown = ""
        while True:
            try:
                mood = mood_now()
                typing = get_mode() == "type"
                if (mood, typing) != shown:
                    _icon.icon = picture(mood, typing)
                    _icon.title = "Sanad · " + ("Type mode · " if typing else "") + LABEL.get(mood, "Ready")
                    shown = (mood, typing)
            except Exception as e:
                log.warning("tray mood: %r", e)
            time.sleep(0.4)

    def run():
        if dark:
            dark.per_monitor_dpi()              # this thread makes the tray's windows: crisp at any scaling
            dark.dark_frame()
        try:
            _icon.run(setup=lambda i: (setattr(i, "visible", True), threading.Thread(target=moods, daemon=True).start()))
        except Exception as e:
            log.warning("tray stopped: %r", e)

    threading.Thread(target=run, name="tray", daemon=True).start()
    log.info("tray started")
    return True
