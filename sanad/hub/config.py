"""Shared paths and settings for the Sanad hub.

Every file and folder the hub reads or writes at run time is listed below ("Runtime files"), so there is one
place to see what lives where. Modules keep their own short names for them (`memory.FILE`, `share.SHARE_DIR`,
`device.PROFILE_FILE`...) because tests point those names at temp folders; each one is set from here.
Paths are relative to APP_DIR = the `sanad/` folder, wherever the project sits (nothing is hard-coded to D:).
Gitignored = machine-local state or secrets: never commit them (see the repo's .gitignore).
"""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent       # sanad/
REPO_DIR = APP_DIR.parent                               # the repo root (graphify-out/, .claude/, .mcp.json)
WEB_DIR = APP_DIR / "web"
LOG_DIR = APP_DIR / "logs"
BUTTONS_FILE = APP_DIR / "buttons.json"
JARVIS_CWD = APP_DIR / ".jarvis"      # cwd of Jarvis's own `claude -p` calls (hidden from the AI list)

HOST = "0.0.0.0"     # home network too (S22 → http://<PC IP>:8765/admin); main.LanOnly refuses non-LAN clients
PORT = 8765

ADB = Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
LMSTUDIO_URL = "http://127.0.0.1:1235"   # Bionic (LM Studio) "Local Model API"
GIF_DIR = WEB_DIR / "gifs"                # screensaver GIFs (uploaded from /admin)
GIF_DIR.mkdir(exist_ok=True)

# ---------------------------------------------------------------- runtime files (all under sanad/)
# Tracked in git (the user's setup, edited from /admin; the live hub reads them in place):
SETTINGS_FILE = APP_DIR / "settings.json"              # server.SETTINGS_FILE: every setting (DEFAULT_SETTINGS in server.py)
# BUTTONS_FILE (above)                                  # phone buttons / deck (schema at the top of deck.py)
PORTS_FILE = APP_DIR / "ports.json"                    # ports.RULES_FILE: open-port rules (router UPnP)
ADHAN_DIR = APP_DIR / "adhan"                          # server.ADHAN_DIR: adhan mp3s (uploads land here too)
# Gitignored state (machine-local):
HISTORY_FILE = JARVIS_CWD / "history.json"             # server.HISTORY_FILE: the /admin Jarvis conversation
TASKS_DB = JARVIS_CWD / "tasks.sqlite3"                # tasklist.DB: voice task list
# JARVIS_CWD / "screen", "seen"                         # screen.SHOT_DIR / SEEN_DIR: screen looks (deleted / last 30)
BUTTON_STATES_FILE = APP_DIR / "button_states.json"    # server.toggles: two-state buttons that are on
ME_DIR = APP_DIR / "me"                                # me.DIR: everything about the user, for Jarvis and any AI
                                                       #   (Folder structure.md = his memory, projects.md, skills.md)
