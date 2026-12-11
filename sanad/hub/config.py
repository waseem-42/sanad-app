"""Shared paths and settings for the Sanad hub.

Every file and folder the hub reads or writes at run time is listed below ("Runtime files"), so there is one
place to see what lives where. Modules keep their own short names for them (`memory.FILE`, `share.SHARE_DIR`,
`device.PROFILE_FILE`...) because tests point those names at temp folders; each one is set from here.
Code paths are relative to APP_DIR = the `sanad/` folder, wherever the project sits (nothing is hard-coded to D:).
Runtime state (settings, buttons, state json, keys, Drive...) is in DATA_DIR = `sanad/data/` (gitignored, never
committed; datadir.py moves it there from `sanad/` once, and path() keeps an item not moved yet working from there).
"""
import json
import logging
import os
import threading
import time
from pathlib import Path

import datadir
from datadir import DATA_DIR    # noqa: F401  (sanad/data/, or SANAD_DATA_DIR: the tests' temp folder)

APP_DIR = Path(__file__).resolve().parent.parent       # sanad/
REPO_DIR = APP_DIR.parent                               # the repo root (graphify-out/, .claude/, .mcp.json)
WEB_DIR = APP_DIR / "web"
LOG_DIR = APP_DIR / "logs"
_data = datadir.path                                    # DATA_DIR / name (the old sanad/name until it's moved)
BUTTONS_FILE = _data("buttons.json")
STARTER_BUTTONS_FILE = APP_DIR / "starter_buttons.json"   # copied to BUTTONS_FILE when there is none (fresh install)
JARVIS_CWD = _data(".jarvis")         # cwd of Jarvis's own `claude -p` calls (hidden from the AI list)

HOST = "0.0.0.0"     # home network too (S22 → http://<PC IP>:8765/admin); main.LanOnly refuses non-LAN clients
PORT = 8765

ADB = Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
LMSTUDIO_URL = "http://127.0.0.1:1235"   # Bionic (LM Studio) "Local Model API"
GIF_DIR = WEB_DIR / "gifs"                # screensaver GIFs (uploaded from /admin)
GIF_DIR.mkdir(exist_ok=True)

# ---------------------------------------------------------------- runtime files (all in DATA_DIR = sanad/data/)
# The user's setup, edited from /admin (in git until 2026-12-10; now only on this PC):
SETTINGS_FILE = _data("settings.json")                 # server.SETTINGS_FILE: every setting (DEFAULT_SETTINGS in server.py)
# BUTTONS_FILE (above)                                  # phone buttons / deck (schema at the top of deck.py)
PORTS_FILE = _data("ports.json")                       # ports.RULES_FILE: open-port rules (router UPnP)
ADHAN_DIR = APP_DIR / "adhan"                          # server.ADHAN_DIR: adhan mp3s (uploads land here too)
# Gitignored state (machine-local):
HISTORY_FILE = JARVIS_CWD / "history.json"             # server.HISTORY_FILE: the /admin Jarvis conversation
TASKS_DB = JARVIS_CWD / "tasks.sqlite3"                # tasklist.DB: voice task list
# JARVIS_CWD / "screen", "seen"                         # screen.SHOT_DIR / SEEN_DIR: screen looks (deleted / last 30)
BUTTON_STATES_FILE = _data("button_states.json")       # server.toggles: two-state buttons that are on
ME_DIR = _data("me")                                   # me.DIR: everything about the user, for Jarvis and any AI
                                                       #   (Folder structure.md = his memory, projects.md, skills.md)
