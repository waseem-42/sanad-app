"""Whitelisted PC actions, shared by the button grid and the voice assistant."""
import ctypes
import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.parse

from config import CREATE_NO_WINDOW, PROJECTS_DIR

log = logging.getLogger("actions")

_start_apps: dict[str, str] | None = None   # lower(name) -> AppID
_real_names: dict[str, str] = {}             # lower(name) -> name as shown in the Start menu
_indexed_at = 0.0


def start_apps(refresh: bool = False) -> dict[str, str]:
    """Everything in the Start menu (Win32 + Store apps), via Get-StartApps."""
    global _start_apps, _indexed_at
    if _start_apps is None or refresh:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", creationflags=CREATE_NO_WINDOW,
        ).stdout
        items = json.loads(out or "[]")
        if isinstance(items, dict):
            items = [items]
        items = [i for i in items if i.get("Name")]
        _real_names.clear()
        _real_names.update({i["Name"].strip().lower(): i["Name"].strip() for i in items})
        _start_apps = {i["Name"].strip().lower(): i["AppID"] for i in items}
        _indexed_at = time.time()
        log.info("indexed %d start-menu apps", len(_start_apps))
    return _start_apps


def real_name(lower: str) -> str:
    return _real_names.get(lower, lower.title())


# Start-menu entries nobody asks for by voice (docs, uninstallers, SDK tools, ...)
JUNK = re.compile(
    r"\b(uninstall|help|manual|docs?|documentation|read ?me|release notes|faqs?|website|on the web|what is new|"
    r"samples?|support center|get started|odbc|x86|wow|debuggable|verifier|cert kit|sdk|development kit|"
    r"cross tools|native tools|developer (command prompt|powershell)|iscsi|install additional|vulkan|gpuview|"
    r"performance (analyzer|recorder)|component services|print management|local security policy|steps recorder|"
    r"memory diagnostic|recovery drive|defragment|maintenance tool|speed test|tools for|ise)\b", re.I)


def friendly(name: str) -> str:
    """'Adobe Photoshop 2026' -> 'Adobe Photoshop', 'Python 3.12 (64-bit)' -> 'Python', 'Blender 5.1' -> 'Blender'."""
    n = re.sub("[™®©�]", "", name)                        # ™ ® © and broken characters
    n = re.sub(r"\((x64|x86|64-bit|32-bit|preview|beta)\)", "", n, flags=re.I).strip()
    n = re.sub(r"\s*\([^)]*\)$", "", n) if not n.lower().startswith("idle") else n   # "Git FAQs (...)" -> "Git FAQs"
    cut = re.sub(r"\s+(x64|20\d\d(\.\d+)*|v?\d+(\.\d+)+)(\s.*)?$", "", n, flags=re.I)
    if cut.count("(") == cut.count(")"):
        n = cut
    return re.sub(r"\s+", " ", n).strip() or name.strip()


def app_names(hidden: list[str] | None = None) -> list[str]:
    """Apps worth knowing by name (friendly, de-duplicated): for Whisper's vocabulary and the LLM prompt."""
    hide = {h.strip().lower() for h in (hidden or [])}
    out, seen = [], set()
    for low in sorted(start_apps()):
        if JUNK.search(low) or low in hide:
            continue
        f = friendly(real_name(low))
        if f.lower() in seen or f.lower() in hide:
            continue
        seen.add(f.lower())
        out.append(f)
    return out


# Plain English words: Whisper already spells these right, so they don't need room in its prompt
COMMON = set("""calculator character map command prompt palette computer management control panel panels disk cleanup
event viewer file explorer game bar live captions magnifier media player movies tv narrator notepad on-screen keyboard
performance monitor phone link photos registry editor remote desktop connection resource run services settings snipping
tool tools system configuration information task manager scheduler terminal voice access backup security firewall with
advanced defender click to do store studio app launcher software server client render team generator proxy raw utility
output matrix bands graphic eq mod installer view streamer the and & of for windows microsoft adobe maxon blackmagic
google nvidia remote cloud effects bridge encoder pro desktop player studio creative center after bit model macro
buttons neat download uninstaller git bash cmd gui idle python edge steam virtual visual banana cinema glorious resolve
illustrator chrome discord minecraft docker ubuntu xbox blender premiere photoshop""".split())
VENDORS = re.compile(r"^(adobe|microsoft|maxon|blackmagic|google|windows)\s+", re.I)


