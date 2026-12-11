"""Sanad Drive, Files + download links: drive_links.json, sync() with DRIVE_DIR, lookup(token), expiry, private ("off") links,
passwords per link, safe names, delete, zip of a folder.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import json
import logging
import os
import secrets
import shutil
import time
import zipfile
from pathlib import Path

from drive import phonestore
from drive.phonestore import PhoneError
from drive import drive as D

log = logging.getLogger("drive")


# ---------------------------------------------------------------- files + links
def _visible(p: Path):
    n = p.name
    return not (n.startswith(".") or n.startswith("~$") or n.lower() in D.SKIP or n.endswith((".tmp", ".part", ".crdownload")))


def _load():
    try:
        return json.loads(D.LINKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(links):
    tmp = D.LINKS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, D.LINKS_FILE)


def _dir_size(p: Path):
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def sync():
    """Give every item in the folder a link; drop links of items that are gone. Returns (items, links)."""
    with D._lock:
        links = D._load()
        items = sorted((p for p in D.DRIVE_DIR.iterdir() if D._visible(p)), key=lambda p: p.stat().st_mtime, reverse=True)
        phone_files = None
        try:
            if phonestore.available():
                phone_files = phonestore.listdir("drive")
        except PhoneError:
            phone_files = None
        names = {p.name for p in items} | {D.PHONE + f["name"] for f in phone_files or []}
        changed = False
        for n in list(links):
            if n not in names and not (D.is_phone(n) and phone_files is None):   # phone away: keep its links
                links.pop(n)
                changed = True
        for n in [p.name for p in items] + [D.PHONE + f["name"] for f in phone_files or []]:
            if n not in links:
                links[n] = {"token": secrets.token_urlsafe(12), "created": int(time.time()),
                            "expires": 0, "downloads": 0, "last": 0}
                changed = True
        if changed:
            D._save(links)
        return items, phone_files, links


def lookup(token):
    """token -> (Path or PhoneItem, info, key) for a live link, else None."""
    if not token or len(token) > 64:
        return None
    with D._lock:
        links = D._load()
        for name, info in links.items():
            if secrets.compare_digest(info.get("token", ""), token):
                if info.get("off"):                 # a shelf file nobody asked a link for (set_private)
                    return None
                if info.get("expires") and time.time() > info["expires"]:
                    return None
                if D.is_phone(name):
                    return D.PhoneItem(name[len(D.PHONE):]), info, name
                p = D.DRIVE_DIR / name
                if p.parent != D.DRIVE_DIR or not p.exists() or not D._visible(p):
                    return None
                return p, info, name
    return None


def own_file(key):
    """/admin's own preview (2026-12-05, user: a file sent from the phone said "Preview unavailable"): the file for a
    Drive key whether its link is public, private (a shelf file) or expired: Path or PhoneItem, else None."""
    key = str(key or "")
    with D._lock:
        if key not in D._load():
            return None
    if D.is_phone(key):
        return D.PhoneItem(key[len(D.PHONE):])
    p = D.DRIVE_DIR / key
    return p if p.parent == D.DRIVE_DIR and p.is_file() and D._visible(p) else None


def count_download(name):
    with D._lock:
        links = D._load()
        if name in links:
            links[name]["downloads"] = links[name].get("downloads", 0) + 1
            links[name]["last"] = int(time.time())
            D._save(links)


def relink(name):
    with D._lock:
        links = D._load()
        if name not in links:
            raise KeyError(name)
        links[name].update(token=secrets.token_urlsafe(12), created=int(time.time()), downloads=0, last=0)
        if links[name].get("expires") and time.time() > links[name]["expires"]:
            links[name]["expires"] = 0     # a new link for an expired one should work (pick a new expiry after)
        D._save(links)


def set_expiry(name, days):
    with D._lock:
        links = D._load()
        if name not in links:
            raise KeyError(name)
        links[name]["expires"] = int(time.time() + float(days) * 86400) if days else 0
        D._save(links)


def set_private(name, off=True, new_phone=False):
    """A shelf file's link is off until the user asks for it (off=False = "Get link"). Creates the entry for a file
    that just landed (sync would give it a live link otherwise)."""
    with D._lock:
        links = D._load()
        if name not in links:
            if (not new_phone if D.is_phone(name) else not (D.DRIVE_DIR / name).exists()):
                raise KeyError(name)            # new_phone: a phone file that just landed (_enqueue_drive_upload)
            links[name] = {"token": secrets.token_urlsafe(12), "created": int(time.time()),
                           "expires": 0, "downloads": 0, "last": 0}
        if off:
            links[name]["off"] = True
        else:
            links[name].pop("off", None)
        D._save(links)


def set_pin(name, pin):
    pin = D.clean_pin(pin)
    with D._lock:
        links = D._load()
        if name not in links:
            raise KeyError(name)
        if pin:
            links[name]["pin"] = pin
        else:
            links[name].pop("pin", None)
        D._save(links)
    return pin


def safe_name(name):
    name = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) >= 32)[:180].rstrip(" .")
    if not name:
        raise ValueError("bad file name")
    if D.WIN_RESERVED.fullmatch(name.split(".")[0].strip()):
        name = "_" + name                  # "CON", "nul.txt", "COM1.jpg": Windows devices, not files
    return name


def unique_path(name):
    p = D.DRIVE_DIR / name
    stem, ext = os.path.splitext(name)
    i = 2
    while p.exists():
        p = D.DRIVE_DIR / f"{stem} ({i}){ext}"
        i += 1
    return p


def item_path(name):
    if D.is_phone(name):
        raise PhoneError("It's on the phone, not on this PC.")
    p = D.DRIVE_DIR / D.safe_name(name)
    if p.parent != D.DRIVE_DIR or not p.exists():
        raise KeyError(name)
    return p


def delete(name):
    """Delete a Drive item: into the trash (with its link, so a restore brings the same link back) unless the
    trash is off; then PC → Recycle Bin, phone → removed."""
    if D.TRASH_DAYS:
        with D._lock:
            info = D._load().get(name)
        if D.is_phone(name):
            n = D.safe_name(name[len(D.PHONE):])
            st = phonestore.stat("drive/" + n)
            if not st:
                raise KeyError(name)
            entry = {"what": "drive", "name": n, "where": "phone", "dir": False, "size": st[0], "count": 1,
                     "path": name, "link": info, "by": "admin"}
            D._trash_put(entry, phone_rel="drive/" + n)
        else:
            p = D.item_path(name)
            entry = {"what": "drive", "name": p.name, "where": "pc", "dir": p.is_dir(),
                     "size": D._dir_size(p) if p.is_dir() else p.stat().st_size,
                     "count": sum(len(f) for _, _, f in os.walk(p)) if p.is_dir() else 1,
                     "path": name, "link": info, "by": "admin"}
            D._trash_put(entry, pc_src=p)
        with D._lock:
            links = D._load()
            if links.pop(name, None) is not None:
                D._save(links)
        return
    if D.is_phone(name):
        phonestore.remove("drive/" + D.safe_name(name[len(D.PHONE):]))
        with D._lock:                     # the link dies now, not at the next listing
            links = D._load()
            if links.pop(name, None) is not None:
                D._save(links)
        return
    D.recycle(D.item_path(name))


def recycle(p: Path):
    """Move to the Recycle Bin (falls back to a plain delete)."""
    try:
        from win32com.shell import shell, shellcon
        flags = shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT | shellcon.FOF_NOERRORUI
        rc, aborted = shell.SHFileOperation((0, shellcon.FO_DELETE, str(p), None, flags, None, None))
        if rc == 0 and not aborted and not p.exists():
            return
        log.warning("recycle failed rc=%s, deleting", rc)
    except Exception as e:
        log.warning("recycle: %r", e)
    shutil.rmtree(p) if p.is_dir() else p.unlink()


def zip_for(folder: Path) -> Path:
    """A cached .zip of a folder, rebuilt when anything inside changed."""
    D.ZIP_DIR.mkdir(exist_ok=True)
    newest = folder.stat().st_mtime
    files = []
    for root, dirs, fs in os.walk(folder):
        for d in dirs:
            newest = max(newest, os.path.getmtime(os.path.join(root, d)))
        for f in fs:
            fp = os.path.join(root, f)
            newest = max(newest, os.path.getmtime(fp))
            files.append(fp)
    out = D.ZIP_DIR / (folder.name + ".zip")
    if out.exists() and out.stat().st_mtime >= newest and out.stat().st_size > 0:
        return out
    tmp = out.with_suffix(".building")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for fp in files:
            z.write(fp, os.path.join(folder.name, os.path.relpath(fp, folder)))
    os.replace(tmp, out)
    log.info("zipped folder %s (%d files)", folder.name, len(files))
    return out