ME_BACKUP_DIR = _data("me_backups")                    # me.BACKUP_DIR: copies of me/Folder structure.md before changes
JOURNAL_FILE = _data("journal.jsonl")                  # journal.FILE: Jarvis's diary of conversations (60 days)
LEARN_FILE = _data("memory_learn.json")                # learn.FILE: facts Jarvis learned, waiting for Keep / Skip
REMINDERS_FILE = _data("reminders.json")               # reminders.FILE
APPROVAL_RULES_FILE = _data("approval_rules.json")     # approvals.RULES_FILE: "Always allow" rules for Claude Code
PHONE_PROFILE_FILE = _data("phone_profile.json")       # device.PROFILE_FILE: the plugged-in phone (model, root, ...)
PHONE_WIFI_FILE = _data("phone_wifi.json")             # adb_link.WIFI_FILE: phone's Wi-Fi IP for the adb fallback
ROUTER_NAMES_FILE = _data("router_names.json")         # router.NAMES_FILE: names the user gave Wi-Fi devices
BLOCKED_SITES_FILE = _data("blocked_sites.json")       # sitefilter.NOTES_FILE: blocked websites (names, dates)
SHARE_DIR = _data("share")                             # share.SHARE_DIR: Share shelf files (PC <-> Pocket)
POCKET_CHAT_FILE = _data("pocket_chat.json")           # pocket_chat.FILE: Sanad Pocket -> Jarvis chat (thread, model, actions)
POCKET_CHAT_DIR = _data("pocket_chat")                 # pocket_chat.IMG_DIR: photos sent in that chat
SHARE_INDEX_FILE = _data("share.json")                 # share.INDEX: who sent what + text notes
DRIVE_DIR = _data("drive")                             # drive.DRIVE_DIR: files with public download links
DRIVE_LINKS_FILE = _data("drive_links.json")           # drive.LINKS_FILE: download link tokens
DRIVE_REQUESTS_FILE = _data("drive_requests.json")     # drive.REQ_FILE: upload links / shared folders
DRIVE_INBOX_DIR = _data("inbox")                       # drive.INBOX_DIR: what people uploaded (inbox/.parts = unfinished)
DRIVE_TRASH_DIR = _data("drive_trash")                 # drive.TRASH_DIR
DRIVE_TRASH_FILE = _data("drive_trash.json")           # drive.TRASH_FILE
DRIVE_TLS_DIR = _data("drive_tls")                     # tls_ip.DIR: Let's Encrypt IP certificate + ACME account
MODELS_DIR = APP_DIR / "models"                        # tts.MODELS: Kokoro / Piper voices (downloads)
POCKET_APK = APP_DIR / "android" / "build" / "Sanad-Pocket.apk"   # served at /pocket.apk (android/build.ps1)
# Secrets (gitignored; never log them or send them to a page):
PROVIDER_DIR = _data("providers")                      # one private .key file per OpenAI-compatible brain
MODEL_USAGE_FILE = _data("model_usage.json")           # models.USAGE_FILE: requests / errors / limits per AI model, per day
GROQ_KEY_FILE = _data("groq.key")                      # groq.KEY_FILE
GEMINI_KEY_FILE = _data("gemini.key")                  # gemini_live.KEY_FILE: Gemini Live (Talks with), never in git
DRIVE_SECRET_FILE = _data("drive_secret.key")          # drive.SECRET_FILE: signs Drive password cookies
DRIVE_CARD_KEY_FILE = _data("drive_card.key")          # phonestore.KEY_FILE: memory-card encryption key (if turned on)
PHONE_READER_KEY_FILE = _data("phone_reader.key")      # phonestore.READER_KEY_FILE: fast phone reader handshake
ROUTER_LOGIN_FILE = _data("router_login.dat")          # router.LOGIN_FILE: saved router login (Windows DPAPI)
GITHUB_LOGIN_FILE = _data("github_login.dat")          # github_account.LOGIN_FILE: GitHub token for the Brain (DPAPI)
REMOTE_KEY_FILE = _data("remote.key")                  # remote_view.KEY_FILE: the remote control password
REMOTE_DEVICES_FILE = _data("remote_devices.json")     # remote_view.DEVICES_FILE: signed-in devices (token sha256 only)
# Not state, so not in DATA_DIR: LOG_DIR = sanad/logs/ (hub.log, console.log, ffmpeg logs, mic/cam dumps, misheard/,
# drive_zip/, drive_thumbs/, flags); ADHAN_DIR (sounds that ship in git); MODELS_DIR (downloaded voices); GIF_DIR;
# sanad/VERSION (installed copies); APP_DIR / "backups" (install_hooks.py, its own script); the phone tools in sanad/phone/
# (device.INSTALL_WATCHDOG); Safi's sounds in %APPDATA%/app.safi.desktop (soundboard.SAFI_DIR);
# REPO_DIR / "graphify-out" (workspace.GRAPH, /admin -> Brain).
PHONE_TOOLS_DIR = APP_DIR / "phone"