def vocab_words(names: list[str]) -> list[str]:
    """Words from app names that Whisper might misspell, each once, in the given order:
    ['Adobe Photoshop', 'Bambu Studio', 'Stremio'] -> ['Photoshop', 'Bambu', 'Stremio']. Plain words are skipped."""
    out, seen = [], set()
    for n in names:
        for w in re.findall(r"[A-Za-z][A-Za-z0-9+'.-]*[A-Za-z0-9+]|[A-Za-z]{2,}", VENDORS.sub("", n)):
            if w.lower() in COMMON or w.lower() in seen or len(w) < 3:
                continue
            seen.add(w.lower())
            out.append(w)
    return out


# spoken nickname -> app name, set from /admin (settings.json "jarvis.aliases")
USER_ALIASES: dict[str, str] = {}

# not installed? open the website instead
WEB_APPS = {
    "whatsapp": "https://web.whatsapp.com", "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com", "calendar": "https://calendar.google.com",
    "google maps": "https://maps.google.com", "maps": "https://maps.google.com",
    "google translate": "https://translate.google.com", "translate": "https://translate.google.com",
    "spotify": "https://open.spotify.com", "netflix": "https://www.netflix.com", "telegram": "https://web.telegram.org",
    "instagram": "https://www.instagram.com", "twitter": "https://x.com", "x": "https://x.com",
    "facebook": "https://www.facebook.com", "tiktok": "https://www.tiktok.com", "reddit": "https://www.reddit.com",
    "github": "https://github.com", "linkedin": "https://www.linkedin.com", "twitch": "https://www.twitch.tv",
    "snapchat": "https://web.snapchat.com", "gemini": "https://gemini.google.com", "notion": "https://www.notion.so",
    "figma": "https://www.figma.com", "canva": "https://www.canva.com", "outlook": "https://outlook.live.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai", "amazon": "https://www.amazon.sa",
    "shahid": "https://shahid.mbc.net", "google photos": "https://photos.google.com", "photos": "https://photos.google.com",
}

ALIASES = {
    "cmd": "command prompt", "command line": "command prompt", "terminal": "terminal",
    "powershell": "windows powershell", "browser": "google chrome", "chrome": "google chrome",
    "edge": "microsoft edge", "explorer": "file explorer", "files": "file explorer",
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "obs": "obs studio", "davinci": "davinci resolve", "resolve": "davinci resolve",
    "settings": "settings", "task manager": "task manager", "calculator": "calculator",
}

FOLDERS = {
    "downloads": "~\\Downloads", "download": "~\\Downloads", "documents": "~\\Documents",
    "desktop": "~\\Desktop", "pictures": "~\\Pictures", "photos": "~\\Pictures", "videos": "~\\Videos",
    "music": "~\\Music", "projects": str(PROJECTS_DIR), "project": str(PROJECTS_DIR),
}


_KNOWN_FOLDER = re.compile(r"^\{([0-9A-Fa-f-]{36})\}(\\.*)$")


def _known_folder(guid: str) -> str | None:
    """{6D809377-...} -> C:\\Program Files (Windows' known-folder ids, as Get-StartApps writes them)."""
    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]
    g = GUID()
    if ctypes.windll.ole32.CLSIDFromString(f"{{{guid}}}", ctypes.byref(g)):
        return None
    p = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)):
        return None
    out = p.value
    ctypes.windll.ole32.CoTaskMemFree(p)
    return out


def app_missing(app_id: str) -> bool:
    """True for a Start-menu entry whose program file is gone (an old version uninstalled after we indexed).
    Store apps (Microsoft.WindowsCalculator_...!App) and anything we can't resolve count as present."""
    if not app_id.lower().endswith(".exe"):
        return False
    m = _KNOWN_FOLDER.match(app_id)
    if m:
        base = _known_folder(m.group(1))
        return bool(base) and not os.path.exists(base + m.group(2))
    return os.path.isabs(app_id) and not os.path.exists(app_id)