ME_BACKUP_DIR = APP_DIR / "me_backups"                 # me.BACKUP_DIR: copies of me/Folder structure.md before changes
JOURNAL_FILE = APP_DIR / "journal.jsonl"                # journal.FILE: Jarvis's diary of conversations (60 days)
LEARN_FILE = APP_DIR / "memory_learn.json"             # learn.FILE: facts Jarvis learned, waiting for Keep / Skip
REMINDERS_FILE = APP_DIR / "reminders.json"            # reminders.FILE
APPROVAL_RULES_FILE = APP_DIR / "approval_rules.json"  # approvals.RULES_FILE: "Always allow" rules for Claude Code
PHONE_PROFILE_FILE = APP_DIR / "phone_profile.json"    # device.PROFILE_FILE: the plugged-in phone (model, root, ...)
PHONE_WIFI_FILE = APP_DIR / "phone_wifi.json"          # adb_link.WIFI_FILE: phone's Wi-Fi IP for the adb fallback
ROUTER_NAMES_FILE = APP_DIR / "router_names.json"      # router.NAMES_FILE: names the user gave Wi-Fi devices
BLOCKED_SITES_FILE = APP_DIR / "blocked_sites.json"    # sitefilter.NOTES_FILE: blocked websites (names, dates)
SHARE_DIR = APP_DIR / "share"                          # share.SHARE_DIR: Share shelf files (PC <-> Pocket)
POCKET_CHAT_FILE = APP_DIR / "pocket_chat.json"        # pocket_chat.FILE: Sanad Pocket -> Jarvis chat (thread, model, actions)
POCKET_CHAT_DIR = APP_DIR / "pocket_chat"             # pocket_chat.IMG_DIR: photos sent in that chat
SHARE_INDEX_FILE = APP_DIR / "share.json"              # share.INDEX: who sent what + text notes
DRIVE_DIR = APP_DIR / "drive"                          # drive.DRIVE_DIR: files with public download links
DRIVE_LINKS_FILE = APP_DIR / "drive_links.json"        # drive.LINKS_FILE: download link tokens
DRIVE_REQUESTS_FILE = APP_DIR / "drive_requests.json"  # drive.REQ_FILE: upload links / shared folders
DRIVE_INBOX_DIR = APP_DIR / "inbox"                    # drive.INBOX_DIR: what people uploaded (inbox/.parts = unfinished)
DRIVE_TRASH_DIR = APP_DIR / "drive_trash"              # drive.TRASH_DIR
DRIVE_TRASH_FILE = APP_DIR / "drive_trash.json"        # drive.TRASH_FILE
DRIVE_TLS_DIR = APP_DIR / "drive_tls"                  # tls_ip.DIR: Let's Encrypt IP certificate + ACME account
MODELS_DIR = APP_DIR / "models"                        # tts.MODELS: Kokoro / Piper voices (downloads)
POCKET_APK = APP_DIR / "android" / "build" / "Sanad-Pocket.apk"   # served at /pocket.apk (android/build.ps1)
# Secrets (gitignored; never log them or send them to a page):
PROVIDER_DIR = APP_DIR / "providers"                  # one private .key file per OpenAI-compatible brain
MODEL_USAGE_FILE = APP_DIR / "model_usage.json"      # models.USAGE_FILE: requests / errors / limits per AI model, per day
GROQ_KEY_FILE = APP_DIR / "groq.key"                   # groq.KEY_FILE
GEMINI_KEY_FILE = APP_DIR / "gemini.key"               # gemini_live.KEY_FILE: Gemini Live (Talks with), never in git
DRIVE_SECRET_FILE = APP_DIR / "drive_secret.key"       # drive.SECRET_FILE: signs Drive password cookies
DRIVE_CARD_KEY_FILE = APP_DIR / "drive_card.key"       # phonestore.KEY_FILE: memory-card encryption key (if turned on)
PHONE_READER_KEY_FILE = APP_DIR / "phone_reader.key"   # phonestore.READER_KEY_FILE: fast phone reader handshake
ROUTER_LOGIN_FILE = APP_DIR / "router_login.dat"       # router.LOGIN_FILE: saved router login (Windows DPAPI)
GITHUB_LOGIN_FILE = APP_DIR / "github_login.dat"       # github_account.LOGIN_FILE: GitHub token for the Brain (DPAPI)
REMOTE_KEY_FILE = APP_DIR / "remote.key"               # remote_view.KEY_FILE: the remote control password
REMOTE_DEVICES_FILE = APP_DIR / "remote_devices.json"  # remote_view.DEVICES_FILE: signed-in devices (token sha256 only)
# Other places: LOG_DIR = sanad/logs/ (hub.log, console.log, ffmpeg logs, mic/cam dumps, misheard/, drive_zip/,
# drive_thumbs/, flags); APP_DIR / "backups" (install_hooks.py); the phone tools in sanad/phone/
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

LOG_DIR.mkdir(exist_ok=True)


def add_tools_to_path() -> None:
    """Programs Setup downloads into <install>/tools (ffmpeg) are found like installed ones (shutil.which)."""
    for d in (REPO_DIR / "tools" / "ffmpeg", REPO_DIR / "tools"):
        if d.is_dir() and str(d) not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


add_tools_to_path()