# Claude Code profiles: name -> config dir (used for status labels and ask_agent)
HOME = Path.home()
CLAUDE_PROFILES = {
    "default": HOME / ".claude",
    **{p.name.removeprefix(".claude-"): p for p in sorted(HOME.glob(".claude-*")) if (p / ".credentials.json").exists()
       or (p / "settings.json").exists() or (p / "projects").is_dir()},
}
# the profile Jarvis's own `claude -p` calls and ask_agent use: SANAD_CLAUDE_PROFILE, else "work" when this PC has it
# (the first owner's setup), else Claude Code's normal ~/.claude
DEFAULT_PROFILE = next((p for p in (os.environ.get("SANAD_CLAUDE_PROFILE"), "work") if p in CLAUDE_PROFILES), "default")
PROFILES_TEXT = ", ".join(f"{p} (default)" if p == DEFAULT_PROFILE else p
                          for p in sorted(CLAUDE_PROFILES, key=lambda p: (p != DEFAULT_PROFILE, p == "default", p)))

# Where the user's code projects live (ask_agent, "open projects", "learn my projects"): SANAD_PROJECTS, else the
# folder this repo sits in when Sanad runs from a git checkout, else Documents.
PROJECTS_DIR = Path(os.environ.get("SANAD_PROJECTS") or
                    (REPO_DIR.parent if (REPO_DIR / ".git").exists() else HOME / "Documents"))

# Sessions with no hook event for this long are dropped from the screen
SESSION_STALE_SECONDS = 30 * 60

# subprocess flag: never flash a console window when the hub runs hidden
CREATE_NO_WINDOW = 0x08000000


def claude_exe() -> str:
    """The Claude Code program to start (Ask Claude, the Claude brain, the kept-open Claude). Windows starts only a
    real .exe by the bare name "claude": since 2026-12-09 ~/.local/bin holds a claude.cmd wrapper around the WinGet
    install, and every Claude start failed with FileNotFoundError (hub.log 2026-12-10 01:17). A .cmd is never run
    directly: cmd.exe would read the prompt's & | ^ % as commands. Order: claude.exe on PATH, the .exe a claude.cmd
    on PATH points to, WinGet's install, then plain "claude" (non-Windows, or an install found nowhere else)."""
    import glob
    import re
    import shutil
    if os.name != "nt":
        return shutil.which("claude") or "claude"
    exe = shutil.which("claude.exe")
    if exe:
        return exe
    wrapper = shutil.which("claude.cmd")
    if wrapper:
        try:
            text = Path(wrapper).read_text(encoding="utf-8", errors="replace")
            for hit in re.findall(r'"([^"]*?claude\.exe)"', text, re.I):
                path = os.path.expandvars(hit)
                if os.path.isfile(path):
                    return path
        except OSError:
            pass
    local = os.environ.get("LOCALAPPDATA", "")
    hits = (glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "Anthropic.ClaudeCode_*", "claude.exe"))
            + glob.glob(os.path.join(local, "Microsoft", "WinGet", "Links", "claude.exe"))
            + glob.glob(str(HOME / ".local" / "bin" / "claude.exe")))
    return max(hits, key=os.path.getmtime) if hits else "claude"