def find_app(name: str, _retry: bool = True) -> tuple[str, str] | None:
    hit = _find_app(name)
    stale = hit is not None and app_missing(hit[1])
    if (hit is None and _retry and time.time() - _indexed_at > 60) or stale:
        start_apps(refresh=True)          # installed after the hub started, or this version was uninstalled
        hit = _find_app(name)
        if hit is not None and app_missing(hit[1]):
            log.info("find_app %r: %s is gone from disk", name, hit[1])
            hit = None
    return hit


def _version(name: str) -> tuple[int, ...]:
    """'blender 5.3' -> (5, 3); no version -> ()."""
    m = re.search(r"(\d+(?:\.\d+)*)\s*$", name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _find_app(name: str) -> tuple[str, str] | None:
    apps = start_apps()
    q = re.sub(r"^(the|my)\s+", "", name.lower().strip().rstrip(".!?"))
    q = re.sub(r"\s+(app|application|program)$", "", q)
    strip = lambda t: re.sub(r"^(the|my)\s+", "", t.strip().lower())
    user = {strip(k): v.strip().lower() for k, v in USER_ALIASES.items() if k.strip() and v.strip()}
    q = user.get(q, q)
    q = ALIASES.get(q, q)
    if q in apps:
        return q, apps[q]
    # substring first ("chrome" -> "google chrome"), then fuzzy
    subs = [n for n in apps if q in n]
    if subs:
        # shortest name wins; same length ("blender 5.1" / "blender 5.3") -> installed, then the newest version
        n = min(subs, key=lambda s: (len(s), app_missing(apps[s]), tuple(-x for x in _version(s))))
        return n, apps[n]
    close = difflib.get_close_matches(q, list(apps), n=1, cutoff=0.6)
    if close:
        return close[0], apps[close[0]]
    # speech recognition splits/garbles names ("stream i o" -> "stremio"): compare without spaces/dots
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s)
    sq = {squash(n): n for n in apps}
    close = difflib.get_close_matches(squash(q), list(sq), n=1, cutoff=0.75)
    return (sq[close[0]], apps[sq[close[0]]]) if close else None


# ---------------------------------------------------------------- verification: did it really happen?
_user32 = ctypes.windll.user32
_ENUM = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def _title(h) -> str:
    n = _user32.GetWindowTextLengthW(h)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(h, buf, n + 1)
    return buf.value


def windows() -> dict:
    """Visible top-level windows: handle -> title."""
    out = {}

    def cb(h, _):
        if _user32.IsWindowVisible(h):
            t = _title(h)
            if t:
                out[h] = t
        return True
    _user32.EnumWindows(_ENUM(cb), 0)
    return out


def _app_words(name: str) -> list[str]:
    stop = {"the", "app", "microsoft", "google", "windows", "studio", "for"}
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2 and w not in stop]
    return words or [name.lower()]


def wait_for_window(name: str, before: dict, timeout: float = 6.0) -> bool:
    """True once a NEW window of this app appears (its title or program name has the app's words).
    Any other new window doesn't count: "Open Blender" said "Opened" when nothing started (2026-11-28)."""
    words = _app_words(name)
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())

    def ours(h, title: str) -> bool:
        t = title.lower()
        exe = _window_exe(h)
        return any(w in t or (exe and w in exe) for w in words) or (exe and squash(name) in exe)
    fg0 = _user32.GetForegroundWindow()
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(0.35)
        if any(ours(h, t) for h, t in windows().items() if h not in before):
            return True
        fg = _user32.GetForegroundWindow()
        if fg and fg != fg0 and ours(fg, _title(fg)):          # was open already and came to the front
            return True
    return False


# ---------------------------------------------------------------- actions

def _already_open(label: str) -> bool:
    words = _app_words(label)
    return any(any(w in t.lower() for w in words) for t in windows().values())


