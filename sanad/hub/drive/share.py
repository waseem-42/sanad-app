"""Share (2026-12-03): one shelf of files and text between this PC and the user's phone (the S22's Sanad Pocket).

Anything put on the shelf from either side shows on both: /admin -> Share on the PC, /pocket on the phone.
Files live in sanad/data/share/ (gitignored); sanad/data/share.json remembers who sent each one and the text notes.
A file dropped into sanad/data/share/ by hand shows up too (as sent by the PC).

One place with Drive (2026-12-05, user: "make the share and the drive together"): the shelf's files live in Drive's
folder (sanad/data/drive/), so every Drive file is on the shelf and every shelf file is a Drive file. A file sent through
the shelf ("shelf": true here) gets a PRIVATE Drive link (drive.set_private): nothing sent to your own phone is on
the internet until you pick "Get link". Deleting a shelf file goes to Drive's trash; "Clear all" removes the notes and
the files sent through the shelf, never the other Drive files. migrate() moves the old sanad/data/share/ files over once.

LAN / tailnet only, like every hub endpoint (server.LanOnly + SameOriginOnly). Nothing here runs a received file:
opening one on the PC refuses programs and scripts (RISKY) and only shows those in their folder.
"""
from __future__ import annotations

import json
import math
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

from drive import drive  # safe_name (Windows-safe file names)
from config import DRIVE_DIR, SHARE_DIR as OLD_SHARE_DIR, SHARE_INDEX_FILE

SHARE_DIR = DRIVE_DIR               # one place with Drive (module doc)
INDEX = SHARE_INDEX_FILE
SIDES = ("pc", "phone")
MAX_TEXT = 20000
KEEP_FREE = 1 << 30                 # never fill the disk: keep 1 GB free
# never opened on the PC by a tap: they run code. "Show in folder" still works.
RISKY = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".scr", ".pif", ".cpl", ".ps1", ".psm1", ".vbs",
         ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk", ".url", ".reg", ".jar", ".py", ".pyw", ".dll", ".sys",
         ".inf", ".msc", ".scf", ".application", ".appref-ms", ".settingcontent-ms", ".library-ms", ".iso", ".img",
         ".vhd", ".vhdx"}

_lock = threading.Lock()
listeners: list = []                # called with each new item (the tray shows a Windows notification)


def _load() -> list[dict]:
    try:
        data = json.loads(INDEX.read_text(encoding="utf-8"))
        return [i for i in data if isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"]
                and i.get("kind") in ("file", "text")] if isinstance(data, list) else []
    except (OSError, ValueError, RecursionError):
        return []


def _save(items: list[dict]) -> None:
    tmp = INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, INDEX)


def _file_item(p: Path, side: str) -> dict:
    st = p.stat()
    return {"id": secrets.token_hex(6), "kind": "file", "name": p.name, "size": st.st_size, "from": side,
            "t": int(st.st_mtime * 1000)}


def items() -> list[dict]:
    """Newest first. Drops entries whose file was deleted by hand; adds files put in the folder by hand."""
    with _lock:
        data = _load()
        keep, seen = [], set()
        for i in data:
            if i.get("kind") == "file":
                p = path_of(i)
                if p is None:
                    continue
                try:
                    i["size"] = p.stat().st_size
                except OSError:
                    continue
                seen.add(p.name)
            elif not isinstance(i.get("text"), str):
                continue
            keep.append(i)
        if SHARE_DIR.is_dir():
            for p in SHARE_DIR.iterdir():
                if p.is_file() and p.name not in seen and drive._visible(p):
                    try:
                        keep.append(_file_item(p, "pc"))
                    except OSError:
                        continue
        keep.sort(key=_when, reverse=True)
        if keep != data:
            _save(keep)
        return keep


def _when(item: dict) -> int | float:
    """An item's time for sorting; a hand-edited / damaged entry ("t": "yesterday") sorts last instead of breaking
    the whole shelf with a TypeError."""
    t = item.get("t", 0)
    return t if type(t) is int or type(t) is float and math.isfinite(t) else 0


def _notify(item: dict) -> None:
    for fn in list(listeners):
        try:
            fn(item)
        except Exception:
            pass