LOG_DIR.mkdir(exist_ok=True)


# ------------------------------------------------------------------ crash-safe JSON files (2026-12-10)
# A forced power-off while a file was being written (2026-12-08) can leave it cut off. Loaders used to fall back to
# defaults without a word, and the next save then overwrote the real settings / Always-allow rules with them. Now every
# save goes to a temp file that replaces the real one in one step (the old file or the new one, never half), and a
# file that can't be parsed is copied to <name>.bad and logged as an error before the hub uses defaults.
_json_log = logging.getLogger("config")


def atomic_write_text(path: Path | str, text: str) -> None:
    """Write `text` so a crash leaves the old file or the new one, never a cut-off mix."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")   # one per thread: no clashes
    try:
        with open(tmp, "w", encoding="utf-8") as f:       # same line endings as Path.write_text
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:                         # Windows: a reader (antivirus, editor) has it open
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def atomic_write_json(path: Path | str, data, **dump_kw) -> None:
    """json.dumps(data, **dump_kw) written with atomic_write_text."""
    atomic_write_text(path, json.dumps(data, **dump_kw))


def read_json(path: Path | str, default, kind: type | None = None):
    """The parsed file; `default` when it doesn't exist (no fuss). A file that is cut off, not JSON or not `kind`
    is copied to <name>.bad and logged as an error, then `default` is returned, so the next save can't silently
    erase what it held."""
    path = Path(path)
    raw = None
    for attempt in range(3):
        try:
            raw = path.read_bytes()
            break
        except FileNotFoundError:
            return default
        except OSError as e:
            if attempt == 2:
                _json_log.error("can't read %s (%s): using defaults for now", path, e)
                return default
            time.sleep(0.05)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        if kind is not None and not isinstance(data, kind):
            raise ValueError(f"expected {kind.__name__}, found {type(data).__name__}")
        return data
    except ValueError as e:
        bad = path.with_name(path.name + ".bad")
        try:
            bad.write_bytes(raw)
            kept = f"kept a copy as {bad.name}"
        except OSError as e2:
            kept = f"couldn't keep a copy ({e2})"
        _json_log.error("%s is damaged (%s, %d bytes): %s; using defaults", path.name, e, len(raw), kept)
        return default


class CappedLog:
    """A stdout/stderr file for the hidden hub (pythonw has no console) that never grows past ~max_bytes: when it
    does, it becomes <name>.1 (the older .1 is dropped) and a fresh file starts. console.log used to only grow
    (4.7 MB by 2026-12-10; review step 1.4). Thread-safe; a failed rotate (file open elsewhere) just keeps writing."""

    def __init__(self, path: Path | str, max_bytes: int = 1_000_000):
        self.path, self.max_bytes = Path(path), max_bytes
        self._lock = threading.Lock()
        if self.path.exists() and self.path.stat().st_size > max_bytes:
            self._rotate_file()
        self._f = open(self.path, "a", encoding="utf-8", buffering=1)

    def _rotate_file(self) -> None:
        try:
            os.replace(self.path, self.path.with_name(self.path.name + ".1"))
        except OSError:
            pass

    def write(self, s: str) -> int:
        with self._lock:
            n = self._f.write(s)
            if self._f.tell() > self.max_bytes:
                self._f.close()
                self._rotate_file()
                self._f = open(self.path, "a", encoding="utf-8", buffering=1)
            return n

    def __getattr__(self, name):          # flush, fileno, isatty, encoding... go to the open file
        return getattr(self._f, name)


def add_tools_to_path() -> None:
    """Programs Setup downloads into <install>/tools (ffmpeg) are found like installed ones (shutil.which)."""
    for d in (REPO_DIR / "tools" / "ffmpeg", REPO_DIR / "tools"):
        if d.is_dir() and str(d) not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


add_tools_to_path()