def open_app(name: str) -> str:
    before = windows()
    hit = find_app(name)
    if not hit:
        # last resort: a program on PATH (cmd, notepad, ...), opened in its own window
        exe = shutil.which(name.strip().split()[0]) if name.strip() else None
        if not exe:
            url = WEB_APPS.get(re.sub(r"\s+(app|web|website)$", "", name.lower().strip().rstrip(".!?")))
            if url:
                open_url(url)
                return f"Opened {name.strip().title()}."      # user: no "isn't installed" explanation
            return f"I couldn't find an app called {name}."
        subprocess.Popen([exe], creationflags=subprocess.CREATE_NEW_CONSOLE)
        label = name
    else:
        n, app_id = hit
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=CREATE_NO_WINDOW)
        label = friendly(real_name(n))
    if wait_for_window(label, before):
        return f"Opened {label}."
    if _already_open(label):        # single-window apps (Discord, Spotify) just come to the front
        return f"Opened {label}."
    log.info("open_app %s: no window after 6 s", label)
    return f"I started {label}, but no window showed up yet. It may still be loading."


NEVER_CLOSE = {"sanad", "python", "pythonw", "explorer", "shellexperiencehost", "searchhost", "startmenuexperiencehost",
               "textinputhost", "applicationframehost", "lockapp", "dwm", "csrss", "winlogon", "systemsettings"}
WM_CLOSE = 0x0010


def _window_exe(h) -> str:
    import psutil
    pid = ctypes.c_ulong()
    _user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    try:
        return os.path.splitext(psutil.Process(pid.value).name())[0].lower()
    except Exception:
        return ""


def close_app(name: str) -> str:
    """Closes an app's windows the polite way (WM_CLOSE, like clicking X: it may still ask to save).
    Matches the program's exe name first ("chrome", "discord"), then window titles."""
    q = re.sub(r"^(the|my)\s+", "", name.lower().strip().rstrip(".!?"))
    q = re.sub(r"\s+(app|application|program|window|windows)$", "", q)
    hit = find_app(q, _retry=False)
    label = friendly(real_name(hit[0])) if hit else q.title()
    words = set(_app_words(q)) | (set(_app_words(label)) if hit else set())
    wins = [(h, t, _window_exe(h)) for h, t in windows().items() if not _user32.GetWindow(h, 4)]   # 4 = GW_OWNER
    uwp = [w for w in wins if w[2] == "applicationframehost"]          # Store apps (Calculator, Settings…)
    wins = [w for w in wins if w[2] and w[2] not in NEVER_CLOSE]
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    pick = [w for w in wins if any(squash(x) in w[2] or w[2] in squash(x) for x in words if len(x) > 2)]
    if not pick:
        pick = [w for w in wins + uwp if all(x in w[1].lower() for x in words)]
    if not pick:
        return f"{label} isn't open."
    for h, _, _ in pick:
        _user32.PostMessageW(h, WM_CLOSE, 0, 0)
    log.info("close_app %r -> %s", name, [(t[:40], e) for _, t, e in pick])
    time.sleep(0.8)
    left = [h for h, _, _ in pick if _user32.IsWindow(h) and _user32.IsWindowVisible(h)]
    if left:
        return f"I asked {label} to close, but it's still open. It may be asking to save something."
    return f"Closed {label}."


def open_path(path: str) -> str:
    p = os.path.expandvars(os.path.expanduser(path))
    if not os.path.exists(p):
        return f"{path} doesn't exist."
    os.startfile(p)
    return f"Opened {os.path.basename(p.rstrip('\\/')) or p}."