def side_of(value: str) -> str:
    return value if value in SIDES else "pc"


def new_path(name: str, directory: Path | None = None) -> Path:
    """Where an upload goes (a free name in sanad/data/share/). ValueError for a bad name."""
    name = drive.safe_name(name)
    directory = SHARE_DIR if directory is None else directory
    directory.mkdir(exist_ok=True)
    p = directory / name
    stem, ext = os.path.splitext(name)
    n = 2
    while p.exists() or p.with_name(p.name + ".part").exists():
        p = directory / f"{stem} ({n}){ext}"
        n += 1
    return p


def reserve_upload(name: str, directory: Path | None = None):
    """Hold the chosen filename while the request is still streaming."""
    with _lock:
        path = new_path(name, directory)
        temp = path.with_name(path.name + ".part")
        return path, temp, temp.open("xb")


def room_for(size: int, directory: Path | None = None) -> bool:
    directory = SHARE_DIR if directory is None else directory
    directory.mkdir(exist_ok=True)
    return shutil.disk_usage(directory).free - max(0, size) > KEEP_FREE


def added(path: Path, side: str) -> dict:
    """Register a file that just landed on the shelf. Its Drive link stays off until "Get link"."""
    item = _file_item(path, side_of(side))
    item["t"] = int(time.time() * 1000)
    item["shelf"] = True
    _private(path)
    with _lock:
        data = [i for i in _load() if not (i.get("kind") == "file" and i.get("name") == path.name)]
        data.insert(0, item)
        _save(data)
    _notify(item)
    return item


def add_text(text: str, side: str) -> dict:
    text = str(text or "").strip()
    if not text:
        raise ValueError("nothing to send")
    item = {"id": secrets.token_hex(6), "kind": "text", "text": text[:MAX_TEXT], "from": side_of(side),
            "t": int(time.time() * 1000)}
    with _lock:
        data = _load()
        data.insert(0, item)
        _save(data)
    _notify(item)
    return item


def get(item_id: str) -> dict | None:
    if not isinstance(item_id, str) or not item_id:
        return None
    return next((i for i in items() if i.get("id") == item_id), None)


def path_of(item: dict) -> Path | None:
    if item.get("kind") != "file":
        return None
    try:
        p = (SHARE_DIR / str(item.get("name", ""))).resolve()
        return p if p.parent == SHARE_DIR.resolve() and p.is_file() else None
    except (OSError, ValueError):           # a damaged name (a NUL, a device path): not a shelf file
        return None


def _private(path: Path) -> None:
    """The file's Drive link off (only for files in Drive's own folder; tests use other folders)."""
    try:
        if path.parent.resolve() == drive.DRIVE_DIR.resolve():
            drive.set_private(path.name, True)
    except (KeyError, OSError):
        pass


def delete(item_id: str) -> bool:
    """A note: gone. A file: Drive's delete (its trash, or the Recycle Bin when the trash is off)."""
    with _lock:
        data = _load()
        item = next((i for i in data if i.get("id") == item_id), None)
        if item is None:
            return False
        if item.get("kind") == "file":
            p = path_of(item)
            if p and p.parent.resolve() == drive.DRIVE_DIR.resolve():
                try:
                    drive.delete(p.name)
                except (KeyError, OSError):
                    p.unlink(missing_ok=True)
            elif p:
                p.unlink(missing_ok=True)
        _save([i for i in _load() if i.get("id") != item_id])
    return True


def clear() -> int:
    """The notes and the files sent through the shelf; the other Drive files stay."""
    n = 0
    for i in items():
        if i.get("kind") == "text" or i.get("shelf"):
            n += delete(i["id"])
    return n


