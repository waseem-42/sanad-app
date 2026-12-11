"""Where Sanad's runtime state lives: `sanad/data/` (review step 3.4b, 2026-12-10).

Settings, the buttons, every state *.json, the keys (*.key, *.dat), Drive / inbox / Share folders, the Me folder and
Jarvis's own folder (.jarvis) used to sit next to the code in `sanad/`. They now live in DATA_DIR = `sanad/data/`
(gitignored), so the code folder is only code. config.py builds every runtime path with path() below.

The move happens once, by itself: main.py calls migrate() right after it holds the one-hub mutex and BEFORE anything
imports config (config's paths are fixed when it's imported). For each item of ITEMS that is at the old place and not
at the new one, it is renamed (same drive: instant, also for a big Drive folder; never copied, so it can't end up half
in each place). An existing destination is never overwritten. The first failure stops the migration.

Why that is safe even half done: path() gives the OLD place for an item that is only there (not moved yet, or its
move failed), so the hub keeps using the real file and never starts on defaults that the next save would write over
it. The next start tries again (idempotent: once everything moved, migrate() does nothing).

Every move, skip and failure is kept in REPORT; server.init() writes it to hub.log as soon as logging is up.
SANAD_DATA_DIR (an environment variable) points DATA_DIR somewhere else: the tests use a temp folder, so they never
see the real files. The old place is always DATA_DIR's parent.

No imports from the hub here (config imports this module).
"""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent       # sanad/
DATA_DIR = Path(os.environ.get("SANAD_DATA_DIR") or APP_DIR / "data")
OLD_DIR = DATA_DIR.parent                               # where everything sat before 2026-12-10 (sanad/)

# Every runtime item, by its name under DATA_DIR (and under OLD_DIR before). Small files first, then folders, the big
# Drive folders and .jarvis last: a folder in use (an Explorer window, a leftover `claude` with its cwd there) is the
# likely failure, and everything before it is moved by then.
ITEMS = (
    "settings.json", "buttons.json", "ports.json", "button_states.json",
    "journal.jsonl", "memory_learn.json", "reminders.json", "approval_rules.json", "model_usage.json",
    "phone_profile.json", "phone_wifi.json", "router_names.json", "blocked_sites.json",
    "pocket_chat.json", "share.json", "drive_links.json", "drive_requests.json", "drive_trash.json",
    "remote_devices.json",
    "groq.key", "gemini.key", "drive_secret.key", "drive_card.key", "phone_reader.key", "remote.key",
    "router_login.dat", "github_login.dat",
    "providers", "drive_tls", "me", "me_backups", "pocket_chat", "share", "drive_trash", "inbox", "drive",
    ".jarvis",
)

REPORT: list[tuple[str, str]] = []      # (level "info" / "warning" / "error", sentence): server.init() logs them
ran = False                             # migrate() ran in this process


def _there(p: Path) -> bool:
    """A file, or a folder with something in it (an empty folder made too early doesn't count)."""
    try:
        if p.is_dir():
            return any(p.iterdir())
        return p.exists()
    except OSError:
        return True                     # can't tell: treat it as there (never move onto it)


def path(name: str) -> Path:
    """Where item `name` is used from: DATA_DIR / name, unless only the old place has it (not moved yet, or its move
    failed): then the old one, so the hub keeps its real data."""
    new, old = DATA_DIR / name, OLD_DIR / name
    return old if not _there(new) and _there(old) else new


def leftovers() -> list[str]:
    """Items still at the old place (each is used from there, see path())."""
    return [n for n in ITEMS if (OLD_DIR / n).exists() or (OLD_DIR / n).is_symlink()]


def migrate(data_dir: Path | None = None, old_dir: Path | None = None) -> list[tuple[str, str]]:
    """Move every item still at the old place into the data folder. Returns (and adds to REPORT) what happened.
    Never overwrites, never copies; stops at the first failure (path() keeps the rest working from the old place)."""
    global ran
    ran = True
    data_dir = DATA_DIR if data_dir is None else Path(data_dir)
    old_dir = OLD_DIR if old_dir is None else Path(old_dir)
    out: list[tuple[str, str]] = []
    todo = [n for n in ITEMS if (old_dir / n).exists() or (old_dir / n).is_symlink()]
    if todo:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            out.append(("error", f"data folder: can't make {data_dir} ({e}); everything stays at {old_dir} for now"))
            todo = []
    for name in todo:
        old, new = old_dir / name, data_dir / name
        if _there(new):
            out.append(("warning", f"data folder: {name} is in both places; using {new}, the old {old} was left "
                                   "alone (compare them, then delete one by hand)"))
            continue
        try:
            if new.is_dir():
                new.rmdir()             # an empty folder made too early: the real one takes its place
            elif new.is_symlink():
                raise OSError("a link is in the way")
            os.rename(old, new)         # same drive: one step, never a copy; refuses to replace an existing target
        except OSError as e:
            out.append(("error", f"data folder: moving {name} failed ({e}); stopped here: it and "
                                 f"{len(todo) - todo.index(name) - 1} more item(s) keep working from {old_dir} "
                                 "and the next start tries again"))
            break
        out.append(("warning", f"data folder: moved {old} -> {new}"))
    if todo and not any(level == "error" for level, _ in out):
        out.append(("info", f"data folder: done, everything is in {data_dir}"))
    REPORT.extend(out)
    return out