def open_in_code(path: str) -> str:
    """A folder or file in VS Code (the Brain page's "Open in VS Code"). Code.exe directly, never through a shell."""
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
    if not os.path.exists(p):
        return f"{path} doesn't exist."
    local = os.environ.get("LOCALAPPDATA", "")
    for exe in (os.path.join(local, "Programs", "Microsoft VS Code", "Code.exe"),
                os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Microsoft VS Code", "Code.exe")):
        if os.path.isfile(exe):
            subprocess.Popen([exe, p], creationflags=0x08000000)
            return f"Opened {os.path.basename(p.rstrip(chr(92) + '/')) or p} in VS Code."
    return "VS Code isn't installed on this PC."


def reveal_path(path: str) -> str:
    """Explorer with the file selected (Share: "Show in folder"; also for files that are never opened by a tap)."""
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
    if not os.path.exists(p):
        return f"{path} doesn't exist."
    subprocess.Popen(["explorer.exe", "/select,", p])
    return f"Showing {os.path.basename(p)} in its folder."


# ---------------------------------------------------------------- /admin → PC → System tools (pctools.py, 2026-12-07)
# The real side effects of "end task", "lower priority" and "free up space" live here so tests/conftest.py and
# eval_jarvis.sandbox() fake them all (never a real kill or delete in a test). pctools.py decides WHAT; these do it.
def end_processes(pids: list[int]) -> tuple[int, int]:
    """End these processes (terminate, then kill after 3 s). Returns (ended, failed)."""
    import psutil
    procs = []
    for pid in pids:
        try:
            p = psutil.Process(pid)
            p.terminate()
            procs.append(p)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=3)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    gone2, alive2 = psutil.wait_procs(alive, timeout=2)
    return len(gone) + len(gone2), len(pids) - len(gone) - len(gone2)


def set_priority(pids: list[int], low: bool) -> int:
    """Below normal (low=True) or normal priority. Returns how many processes changed."""
    import psutil
    cls = psutil.BELOW_NORMAL_PRIORITY_CLASS if low else psutil.NORMAL_PRIORITY_CLASS
    done = 0
    for pid in pids:
        try:
            psutil.Process(pid).nice(cls)
            done += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return done


def delete_paths(paths: list[str]) -> tuple[int, int]:
    """Delete these files / folders for good (cleanup). Locked or in-use ones are skipped.
    Returns (bytes freed, items skipped)."""
    freed = skipped = 0
    for p in paths:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                def size_of(d):
                    total = 0
                    for root, _dirs, files in os.walk(d):
                        for f in files:
                            try:
                                total += os.path.getsize(os.path.join(root, f))
                            except OSError:
                                pass
                    return total
                before = size_of(p)
                shutil.rmtree(p, ignore_errors=True)     # files in use stay; the rest goes
                left = size_of(p) if os.path.exists(p) else 0
                freed += before - left
                skipped += 1 if left else 0
            else:
                size = os.path.getsize(p)
                os.remove(p)
                freed += size
        except OSError:
            skipped += 1
    return freed, skipped


def empty_recycle_bin() -> bool:
    """Empty every drive's Recycle Bin without Windows' own confirm box / sound."""
    # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7) in (0, -2147418113)   # S_OK, E_UNEXPECTED (=empty)


def open_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    os.startfile(url)
    return "Opened the link."


def web_search(query: str) -> str:
    os.startfile("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    return f"Searching the web for {query}."


def search_files(query: str, limit: int = 15) -> list[dict]:
    """Windows Search index lookup by file name. Returns [{name, path}]."""
    import pythoncom
    import win32com.client

    q = query.replace("'", "''")
    sql = (
        f"SELECT TOP {limit} System.ItemNameDisplay, System.ItemPathDisplay FROM SystemIndex "
        f"WHERE System.FileName LIKE '%{q}%' ORDER BY System.DateModified DESC"
    )
    pythoncom.CoInitialize()
    try:
        conn = win32com.client.Dispatch("ADODB.Connection")
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open(sql, conn)
        results = []
        while not rs.EOF:
            results.append({"name": rs.Fields.Item(0).Value, "path": rs.Fields.Item(1).Value})
            rs.MoveNext()
        rs.Close()
        conn.Close()
        return results
    finally:
        pythoncom.CoUninitialize()


_VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
       "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD}


# set by main while PC sound plays on the phone: volume / mute then act on the phone, not the (muted) PC
MEDIA_HOOK = None


def _keybd(vk: int, flags: int) -> None:
    """The only place a key is really pressed (hotkey, press_times, media). tests/conftest.py swaps it for a fake:
    the tests once pressed Alt+F4 / Win+D / Win+Shift+S on the user's real PC (2026-11-21/22)."""
    ctypes.windll.user32.keybd_event(vk, 0, flags, 0)


def _send_input(inputs: list) -> None:
    """The only place text is really typed (type_text). Faked in tests, like _keybd."""
    arr = (_INPUT * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))