def migrate() -> int:
    """Once (2026-12-05): the old sanad/data/share/ files move into Drive's folder, keep their shelf entries (renamed on a
    clash) and get private links. Returns how many moved."""
    old = OLD_SHARE_DIR
    if not old.is_dir() or old.resolve() == SHARE_DIR.resolve():
        return 0
    moved = 0
    with _lock:
        data = _load()
        SHARE_DIR.mkdir(exist_ok=True)
        for p in sorted(old.iterdir()):
            if not p.is_file() or p.name.endswith(".part"):
                continue
            dest = new_path(p.name)
            try:
                shutil.move(str(p), str(dest))
            except OSError:
                continue
            for i in data:
                if i.get("kind") == "file" and i.get("name") == p.name and not i.get("_moved"):
                    i["name"], i["shelf"], i["_moved"] = dest.name, True, True
                    break
            else:
                item = _file_item(dest, "pc")
                item["shelf"] = item["_moved"] = True
                data.append(item)
            _private(dest)
            moved += 1
        for i in data:
            i.pop("_moved", None)
        _save(data)
        try:
            old.rmdir()                     # only when empty
        except OSError:
            pass
    return moved


def latest(side: str | None = None, kind: str | None = None) -> dict | None:
    for i in items():
        if (side is None or i.get("from") == side) and (kind is None or i.get("kind") == kind):
            return i
    return None


def _link_base() -> tuple:
    """(public IP, port) for Drive's links, like /admin's listing (routes_net._drive_state)."""
    from net import ports
    from config import SETTINGS_FILE
    try:
        port = int(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get("drive", {}).get("port", 8770))
    except (OSError, ValueError, TypeError):
        port = 8770
    try:
        ip = ports.public_ip()
    except Exception:
        ip = ""
    return ip, port


def risky(item: dict) -> bool:
    return os.path.splitext(str(item.get("name", "")))[1].lower() in RISKY


def describe(item: dict) -> str:
    who = "your phone" if item.get("from") == "phone" else "the PC"
    if item.get("kind") == "text":
        t = item.get("text", "")
        return f'a note from {who}: "{t[:120]}{"..." if len(t) > 120 else ""}"'
    return f"{item.get('name')} ({human_size(item.get('size', 0))}) from {who}"


def human_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def summary(limit: int = 5) -> str:
    """For Jarvis: what's on the shelf, newest first."""
    all_items = items()
    if not all_items:
        return "The share shelf is empty."
    lines = [describe(i) for i in all_items[:limit]]
    more = f" (and {len(all_items) - limit} more)" if len(all_items) > limit else ""
    return f"{len(all_items)} on the share shelf{more}: " + "; ".join(lines) + "."


def act(do: str) -> str:
    """Jarvis's share tool (skills.py "share"). Real effects go through actions / assist (faked in the tests)."""
    from pc import actions
    from jarvis import assist
    if do == "clear":
        n = clear()
        return f"Cleared the share shelf ({n})." if n else "The share shelf was already empty."
    if do == "send_clipboard":
        got = assist.read_clipboard(MAX_TEXT)
        prefix = "Clipboard text: "
        if not got.startswith(prefix):
            return got
        add_text(got[len(prefix):].split(" [cut: ")[0], "pc")
        return "Sent the clipboard to your phone. It's on the Share shelf in Sanad Pocket."
    if do == "copy_latest_note":
        item = latest("phone", "text") or latest(kind="text")
        if not item:
            return "There's no note on the share shelf."
        assist.copy_to_clipboard(item["text"])
        return "Copied the note to the clipboard: " + item["text"][:120]
    if do == "link_latest":                 # the shelf file's Drive link: on, and copied (Share + Drive, 2026-12-05)
        item = latest("phone", "file") or latest(kind="file")
        p = path_of(item) if item else None
        if not p:
            return "There's no file on the share shelf."
        try:
            drive.set_private(p.name, False)
            url = next((f["url"] for f in drive.listing(*_link_base()) if f["key"] == p.name), "")
        except (KeyError, OSError) as e:
            return f"I couldn't make a link for {p.name}: {e}"
        if not url:
            return f"{p.name} has a link now, but Drive's links aren't ready (Admin → Files)."
        assist.copy_to_clipboard(url)
        return f"The link to {p.name} works now and it's on the clipboard."
    if do in ("open_latest", "show_latest"):
        item = latest("phone", "file") or latest(kind="file")
        p = path_of(item) if item else None
        if not p:
            return "There's no file on the share shelf."
        if do == "show_latest" or risky(item):
            text = actions.reveal_path(str(p))
            return ("That's a program or script, so I only showed it in its folder. " if do == "open_latest" else "") + text
        return actions.open_path(str(p))
    return summary()