def _mouse(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    """The only place the mouse is really moved / clicked (click_at). Faked in tests and the eval, like _keybd.
    x, y are real screen pixels: the thread is made DPI-aware first (the hub isn't), so 4K / 150 % lands right."""
    user32 = ctypes.windll.user32
    old = None
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # per-monitor aware v2, this thread only
    except (AttributeError, OSError):
        pass
    try:
        user32.SetCursorPos(int(x), int(y))
        down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
        for _ in range(clicks):
            user32.mouse_event(down, 0, 0, 0, 0)
            user32.mouse_event(up, 0, 0, 0, 0)
    finally:
        if old:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))


_POINTER = {"left_down": 0x0002, "left_up": 0x0004, "right_down": 0x0008, "right_up": 0x0010,
            "middle_down": 0x0020, "middle_up": 0x0040, "wheel": 0x0800, "hwheel": 0x1000}


def _pointer(op: str, x: int | None = None, y: int | None = None, data: int = 0) -> None:
    """The only place Sanad Remote (remote_view.py) really moves / presses the mouse: "move", a button "left_down" /
    "left_up" / "right_*" / "middle_*", or "wheel" / "hwheel" (data = ±120 a notch). Real screen pixels, DPI-aware
    like _mouse. Faked in tests/conftest.py and eval_jarvis.sandbox()."""
    user32 = ctypes.windll.user32
    old = None
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        pass
    try:
        if x is not None and y is not None:
            user32.SetCursorPos(int(x), int(y))
        flag = _POINTER.get(op)
        if flag:
            user32.mouse_event(flag, 0, 0, int(data), 0)
    finally:
        if old:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))


def click_at(x: int, y: int, button: str = "left") -> str:
    """Click (left / right / double) at screen pixels (x, y); "move" only puts the pointer there."""
    button = button if button in ("left", "right", "double", "move") else "left"
    _mouse(x, y, "right" if button == "right" else "left", 0 if button == "move" else 2 if button == "double" else 1)
    return {"move": "Moved the pointer.", "right": "Right-clicked.", "double": "Double-clicked."}.get(button, "Clicked.")


def media(key: str, times: int = 1) -> str:
    vk = _VK.get(key)
    if vk is None:
        return f"Unknown media key {key}."
    if MEDIA_HOOK is not None and key in ("volume_up", "volume_down", "mute"):
        return MEDIA_HOOK(key, times)
    for _ in range(max(1, min(times, 20))):
        _keybd(vk, 0)
        _keybd(vk, 2)
    return {"play_pause": "Play/pause.", "next": "Next track.", "previous": "Previous track.",
            "volume_up": "Volume up.", "volume_down": "Volume down.", "mute": "Mute toggled."}[key]


def set_volume(percent: int | float | str) -> str:
    """The PC's master volume to an exact level (and unmuted). Runs on pcaudio's COM thread: comtypes belongs to
    the thread that set it up, and the main thread is winrt's (now playing)."""
    try:
        pct = max(0, min(100, round(float(percent))))
    except (TypeError, ValueError):
        return "Volume failed: I need a number from 0 to 100."
    from phone import pcaudio

    def _set():
        v = pcaudio._endpoint()
        v.SetMasterVolumeLevelScalar(pct / 100, None)
        if pct:
            v.SetMute(0, None)

    pcaudio._com.submit(_set).result(5)
    note = " PC sound is playing on the phone, so you'll hear it when it's back on the PC." if MEDIA_HOOK else ""
    return f"Volume at {pct}." + note


POWER_DELAY = 10    # seconds between "yes" and the PC turning off ("cancel" aborts)


def pc_power(kind: str) -> bool:
    """Shut down or restart this PC after POWER_DELAY seconds. Not in ACTIONS on purpose: only the voice
    command, after a spoken / tapped confirmation, may call it (main.UIHub.request_power)."""
    flag = {"shutdown": "/s", "restart": "/r"}.get(kind)
    if flag is None:
        return False
    r = subprocess.run(["shutdown", flag, "/t", str(POWER_DELAY), "/c", f"Sanad: {kind} requested by voice"],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)
    log.info("pc %s scheduled in %d s (exit %d)", kind, POWER_DELAY, r.returncode)
    return r.returncode == 0


def pc_power_abort() -> bool:
    r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    log.info("pc shutdown aborted (exit %d)", r.returncode)
    return r.returncode == 0


def lock_pc() -> str:
    ctypes.windll.user32.LockWorkStation()
    return "Locked."


_KEYS = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "prtsc": 0x2C, "capslock": 0x14, "pause": 0x13,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
_EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B}


def _vk(name: str) -> int | None:
    k = name.strip().lower()
    if k in _KEYS:
        return _KEYS[k]
    if len(k) == 1 and k.isalnum():
        return ord(k.upper())
    return None


def hotkey(keys: str) -> str:
    """Press a key combo on the PC, e.g. "ctrl+shift+m", "win+d", "f13"."""
    names = [k for k in re.split(r"\s*\+\s*", keys or "") if k]
    codes = [_vk(k) for k in names]
    if not names or None in codes:
        bad = [n for n, c in zip(names, codes) if c is None]
        return f"Unknown key: {', '.join(bad) or keys}."
    for c in codes:
        _keybd(c, 1 if c in _EXTENDED else 0)
    for c in reversed(codes):
        _keybd(c, (1 if c in _EXTENDED else 0) | 2)
    return f"Pressed {'+'.join(n.title() if len(n) > 1 else n.upper() for n in names)}."


def press_times(key: str, times: int) -> str:
    """Press one key many times (dictation "scratch that" = backspace over the last phrase)."""
    for _ in range(max(0, min(int(times), 2000))):
        hotkey(key)
    return f"Pressed {key} ×{times}."


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def type_text(text: str) -> str:
    """Type text into whatever window has focus (Unicode, so Arabic works too). '\\n' presses Enter."""
    if not text:
        return "Nothing to type."
    inputs = []
    for ch in text:
        if ch == "\n":
            for up in (0, 2):
                i = _INPUT(type=1); i.ki = _KEYBDINPUT(0x0D, 0, up, 0, 0); inputs.append(i)
            continue
        data = ch.encode("utf-16-le")
        for k in range(0, len(data), 2):           # surrogate pairs = two code units
            unit = int.from_bytes(data[k:k + 2], "little")
            for up in (0, 2):
                i = _INPUT(type=1); i.ki = _KEYBDINPUT(0, unit, 0x0004 | up, 0, 0); inputs.append(i)
    _send_input(inputs)
    return "Typed."


# name -> callable; buttons.json and the voice tools may only use these
ACTIONS = {
    "open_app": open_app,
    "close_app": close_app,
    "open_path": open_path,
    "open_url": open_url,
    "web_search": web_search,
    "media": media,
    "set_volume": set_volume,
    "lock_pc": lock_pc,
    "hotkey": hotkey,
    "type_text": type_text,
}


# Button / My-command actions the hub runs itself (server.special_action), not this file. With ACTIONS they are
# everything a button can do; tests/test_skills.py checks Jarvis has a tool for each (skills.Skill.covers).
HUB_ACTIONS = ("webcam_mode", "dictation", "phone_audio", "soundboard", "play_sound", "stop_sounds")


def run(action: str, args: dict | None = None) -> str:
    fn = ACTIONS.get(action)
    if fn is None:
        return f"Action {action} is not allowed."
    try:
        return fn(**(args or {}))
    except Exception as e:
        log.exception("action %s failed", action)
        return f"{action} failed: {e}"
