"""Sanad Drive: drop files in sanad/drive/, send a link, the other person's browser downloads it.

- Every file (or folder, sent as a .zip) in DRIVE_DIR gets a random link token, kept in
  sanad/drive_links.json ({name: {token, created, expires, downloads, last}}).
- A second, tiny web server (ShareServer, its own thread) listens on 0.0.0.0:<port>
  and answers ONLY GET/HEAD /d/<token>. The hub itself stays on 127.0.0.1.
- The port is opened on the router with UPnP (ports.igd) and in Windows Firewall
  (one UAC prompt, ports.run_elevated_netsh).
- Link = https://<public IP>/d/<token> once the free Let's Encrypt IP certificate is in place (tls_ip.py, 2026-11-22;
  router 443 -> HTTPS share server), else http://<public IP>:<port>/d/<token>. Old http links redirect to https.
  The public IP comes from the router; it
  can change when the router reconnects, which breaks links already sent.
- Upload requests ("get files from someone"): a link http://<public IP>:<port>/u/<token> opens a
  page where anyone with it can send files. They land in sanad/inbox/<request name>/ right away
  (sanad/drive_requests.json {id: {name, token, folder, created, expires, max_bytes, open, files,
  bytes, last}}). Uploads go in 8 MB chunks to a .part file, so a dropped connection resumes. Each .part has a
  .json beside it (name, folder, size): GET /u/<token>/partial lists unfinished uploads, so after the page was
  closed (browser shut, phone died) the sender picks the same files again and they carry on (kept 7 days).
- Phone storage (phonestore.py: the phone's own storage up to a quota + its microSD, one pool): Drive items on
  the phone have link keys "phone:<name>"; upload requests with "to": "phone" put received files there. Copies
  to the phone are slow (~5-15 MB/s),
  so they run on one background thread (_worker): files waiting for it sit in hidden ".tophone" folders on
  the PC (picked up again after a restart). Moving a file between the PC and the phone keeps its link.
- "manage" requests (default for new ones, 2026-11-19) are shared folders, like Google Drive: the /u/<token> page
  browses the folder (sub-folders too), previews, downloads (GET /u/<token>/f/<path>, Range), makes folders
  (POST /u/<token>/mkdir) and deletes files or folders (POST /u/<token>/del; both need the X-Sanad header).
  Uploads go into the folder being viewed (?path=), a dropped folder keeps its structure. A closed link still
  browses and downloads (no uploads, no changes); an expired one shows nothing. Deleting the link deletes its
  files too (PC: Recycle Bin). The link's "bytes"/"files" are what is in the folder now (recounted on deletes).
- Share and Drive are one place (2026-12-05, user: "make the share and the drive together"): the Share shelf's files
  (share.py, PC <-> the user's own phone) live in DRIVE_DIR too. A file put on the shelf has a PRIVATE link ("off":
  true in drive_links.json): lookup refuses it until the user picks "Get link" (set_private(name, False)), so
  sending something to your own phone never makes it public. Files uploaded as Drive files get live links as before.
- Passwords (2026-11-22): any download link ("pin" in drive_links.json) or shared folder ("pin" in
  drive_requests.json) can need a password, set in /admin. Without the cookie the link shows a password page
  (POST pin=...); a right one sets an HttpOnly cookie scoped to /d/<token> or /u/<token> whose value is
  HMAC(drive_secret.key, token + pin), so changing the password or making a new link logs everyone out.
  /admin gets the same value as "auth" and adds ?a=<auth> to its own previews/Open links. Wrong guesses are
  limited per IP (PIN_IP_MAX per 15 min) and per link (PIN_LINK_MAX per hour, then nobody new gets in for a while).
- Ideas from Immich (2026-11-23, own code): thumbnails + date taken (drive_media.py; GET /u/<token>/t/<path>,
  /d/<token>?t=1), a Photos view of a shared folder grouped by the day taken (GET /u/<token>/photos), a trash
  (deleting moves things to sanad/drive_trash/<id>/ or the phone's Sanad/.trash/<id>/ for TRASH_DAYS days, restore
  puts them back with the same link; sanad/drive_trash.json), and duplicates: a finished upload identical to a file
  already in the shared folder (same size + sha256) is dropped, and the page asks first (POST /u/<token>/has, quick
  hash of the first and last MB) so a file that's already there isn't sent again.

Map of this file (each part starts with a `# ------- <name>` line): passwords · files + links (DRIVE_DIR,
LINKS_FILE) · upload requests (inbox, shared folders) · trash · photos, thumbnails, same files · public server
(the /d/ and /u/ routes, build_app) · ShareServer (the public server's thread) / HttpFront (the plain-HTTP port: ACME check + redirect to https) ·
phone storage: background copies (_worker). /admin's Drive endpoints are in routes_net.py; the page the public
sees is web/drive_upload.html.
"""
import hashlib
import hmac
import json
import logging
import re
import os
import secrets
import shutil
import threading
import time
import zipfile
from pathlib import Path

from config import (APP_DIR, DRIVE_DIR as _DRIVE_DIR, DRIVE_INBOX_DIR, DRIVE_LINKS_FILE, DRIVE_REQUESTS_FILE,
                    DRIVE_SECRET_FILE, DRIVE_TRASH_DIR, DRIVE_TRASH_FILE, LOG_DIR)
import drive_media as media
import phonestore
import zipstream
from phonestore import PhoneError

log = logging.getLogger("drive")

DRIVE_DIR = _DRIVE_DIR
DRIVE_DIR.mkdir(exist_ok=True)
LINKS_FILE = DRIVE_LINKS_FILE
ZIP_DIR = LOG_DIR / "drive_zip"
FW_KEY = "drive"
INBOX_DIR = DRIVE_INBOX_DIR
PARTS_DIR = INBOX_DIR / ".parts"
REQ_FILE = DRIVE_REQUESTS_FILE
CHUNK_MAX = 32 * 1024 * 1024        # the page sends 8 MB chunks; refuse anything much bigger
DISK_RESERVE = 5 * 1024 ** 3        # never let uploads fill the disk past this
SECRET_FILE = DRIVE_SECRET_FILE
PIN_MAX_LEN = 32
PIN_IP_MAX = 8                      # wrong passwords per IP per 15 min
PIN_LINK_MAX = 40                   # wrong passwords per link per hour (all IPs)
on_received = None                  # main sets it: fn(request_name, file_name, size), called from the share thread
SKIP = {"desktop.ini", "thumbs.db", ".ds_store"}
_lock = threading.RLock()
PHONE = "phone:"                    # link key prefix of Drive items on the phone (":" can't be in a PC name)
STAGE_DRIVE = DRIVE_DIR / ".tophone"   # <hex>/<name>: uploaded here, waiting to be copied to the card
STAGE_INBOX = INBOX_DIR / ".tophone"   # <rid>/<hex>/<name>: received for a phone request, waiting for the card


class PhoneItem:
    def __init__(self, name, rel=None):
        self.name, self.rel = name, rel or "drive/" + name


def is_phone(key):
    return str(key).startswith(PHONE)


# ---------------------------------------------------------------- passwords
_secret_val = b""


def _secret() -> bytes:
    global _secret_val
    if not _secret_val:
        with _lock:
            try:
                _secret_val = bytes.fromhex(SECRET_FILE.read_text().strip())
            except (OSError, ValueError):
                _secret_val = b""
            if len(_secret_val) < 32:
                _secret_val = secrets.token_bytes(32)
                SECRET_FILE.write_text(_secret_val.hex())
    return _secret_val


def clean_pin(pin) -> str:
    """'' = no password. Raises ValueError for one that can't be typed reliably."""
    pin = str(pin or "").strip()
    if len(pin) > PIN_MAX_LEN or any(ord(c) < 32 for c in pin):
        raise ValueError(f"A password can be up to {PIN_MAX_LEN} characters.")
    return pin


def pin_auth(token: str, pin: str) -> str:
    """The cookie value that opens a link with this password ('' when it has none)."""
    if not pin:
        return ""
    return hmac.new(_secret(), f"{token}\0{pin}".encode(), hashlib.sha256).hexdigest()[:40]


def pin_cookie(token: str) -> str:
    return "sp_" + hashlib.sha256(token.encode()).hexdigest()[:12]


_fails: dict = {}                    # ("ip", ip) / ("link", token) -> [times of wrong passwords]


def pin_blocked(token, ip) -> bool:
    now = time.time()
    with _lock:
        a = [t for t in _fails.get(("ip", ip), []) if now - t < 900]
        b = [t for t in _fails.get(("link", token), []) if now - t < 3600]
        _fails[("ip", ip)], _fails[("link", token)] = a, b
        return len(a) >= PIN_IP_MAX or len(b) >= PIN_LINK_MAX


def pin_failed(token, ip):
    now = time.time()
    with _lock:
        _fails.setdefault(("ip", ip), []).append(now)
        _fails.setdefault(("link", token), []).append(now)
        if len(_fails) > 5000:       # never grows without bound
            for k in [k for k, v in _fails.items() if not v or now - v[-1] > 3600]:
                del _fails[k]


# ---------------------------------------------------------------- files + links
def _visible(p: Path):
    n = p.name
    return not (n.startswith(".") or n.startswith("~$") or n.lower() in SKIP or n.endswith((".tmp", ".part", ".crdownload")))


def _load():
    try:
        return json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(links):
    tmp = LINKS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, LINKS_FILE)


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
    with _lock:
        links = _load()
        items = sorted((p for p in DRIVE_DIR.iterdir() if _visible(p)), key=lambda p: p.stat().st_mtime, reverse=True)
        phone_files = None
        try:
            if phonestore.available():
                phone_files = phonestore.listdir("drive")
        except PhoneError:
            phone_files = None
        names = {p.name for p in items} | {PHONE + f["name"] for f in phone_files or []}
        changed = False
        for n in list(links):
            if n not in names and not (is_phone(n) and phone_files is None):   # phone away: keep its links
                links.pop(n)
                changed = True
        for n in [p.name for p in items] + [PHONE + f["name"] for f in phone_files or []]:
            if n not in links:
                links[n] = {"token": secrets.token_urlsafe(12), "created": int(time.time()),
                            "expires": 0, "downloads": 0, "last": 0}
                changed = True
        if changed:
            _save(links)
        return items, phone_files, links


def lookup(token):
    """token -> (Path or PhoneItem, info, key) for a live link, else None."""
    if not token or len(token) > 64:
        return None
    with _lock:
        links = _load()
        for name, info in links.items():
            if secrets.compare_digest(info.get("token", ""), token):
                if info.get("off"):                 # a shelf file nobody asked a link for (set_private)
                    return None
                if info.get("expires") and time.time() > info["expires"]:
                    return None
                if is_phone(name):
                    return PhoneItem(name[len(PHONE):]), info, name
                p = DRIVE_DIR / name
                if p.parent != DRIVE_DIR or not p.exists() or not _visible(p):
                    return None
                return p, info, name
    return None


def own_file(key):
    """/admin's own preview (2026-12-05, user: a file sent from the phone said "Preview unavailable"): the file for a
    Drive key whether its link is public, private (a shelf file) or expired: Path or PhoneItem, else None."""
    key = str(key or "")
    with _lock:
        if key not in _load():
            return None
    if is_phone(key):
        return PhoneItem(key[len(PHONE):])
    p = DRIVE_DIR / key
    return p if p.parent == DRIVE_DIR and p.is_file() and _visible(p) else None


def count_download(name):
    with _lock:
        links = _load()
        if name in links:
            links[name]["downloads"] = links[name].get("downloads", 0) + 1
            links[name]["last"] = int(time.time())
            _save(links)


def relink(name):
    with _lock:
        links = _load()
        if name not in links:
            raise KeyError(name)
        links[name].update(token=secrets.token_urlsafe(12), created=int(time.time()), downloads=0, last=0)
        if links[name].get("expires") and time.time() > links[name]["expires"]:
            links[name]["expires"] = 0     # a new link for an expired one should work (pick a new expiry after)
        _save(links)


def set_expiry(name, days):
    with _lock:
        links = _load()
        if name not in links:
            raise KeyError(name)
        links[name]["expires"] = int(time.time() + float(days) * 86400) if days else 0
        _save(links)


def set_private(name, off=True, new_phone=False):
    """A shelf file's link is off until the user asks for it (off=False = "Get link"). Creates the entry for a file
    that just landed (sync would give it a live link otherwise)."""
    with _lock:
        links = _load()
        if name not in links:
            if (not new_phone if is_phone(name) else not (DRIVE_DIR / name).exists()):
                raise KeyError(name)            # new_phone: a phone file that just landed (_enqueue_drive_upload)
            links[name] = {"token": secrets.token_urlsafe(12), "created": int(time.time()),
                           "expires": 0, "downloads": 0, "last": 0}
        if off:
            links[name]["off"] = True
        else:
            links[name].pop("off", None)
        _save(links)


def set_pin(name, pin):
    pin = clean_pin(pin)
    with _lock:
        links = _load()
        if name not in links:
            raise KeyError(name)
        if pin:
            links[name]["pin"] = pin
        else:
            links[name].pop("pin", None)
        _save(links)
    return pin


WIN_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)")


def safe_name(name):
    name = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) >= 32)[:180].rstrip(" .")
    if not name:
        raise ValueError("bad file name")
    if WIN_RESERVED.fullmatch(name.split(".")[0].strip()):
        name = "_" + name                  # "CON", "nul.txt", "COM1.jpg": Windows devices, not files
    return name


def unique_path(name):
    p = DRIVE_DIR / name
    stem, ext = os.path.splitext(name)
    i = 2
    while p.exists():
        p = DRIVE_DIR / f"{stem} ({i}){ext}"
        i += 1
    return p


def item_path(name):
    if is_phone(name):
        raise PhoneError("It's on the phone, not on this PC.")
    p = DRIVE_DIR / safe_name(name)
    if p.parent != DRIVE_DIR or not p.exists():
        raise KeyError(name)
    return p


def delete(name):
    """Delete a Drive item: into the trash (with its link, so a restore brings the same link back) unless the
    trash is off; then PC → Recycle Bin, phone → removed."""
    if TRASH_DAYS:
        with _lock:
            info = _load().get(name)
        if is_phone(name):
            n = safe_name(name[len(PHONE):])
            st = phonestore.stat("drive/" + n)
            if not st:
                raise KeyError(name)
            entry = {"what": "drive", "name": n, "where": "phone", "dir": False, "size": st[0], "count": 1,
                     "path": name, "link": info, "by": "admin"}
            _trash_put(entry, phone_rel="drive/" + n)
        else:
            p = item_path(name)
            entry = {"what": "drive", "name": p.name, "where": "pc", "dir": p.is_dir(),
                     "size": _dir_size(p) if p.is_dir() else p.stat().st_size,
                     "count": sum(len(f) for _, _, f in os.walk(p)) if p.is_dir() else 1,
                     "path": name, "link": info, "by": "admin"}
            _trash_put(entry, pc_src=p)
        with _lock:
            links = _load()
            if links.pop(name, None) is not None:
                _save(links)
        return
    if is_phone(name):
        phonestore.remove("drive/" + safe_name(name[len(PHONE):]))
        with _lock:                     # the link dies now, not at the next listing
            links = _load()
            if links.pop(name, None) is not None:
                _save(links)
        return
    recycle(item_path(name))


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
    ZIP_DIR.mkdir(exist_ok=True)
    newest = folder.stat().st_mtime
    files = []
    for root, dirs, fs in os.walk(folder):
        for d in dirs:
            newest = max(newest, os.path.getmtime(os.path.join(root, d)))
        for f in fs:
            fp = os.path.join(root, f)
            newest = max(newest, os.path.getmtime(fp))
            files.append(fp)
    out = ZIP_DIR / (folder.name + ".zip")
    if out.exists() and out.stat().st_mtime >= newest and out.stat().st_size > 0:
        return out
    tmp = out.with_suffix(".building")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for fp in files:
            z.write(fp, os.path.join(folder.name, os.path.relpath(fp, folder)))
    os.replace(tmp, out)
    log.info("zipped folder %s (%d files)", folder.name, len(files))
    return out


# ---------------------------------------------------------------- upload requests (inbox)
def _rload():
    try:
        return json.loads(REQ_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _rsave(reqs):
    tmp = REQ_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, REQ_FILE)


def _rget(reqs, rid):
    if rid not in reqs:
        raise KeyError(rid)
    return reqs[rid]


def req_live(r):
    return bool(r.get("open", True)) and not (r.get("expires") and time.time() > r["expires"])


def req_create(name, days=0, max_gb=5, to="pc", manage=True, pin=""):
    name = safe_name(name or time.strftime("Upload %Y-%m-%d"))[:80]
    pin = clean_pin(pin)
    with _lock:
        reqs = _rload()
        INBOX_DIR.mkdir(exist_ok=True)
        used = {r.get("folder") for r in reqs.values()}
        folder, i = name, 2
        while folder in used or (INBOX_DIR / folder).exists():
            folder = f"{name} ({i})"
            i += 1
        if to != "phone":
            (INBOX_DIR / folder).mkdir()
        rid = secrets.token_hex(4)
        now = int(time.time())
        reqs[rid] = {"name": name, "token": secrets.token_urlsafe(12), "folder": folder, "created": now,
                     "expires": int(now + float(days) * 86400) if days else 0,
                     "max_bytes": int(float(max_gb) * 1024 ** 3) if max_gb else 0,
                     "open": True, "files": 0, "bytes": 0, "last": 0}
        if to == "phone":
            reqs[rid]["to"] = "phone"
        reqs[rid]["manage"] = bool(manage)
        if pin:
            reqs[rid]["pin"] = pin
        _rsave(reqs)
        return rid, reqs[rid]


def req_never_expire() -> int:
    """Shared folders never expire (user, 2026-12-07 Files Q&A: "remove the link expired", also the old dates).
    Clears every end date; run at startup. Returns how many changed."""
    with _lock:
        reqs = _rload()
        n = 0
        for r in reqs.values():
            if isinstance(r, dict) and r.get("expires"):
                r["expires"] = 0
                n += 1
        if n:
            _rsave(reqs)
        return n


def req_set(rid, **kw):
    with _lock:
        reqs = _rload()
        r = _rget(reqs, rid)
        if "open" in kw:
            r["open"] = bool(kw["open"])
        if "days" in kw:
            r["expires"] = int(time.time() + float(kw["days"]) * 86400) if kw["days"] else 0
        if "max_gb" in kw:
            r["max_bytes"] = int(float(kw["max_gb"]) * 1024 ** 3) if kw["max_gb"] else 0
        if "manage" in kw:
            r["manage"] = bool(kw["manage"])
        if "pin" in kw:
            pin = clean_pin(kw["pin"])
            if pin:
                r["pin"] = pin
            else:
                r.pop("pin", None)
        _rsave(reqs)
        return r


def clean_sub(path) -> str:
    """'a/b' from a path given by a page: every part made a clean name, no '..'. '' = the folder itself."""
    out = []
    for x in str(path or "").replace("\\", "/").split("/"):
        x = x.strip()
        if x in ("", "."):
            continue
        if x == "..":
            raise ValueError("bad path")
        out.append(safe_name(x)[:120])
    if len(out) > 16:
        raise ValueError("folders too deep")
    return "/".join(out)


def _join(*parts):
    return "/".join(x for x in parts if x)


def _proot(r):
    return f"inbox/{r['folder']}"


def req_delete(rid, files=True):
    """Delete the link, and (files=True) everything that came in through it: PC folder → Recycle Bin,
    phone folder removed, files still waiting for the phone dropped."""
    with _lock:
        reqs = _rload()
        r = _rget(reqs, rid)
        reqs.pop(rid)
        _rsave(reqs)
    if PARTS_DIR.exists():
        for part in list(PARTS_DIR.glob(f"{rid}_*.part")) + list(PARTS_DIR.glob(f"{rid}_*.json")):
            try:
                part.unlink()
            except OSError:
                pass
    if not files:
        return
    shutil.rmtree(STAGE_INBOX / rid, ignore_errors=True)
    if TRASH_DAYS:                       # the whole folder + the link's record go to the trash: a restore brings both back
        entry = {"what": "share", "name": r["folder"], "dir": True, "rid": rid, "req_name": r["name"], "req": r,
                 "size": r.get("bytes", 0), "count": r.get("files", 0), "by": "admin"}
        try:
            if r.get("to") == "phone":
                entry["where"] = "phone"
                _trash_put(entry, phone_rel=_proot(r))
            else:
                d = INBOX_DIR / r["folder"]
                if d.exists() and d.parent == INBOX_DIR:
                    entry["where"] = "pc"
                    _trash_put(entry, pc_src=d)
        except KeyError:
            pass                         # nothing was in it
        log.info("inbox: deleted the link %s, its files are in the trash", r["name"])
        return
    if r.get("to") == "phone":
        phonestore.rmtree(_proot(r))
    else:
        d = INBOX_DIR / r["folder"]
        if d.exists() and d.parent == INBOX_DIR:
            recycle(d)
    log.info("inbox: deleted the link %s and its files", r["name"])


def req_on_phone(rid):
    return _rget(_rload(), rid).get("to") == "phone"


def req_folder(rid) -> Path:
    r = _rget(_rload(), rid)
    if r.get("to") == "phone":
        raise PhoneError("Those files are on the phone (Sanad/inbox), not on this PC.")
    d = INBOX_DIR / r["folder"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def req_lookup(token, closed_ok=False):
    """token -> (id, request) for an open, unexpired request, else None.
    closed_ok: a closed (but unexpired) "manage" request counts too: its sender may still browse and download."""
    if not token or len(token) > 64:
        return None
    with _lock:
        for rid, r in _rload().items():
            if secrets.compare_digest(r.get("token", ""), token):
                if req_live(r):
                    return rid, r
                expired = r.get("expires") and time.time() > r["expires"]
                return (rid, r) if closed_ok and r.get("manage") and not expired else None
    return None


def _staged(rid):
    """Files received for a phone request still waiting for the phone: [(Path, sub)]."""
    base = STAGE_INBOX / rid
    out = []
    for f in base.rglob("*") if base.exists() else []:
        if f.is_file():
            rel = f.relative_to(base).parts        # <hex>/<sub...>/<name>
            out.append((f, "/".join(rel[1:-1])))
    return out


def req_list(rid, r, sub=""):
    """(folders, files) in a shared folder (or a sub-folder of it). folders: [{name, mtime}],
    files: [{name, size, mtime, busy}] (busy = still being copied to the phone).
    KeyError if the sub-folder doesn't exist; PhoneError if the phone isn't reachable."""
    sub = clean_sub(sub)
    if r.get("to") == "phone":
        folders, files = phonestore.scan(_join(_proot(r), sub))
        folders, files = [dict(f) for f in folders], [dict(f, busy=False) for f in files]
        names = {f["name"] for f in folders}
        for f, fsub in _staged(rid):
            try:
                st = f.stat()
            except OSError:
                continue
            if fsub == sub:
                files.append({"name": f.name, "size": st.st_size, "mtime": int(st.st_mtime), "busy": True})
            elif fsub.startswith(sub + "/" if sub else "") and fsub:
                child = fsub[len(sub) + 1 if sub else 0:].split("/")[0]
                if child not in names:
                    names.add(child)
                    folders.append({"name": child, "mtime": int(st.st_mtime)})
        if sub and not folders and not files:
            parent, _, leaf = sub.rpartition("/")
            if leaf not in {f["name"] for f in phonestore.scan(_join(_proot(r), parent), 0)[0]}:
                raise KeyError(sub)
    else:
        d = INBOX_DIR / r["folder"] / sub if sub else INBOX_DIR / r["folder"]
        if sub and not d.is_dir():
            raise KeyError(sub)
        folders, files = [], []
        for x in d.iterdir() if d.exists() else []:
            if not _visible(x):
                continue
            try:
                st = x.stat()
            except OSError:
                continue
            if x.is_dir():
                folders.append({"name": x.name, "mtime": int(st.st_mtime)})
            elif x.is_file():
                files.append({"name": x.name, "size": st.st_size, "mtime": int(st.st_mtime), "busy": False})
    colors = r.get("colors") or {}
    for f in folders:
        c = colors.get(_join(sub, f["name"]))
        if c:
            f["color"] = c
    folders.sort(key=lambda f: f["name"].lower())
    files.sort(key=lambda f: f["mtime"], reverse=True)
    return folders, files


def req_target(rid, r, path):
    """A file in a shared folder by its path ('a/b/x.jpg') -> Path (PC) or PhoneItem. KeyError if none."""
    path = clean_sub(path)
    if not path:
        raise KeyError(path)
    sub, _, name = path.rpartition("/")
    if r.get("to") == "phone":
        if not any(f["name"] == name for f in phonestore.listdir(_join(_proot(r), sub), 0)):
            raise KeyError(name)
        return PhoneItem(name, _join(_proot(r), path))
    root = INBOX_DIR / r["folder"]
    p = root / path
    if not p.is_file() or not _visible(p) or root not in p.parents:
        raise KeyError(name)
    return p


def _recount(rid):
    """Set the link's bytes/files to what is in its folder now (+ files still waiting for the phone)."""
    with _lock:
        reqs = _rload()
        if rid not in reqs:
            return
        r = reqs[rid]
    if r.get("to") == "phone":
        size, count = phonestore.du(_proot(r))
        for f, _ in _staged(rid):
            try:
                size, count = size + f.stat().st_size, count + 1
            except OSError:
                pass
    else:
        size = count = 0
        d = INBOX_DIR / r["folder"]
        for root, dirs, fs in os.walk(d) if d.exists() else []:
            for f in fs:
                if _visible(Path(f)):
                    try:
                        size, count = size + os.path.getsize(os.path.join(root, f)), count + 1
                    except OSError:
                        pass
    with _lock:
        reqs = _rload()
        if rid in reqs:
            reqs[rid]["bytes"], reqs[rid]["files"] = size, count
            _rsave(reqs)


FOLDER_COLORS = ("blue", "green", "teal", "purple", "pink", "red", "orange", "gray")   # "" = the default (amber)


def _colors_under(colors, path):
    """{rest: color} of `path` itself ("") and everything below it ("x/y")."""
    return {("" if k == path else k[len(path) + 1:]): v for k, v in colors.items() if k == path or k.startswith(path + "/")}


def req_color(rid, path, color):
    """Colour of a folder inside a shared folder (the public page's "Color"). '' puts back the default.
    KeyError if there's no such folder, ValueError for an unknown colour."""
    path, color = clean_sub(path), str(color or "").strip().lower()
    if not path or (color and color not in FOLDER_COLORS):
        raise ValueError(color)
    r = _rget(_rload(), rid)
    sub, _, name = path.rpartition("/")
    if name not in {f["name"] for f in req_list(rid, r, sub)[0]}:
        raise KeyError(path)
    with _lock:
        reqs = _rload()
        colors = _rget(reqs, rid).setdefault("colors", {})
        if color:
            colors[path] = color
        else:
            colors.pop(path, None)
        if not colors:
            reqs[rid].pop("colors")
        _rsave(reqs)
    return color


def _colors_edit(rid, fn):
    with _lock:
        reqs = _rload()
        r = reqs.get(rid)
        if not r:
            return {}
        colors = dict(r.get("colors") or {})
        out = fn(colors)
        if colors:
            r["colors"] = colors
        else:
            r.pop("colors", None)
        _rsave(reqs)
        return out


def _colors_take(rid, path):
    """A folder was deleted: drop its colours (and its sub-folders') and return them, so a restore brings them back."""
    def fn(colors):
        took = _colors_under(colors, path)
        for k in took:
            colors.pop(_join(path, k), None)
        return took
    return _colors_edit(rid, fn)


def _colors_put(rid, path, took):
    """The folder came back at `path`: its colours too."""
    if took:
        _colors_edit(rid, lambda colors: colors.update({_join(path, k): v for k, v in took.items()}))


def req_mkdir(rid, sub, name):
    """New folder inside a shared folder. Returns its (unique) name."""
    r = _rget(_rload(), rid)
    sub, name = clean_sub(sub), safe_name(name)[:120]
    folders, files = req_list(rid, r, sub)
    taken = {f["name"].lower() for f in folders} | {f["name"].lower() for f in files}
    final, i = name, 2
    while final.lower() in taken:
        final = f"{name} ({i})"
        i += 1
    if r.get("to") == "phone":
        phonestore.mkdir(_join(_proot(r), sub, final))
    else:
        (INBOX_DIR / r["folder"] / sub / final if sub else INBOX_DIR / r["folder"] / final).mkdir(parents=True)
    log.info("inbox: folder %s made in %s", _join(sub, final), r["name"])
    return final


def req_remove(rid, path):
    """Delete a file or a folder (with everything in it) from a shared folder. PC: Recycle Bin."""
    """Returns the trash id ('' when the trash is off)."""
    r = _rget(_rload(), rid)
    path = clean_sub(path)
    if not path:
        raise KeyError(path)
    tid = ""
    entry = {"what": "req", "rid": rid, "req_name": r["name"], "path": path, "name": path.rpartition("/")[2], "by": "link"}
    took = _colors_under(r.get("colors") or {}, path)
    if took:
        entry["colors"] = took                   # a restore paints it again
    if r.get("to") == "phone":
        sub, _, name = path.rpartition("/")
        folders, files = phonestore.scan(_join(_proot(r), sub), 0)
        hit = next((f for f in files if f["name"] == name), None)
        if hit:
            if TRASH_DAYS:
                tid = _trash_put(dict(entry, where="phone", dir=False, size=hit["size"], count=1), phone_rel=_join(_proot(r), path))
            else:
                phonestore.remove(_join(_proot(r), path))
        elif any(f["name"] == name for f in folders):
            if TRASH_DAYS:
                size, count = phonestore.du(_join(_proot(r), path))
                tid = _trash_put(dict(entry, where="phone", dir=True, size=size, count=count), phone_rel=_join(_proot(r), path))
            else:
                phonestore.rmtree(_join(_proot(r), path))
        else:
            raise KeyError(path)
    else:
        root = INBOX_DIR / r["folder"]
        p = root / path
        if not p.exists() or root not in p.parents:
            raise KeyError(path)
        if TRASH_DAYS:
            d = p.is_dir()
            tid = _trash_put(dict(entry, where="pc", dir=d, size=_dir_size(p) if d else p.stat().st_size,
                                  count=sum(len(f) for _, _, f in os.walk(p)) if d else 1), pc_src=p)
        else:
            recycle(p)
    if took:
        _colors_take(rid, path)
    _recount(rid)
    log.info("inbox: %s deleted from %s%s", path, r["name"], " (to the trash)" if tid else "")
    return tid


def _parts(prefix="", skip=None):
    """Unfinished uploads: [(bytes arrived, bytes declared)]. A part never grows past its declared size
    (upload_put refuses it), so the declared size is what it will end up taking."""
    out = []
    for p in PARTS_DIR.glob(f"{prefix}*.part") if PARTS_DIR.exists() else []:
        if p == skip:
            continue
        try:
            have = p.stat().st_size
        except OSError:
            continue
        try:
            want = int(json.loads(part_meta(p).read_text(encoding="utf-8")).get("total", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            want = 0
        out.append((have, max(have, want)))
    return out


def _parts_size(rid, skip=None):
    """Bytes this request's unfinished uploads claim: their declared size, not just what has arrived.
    Counting only what arrived let several uploads started at once each pass the quota check (2026-11-24)."""
    return sum(want for _, want in _parts(f"{rid}_", skip))


def _parts_pending(skip=None):
    """Bytes every unfinished upload (all links) may still write to this PC."""
    return sum(want - have for have, want in _parts("", skip))


def req_left(rid, r, skip=None):
    """Bytes this request may still take (-1 = no limit of its own; the disk reserve still applies)."""
    if not r.get("max_bytes"):
        return -1
    return max(0, r["max_bytes"] - r.get("bytes", 0) - _parts_size(rid, skip))


def disk_left(r=None, skip=None):
    """Bytes uploads may still use: free space minus the reserve and what unfinished uploads will still write.
    For a phone request: also what the phone can still take, minus files waiting to be copied there."""
    INBOX_DIR.mkdir(exist_ok=True)
    pc = max(0, shutil.disk_usage(INBOX_DIR).free - DISK_RESERVE - _parts_pending(skip))
    if not r or r.get("to") != "phone":
        return pc
    waiting = _dir_size(STAGE_INBOX) + _dir_size(STAGE_DRIVE) + sum(want for _, want in _parts("", skip))
    return max(0, min(pc, phonestore.free() - waiting))


_reserve_lock = threading.Lock()      # its own lock: disk_left may ask the phone (slow), so not _lock


def reserve_part(rid, r, part: Path, name, sub, total):
    """Start an upload: check the link's quota and the disk, then claim `total` bytes by writing the part's
    meta, all in one step so uploads started at the same moment can't all pass. None, or ("quota"|"disk", left)."""
    with _reserve_lock:
        left = req_left(rid, r, part)
        if 0 <= left < total:
            return "quota", left
        if disk_left(r, part) < total:
            return "disk", 0
        part_meta(part).write_text(json.dumps({"name": name, "path": sub, "total": total}), encoding="utf-8")
        return None


def clean_parts(max_age=7 * 86400):
    """Drop unfinished uploads nobody resumed for a week (the page offers them again until then)."""
    if not PARTS_DIR.exists():
        return
    for p in PARTS_DIR.glob("*.part"):
        try:
            if time.time() - p.stat().st_mtime > max_age:
                p.unlink()
                part_meta(p).unlink(missing_ok=True)
                log.info("inbox: dropped stale upload %s", p.name)
        except OSError:
            pass
    for m in PARTS_DIR.glob("*.json"):              # its .part finished or went away
        if not m.with_suffix(".part").exists():
            try:
                m.unlink()
            except OSError:
                pass


def part_meta(part: Path) -> Path:
    return part.with_suffix(".json")


def partials(rid):
    """Unfinished uploads of a request, newest first: [{id, name, path, total, have, at}]."""
    out = []
    if not PARTS_DIR.exists():
        return out
    for m in PARTS_DIR.glob(f"{rid}_*.json"):
        part = m.with_suffix(".part")
        try:
            meta = json.loads(m.read_text(encoding="utf-8"))
            have, at = part.stat().st_size, part.stat().st_mtime
        except (OSError, ValueError):
            continue
        out.append({"id": m.stem[len(rid) + 1:], "name": meta.get("name", ""), "path": meta.get("path", ""),
                    "total": int(meta.get("total", 0)), "have": have, "at": int(at)})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out


def _mark_from_internet(p: Path):
    """Mark-of-the-Web, so Windows warns before running a received program or Office macro."""
    try:
        with open(str(p) + ":Zone.Identifier", "w") as f:
            f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    except OSError:
        pass


def req_finish(rid, part: Path, name, sender="", sub=""):
    """Move a complete .part into the request's folder (or sub-folder `sub`). Returns the final file name.
    Phone requests: the file waits in STAGE_INBOX/<rid>/<hex>/<sub>/ and the worker copies it (notified then)."""
    sub = clean_sub(sub)
    with _lock:
        reqs = _rload()
        r = _rget(reqs, rid)
        size = part.stat().st_size
        if r.get("to") == "phone":
            staged = STAGE_INBOX / rid / secrets.token_hex(4) / sub / name if sub else STAGE_INBOX / rid / secrets.token_hex(4) / name
            staged.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part, staged)
            r["files"] = r.get("files", 0) + 1
            r["bytes"] = r.get("bytes", 0) + size
            r["last"] = int(time.time())
            _rsave(reqs)
            log.info("inbox: %s received %s (%d bytes) from %s, copying to the phone", r["name"], _join(sub, name), size, sender or "?")
            _enqueue_inbox(rid, staged)
            return name
        d = INBOX_DIR / r["folder"] / sub if sub else INBOX_DIR / r["folder"]
        d.mkdir(parents=True, exist_ok=True)
        dest = d / name
        stem, ext = os.path.splitext(name)
        i = 2
        while dest.exists():
            dest = d / f"{stem} ({i}){ext}"
            i += 1
        os.replace(part, dest)
        _mark_from_internet(dest)
        r["files"] = r.get("files", 0) + 1
        r["bytes"] = r.get("bytes", 0) + size
        r["last"] = int(time.time())
        _rsave(reqs)
        rname = r["name"]
    log.info("inbox: %s received %s (%d bytes) from %s", rname, _join(sub, dest.name), size, sender or "?")
    if on_received:
        try:
            on_received(rname, dest.name, size)
        except Exception as e:
            log.warning("inbox notify: %r", e)
    return dest.name


def req_listing(public_ip, port):
    out = []
    phone_ok = None
    for rid, r in sorted(_rload().items(), key=lambda kv: kv[1].get("created", 0), reverse=True):
        on_phone = r.get("to") == "phone"
        if on_phone and phone_ok is None:
            phone_ok = phonestore.available()
        exp = r.get("expires", 0)
        out.append({"id": rid, "name": r["name"], "created": r.get("created", 0), "token": r["token"],
                    "folder": f"Phone: Sanad/inbox/{r['folder']}" if on_phone else str(INBOX_DIR / r["folder"]),
                    "where": "phone" if on_phone else "pc", "offline": on_phone and not phone_ok,
                    "manage": bool(r.get("manage")), "pin": r.get("pin", ""),
                    "auth": pin_auth(r["token"], r.get("pin", "")),
                    "url": f"{public_base(public_ip, port)}/u/{r['token']}" if public_ip else "",
                    "open": bool(r.get("open", True)), "expires": exp, "expired": bool(exp and time.time() > exp),
                    "max_bytes": r.get("max_bytes", 0), "received": r.get("bytes", 0), "count": r.get("files", 0),
                    "last": r.get("last", 0), "uploading": _parts_size(rid) > 0,
                    "waiting": len(_staged(rid)) if on_phone else 0})
    return out


# ---------------------------------------------------------------- trash (like Immich: deleted things wait N days)
TRASH_DIR = DRIVE_TRASH_DIR     # <id>/<name>: PC items in the trash
TRASH_FILE = DRIVE_TRASH_FILE
PH_TRASH = ".trash"                      # the phone's Sanad/.trash/<id>/<name> (hidden: never listed)
TRASH_DAYS = 30                          # routes_net sets it from settings drive.trash_days; 0 = no trash
# drive_trash.json {id: {what: "drive" | "req" | "share", name, where: "pc" | "phone", dir, size, count, deleted, by,
#   path (drive: link key; req: path in the shared folder), link (drive: its drive_links.json record),
#   rid + req_name (req, share), req (share: the whole drive_requests.json record)}}


def _tload():
    try:
        return json.loads(TRASH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _tsave(t):
    tmp = TRASH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, TRASH_FILE)


def _trash_put(entry, pc_src: Path = None, phone_rel: str = None) -> str:
    """Move a PC path or a phone path (relative to Sanad/) into the trash and remember where it came from."""
    tid = secrets.token_hex(6)
    if pc_src is not None:
        dest = TRASH_DIR / tid / pc_src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(pc_src), str(dest))
        except Exception:
            _rmdirs(dest.parent, TRASH_DIR)
            raise
        entry["name"] = pc_src.name
    else:
        phonestore.move(phone_rel, f"{PH_TRASH}/{tid}/{entry['name']}")
    entry["deleted"] = int(time.time())
    with _lock:
        t = _tload()
        t[tid] = entry
        _tsave(t)
    return tid


def trash_listing():
    days = TRASH_DAYS or 30
    out = []
    for tid, e in sorted(_tload().items(), key=lambda kv: kv[1].get("deleted", 0), reverse=True):
        where = e.get("req_name") if e.get("what") in ("req", "share") else ""
        out.append({"id": tid, "what": e.get("what"), "name": e.get("name", ""), "where": e.get("where", "pc"),
                    "dir": bool(e.get("dir")), "size": e.get("size", 0), "count": e.get("count", 0),
                    "path": e.get("path", "") if e.get("what") == "req" else "", "folder": where or "",
                    "deleted": e.get("deleted", 0), "by": e.get("by", "admin"),
                    "purge_at": e.get("deleted", 0) + days * 86400,
                    "had_link": bool(e.get("link")) or e.get("what") == "share"})
    return out


def trash_of(rid):
    """What was deleted inside one shared folder (its page can put it back)."""
    t = _tload()
    return [x for x in trash_listing() if x["what"] == "req" and t.get(x["id"], {}).get("rid") == rid]


def _free_name(taken, name):
    stem, ext = os.path.splitext(name)
    final, i = name, 2
    while final.lower() in taken:
        final = f"{stem} ({i}){ext}"
        i += 1
    return final


def trash_restore(tid, rid=None):
    """Put it back where it was (renamed if that name is taken now). rid: only if it came from this shared folder.
    Returns a sentence for the user. KeyError if it's not in the trash; ValueError if it can't go back."""
    with _lock:
        e = _tload().get(tid)
    if not e or (rid is not None and (e.get("what") != "req" or e.get("rid") != rid)):
        raise KeyError(tid)
    what, name, phone = e.get("what"), e["name"], e.get("where") == "phone"
    src_rel = f"{PH_TRASH}/{tid}/{name}"
    src_pc = TRASH_DIR / tid / name
    if phone and not phonestore.available():
        raise PhoneError("The phone isn't connected; it's in the phone's trash.")
    if not phone and not src_pc.exists():
        raise ValueError("Its files are gone from the trash folder.")
    if what == "drive":
        if phone:
            final = _free_name({f["name"].lower() for f in phonestore.listdir("drive", 0)}, name)
            phonestore.move(src_rel, "drive/" + final)
            key = PHONE + final
        else:
            dest = unique_path(name)
            shutil.move(str(src_pc), str(dest))
            key = dest.name
        with _lock:
            links = _load()
            if e.get("link") and key not in links:
                links[key] = e["link"]           # the same token: the link that was sent works again
                _save(links)
        text = f"{key[len(PHONE):] if phone else key} is back in Files with links" + (" with the same link." if e.get("link") else ".")
    elif what == "req":
        with _lock:
            reqs = _rload()
        r = reqs.get(e.get("rid"))
        if not r:
            raise ValueError("Its shared folder was deleted. Restore the shared folder first.")
        if phone != (r.get("to") == "phone"):
            raise ValueError("Its shared folder moved.")
        sub = e.get("path", "").rpartition("/")[0]
        if phone:
            folders, files = phonestore.scan(_join(_proot(r), sub), 0)
            final = _free_name({f["name"].lower() for f in folders + files}, name)
            phonestore.move(src_rel, _join(_proot(r), sub, final))
        else:
            d = INBOX_DIR / r["folder"] / sub if sub else INBOX_DIR / r["folder"]
            d.mkdir(parents=True, exist_ok=True)
            final = _free_name({x.name.lower() for x in d.iterdir()}, name)
            shutil.move(str(src_pc), str(d / final))
        _colors_put(e["rid"], _join(sub, final), e.get("colors"))
        _recount(e["rid"])
        text = f"{_join(sub, final)} is back in “{r['name']}”."
    elif what == "share":
        r = dict(e["req"])
        with _lock:
            reqs = _rload()
            used = {x.get("folder") for x in reqs.values()}
            folder, i = r["folder"], 2
            while folder in used or (INBOX_DIR / folder).exists():
                folder = f"{r['folder']} ({i})"
                i += 1
            if phone:
                phonestore.move(src_rel, f"inbox/{folder}")
            else:
                INBOX_DIR.mkdir(exist_ok=True)
                shutil.move(str(src_pc), str(INBOX_DIR / folder))
            r["folder"] = folder
            new_rid = e["rid"] if e["rid"] not in reqs else secrets.token_hex(4)
            reqs[new_rid] = r                    # same token: the link that was sent works again
            _rsave(reqs)
        _recount(new_rid)
        text = f"The shared folder “{r['name']}” is back, with the same link."
    else:
        raise ValueError("Unknown trash item.")
    _trash_drop(tid)
    log.info("trash: restored %s (%s)", name, what)
    return text


def _trash_drop(tid):
    with _lock:
        t = _tload()
        if t.pop(tid, None) is not None:
            _tsave(t)
    shutil.rmtree(TRASH_DIR / tid, ignore_errors=True)


def trash_purge(tid):
    """Delete for good."""
    with _lock:
        e = _tload().get(tid)
    if not e:
        raise KeyError(tid)
    if e.get("where") == "phone":
        if not phonestore.available():
            raise PhoneError("The phone isn't connected; try again when it is.")
        phonestore.rmtree(f"{PH_TRASH}/{tid}")
    else:
        p = TRASH_DIR / tid
        if p.exists():
            shutil.rmtree(p)
    _trash_drop(tid)
    log.info("trash: %s deleted for good", e.get("name"))


def trash_empty(only_old=False):
    """Delete everything in the trash (only_old: what's been there longer than TRASH_DAYS). Phone items wait while
    the phone is away. Returns how many went."""
    days = TRASH_DAYS or 30
    n = 0
    for tid, e in list(_tload().items()):
        if only_old and time.time() - e.get("deleted", 0) < days * 86400:
            continue
        try:
            trash_purge(tid)
            n += 1
        except (PhoneError, OSError) as ex:
            log.info("trash: kept %s for now: %s", e.get("name"), ex)
    if only_old and TRASH_DIR.exists():         # folders left by a crash between the move and the record
        known = set(_tload())
        for d in TRASH_DIR.iterdir():
            try:
                if d.name not in known and time.time() - d.stat().st_mtime > 86400:
                    shutil.rmtree(d)
            except OSError:
                pass
    return n


# ---------------------------------------------------------------- photos, thumbnails, same files
def _req_all(rid, r):
    """Every file in a shared folder (sub-folders too): [{path, name, size, mtime, local (Path) or rel (phone)}]."""
    out = []
    if r.get("to") == "phone":
        for f in phonestore.walk(_proot(r)):
            out.append(dict(f, local=None, rel=_join(_proot(r), f["path"])))
        for p, sub in _staged(rid):              # received, still waiting for the phone
            try:
                st = p.stat()
            except OSError:
                continue
            out.append({"path": _join(sub, p.name), "name": p.name, "size": st.st_size, "mtime": int(st.st_mtime),
                        "local": p, "rel": None, "busy": True})
        return out
    root = INBOX_DIR / r["folder"]
    for dirpath, dirs, files in os.walk(root) if root.exists() else []:
        dirs[:] = [d for d in dirs if _visible(Path(d))]
        for fn in files:
            p = Path(dirpath) / fn
            if not _visible(p):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            out.append({"path": p.relative_to(root).as_posix(), "name": fn, "size": st.st_size,
                        "mtime": int(st.st_mtime), "local": p, "rel": None})
    return out


def _file_chunks(p: Path):
    with open(p, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                return
            yield b


def req_zip(rid, r, sub=""):
    """(archive name, zipstream entries) for a shared folder or one of its sub-folders. KeyError if it has no files."""
    sub = clean_sub(sub)
    pre = sub + "/" if sub else ""
    top = sub.rsplit("/", 1)[-1] if sub else (safe_name(r.get("name", "")) or "Sanad")
    entries = []
    for f in sorted(_req_all(rid, r), key=lambda f: f["path"].lower()):
        if pre and not f["path"].startswith(pre):
            continue
        if f.get("local") is not None:
            read = (lambda p=f["local"]: _file_chunks(p))
        else:
            read = (lambda rel=f["rel"], n=f["size"]: phonestore.stream(rel, 0, n))
        entries.append((top + "/" + f["path"][len(pre):], f["size"], f["mtime"], read))
    if not entries:
        raise KeyError(sub)
    return top + ".zip", entries


def _src_id(f):
    return str(f["local"]) if f.get("local") is not None else "phone:" + f["rel"]


_filling: set = set()


def _fill_taken(rid, items):
    """Read the dates taken that weren't known yet (background: a phone folder can take a while)."""
    try:
        for f in items:
            media.taken(_src_id(f), f["name"], f["size"], f["mtime"], local=f.get("local"), rel=f.get("rel"),
                        read=(lambda n, rel=f.get("rel"): phonestore.read(rel, 0, n)) if f.get("rel") else None)
        media.flush()
    except Exception as e:
        log.info("photos: dates taken: %r", e)
    finally:
        _filling.discard(rid)


def req_media(rid, r, budget=2.0):
    """The pictures and videos in a shared folder, newest taken first: ([{path, name, size, mtime, taken, kind}],
    pending). pending = some dates aren't read yet (shown by file date for now; ask again in a few seconds)."""
    items, todo, t_end = [], [], time.time() + budget
    for f in _req_all(rid, r):
        k = media.kind(f["name"])
        if not k or f.get("busy"):
            continue
        t, known = media.cached_taken(_src_id(f), f["size"], f["mtime"])
        if not known:
            if time.time() < t_end:
                t = media.taken(_src_id(f), f["name"], f["size"], f["mtime"], local=f.get("local"), rel=f.get("rel"),
                                read=(lambda n, rel=f.get("rel"): phonestore.read(rel, 0, n)) if f.get("rel") else None)
            else:
                todo.append(f)
        items.append({"path": f["path"], "name": f["name"], "size": f["size"], "mtime": f["mtime"], "taken": t, "kind": k})
    media.flush()
    if todo and rid not in _filling:
        _filling.add(rid)
        threading.Thread(target=_fill_taken, args=(rid, todo), name="drive-dates", daemon=True).start()
    items.sort(key=lambda x: (x["taken"], x["mtime"]), reverse=True)
    return items, bool(todo)


def req_thumb(rid, r, path, big=False):
    """Thumbnail (Path) of a file in a shared folder, or None. KeyError if there's no such file.
    big: a JPEG of a picture for the viewer (HEIC / TIFF that the browser can't show) instead."""
    path = clean_sub(path)
    sub, _, name = path.rpartition("/")
    make = media.big if big else media.thumb
    if r.get("to") == "phone":
        rel = _join(_proot(r), path)
        hit = next((f for f in phonestore.listdir(_join(_proot(r), sub)) if f["name"] == name), None)
        if not hit:
            raise KeyError(path)
        return make("phone:" + rel, name, hit["size"], hit["mtime"], rel=rel)
    p = req_target(rid, r, path)
    st = p.stat()
    return make(str(p), p.name, st.st_size, int(st.st_mtime), local=p)


def item_thumb(item):
    """Thumbnail of a Drive item (Path or PhoneItem), or None."""
    if isinstance(item, PhoneItem):
        hit = next((f for f in phonestore.listdir("drive") if f["name"] == item.name), None)
        return media.thumb("phone:" + item.rel, item.name, hit["size"], hit["mtime"], rel=item.rel) if hit else None
    if item.is_dir():
        return None
    st = item.stat()
    return media.thumb(str(item), item.name, st.st_size, int(st.st_mtime), local=item)


def _phone_sha(rel, size):
    return media.hash_get("phone:" + rel, size, "sha")


def req_same(rid, r, size, sha=None, quick=None, skip=None, limit=20):
    """Path (in the shared folder) of a file identical to an upload, else ''. sha: the whole upload's sha256
    (sure); quick: the page's quick hash (first + last MB, for "don't send it again"). Only files of the same
    size are looked at; phone files by the hashes noted when they arrived (quick ones read from the phone)."""
    looked = 0
    for f in _req_all(rid, r):
        if f["size"] != size or (skip is not None and f.get("local") == skip):
            continue
        looked += 1
        if looked > limit:
            break
        try:
            if f.get("local") is not None:
                if sha and media.sha256_file(f["local"]) == sha or quick and media.quick_file(f["local"]) == quick:
                    return f["path"]
            elif sha:
                if _phone_sha(f["rel"], size) == sha:
                    return f["path"]
            elif quick:
                q = media.hash_get("phone:" + f["rel"], size, "quick")
                if not q:
                    q = media.quick_stream(size, lambda s, n, rel=f["rel"]: phonestore.read(rel, s, n))
                    media.hash_put("phone:" + f["rel"], size, quick=q)
                if q == quick:
                    return f["path"]
        except (OSError, PhoneError) as e:
            log.info("same-file check %s: %r", f["path"], e)
    return ""


def req_dup_of_part(rid, part: Path):
    """A finished upload that is already in its shared folder: the path of the copy there, else ''."""
    r = _rget(_rload(), rid)
    size = part.stat().st_size
    if not size or not any(f["size"] == size for f in _req_all(rid, r)):
        return ""
    return req_same(rid, r, size, sha=media.sha256_file(part))


def drive_same(p: Path):
    """Name of another file in the Drive folder (this PC) with the same content as p, else ''."""
    size = p.stat().st_size
    for x in DRIVE_DIR.iterdir():
        try:
            if x != p and x.is_file() and _visible(x) and x.stat().st_size == size and \
                    media.sha256_file(x) == media.sha256_file(p):
                return x.name
        except OSError:
            pass
    return ""


def phone_raw(request, rel):
    """A phone file over HTTP with Range, for ffmpeg / ffprobe on this PC (hub route /api/admin/drive/raw)."""
    from starlette.responses import Response, StreamingResponse
    st = phonestore.stat(rel)
    if not st:
        return Response(status_code=404)
    size = st[0]
    start, end, status = 0, size - 1, 200
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").replace(" ", ""))
    if m and (m[1] or m[2]):
        start, end = (int(m[1]), int(m[2]) if m[2] else size - 1) if m[1] else (max(0, size - int(m[2])), size - 1)
        end = min(end, size - 1)
        if start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206
    h = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "no-store"}
    if status == 206:
        h["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD" or size == 0:
        return Response(status_code=status, headers=h)
    return StreamingResponse(phonestore.stream(rel, start, end - start + 1), status_code=status, headers=h,
                             media_type="application/octet-stream")


# ---------------------------------------------------------------- public server
def build_app():
    from starlette.applications import Starlette
    from starlette.responses import FileResponse, HTMLResponse, Response
    from starlette.routing import Route

    page = ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Sanad</title><link rel="stylesheet" href="/theme.css"><style>'
            ':root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;'
            'background:var(--s-bg);color:var(--s-text);font:16px/1.5 var(--t-font);text-align:center;padding:16px}'
            'main{width:100%%;max-width:400px;padding:24px;background:var(--s-card);border:1px solid var(--s-line);'
            'border-radius:var(--t-r-card,16px)}h1{font-size:20px;margin:0 0 8px}p{color:var(--s-muted);margin:0}'
            '</style><main>%s</main></html>')
    headers = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}

    async def nothing(request):
        return HTMLResponse(page % "<h1>Link not found</h1><p>Check the link or ask the sender for a new one.</p>",
                            status_code=404, headers=headers)

    # ---- passwords: a link with "pin" asks for it once, then a cookie scoped to the link lets the browser in
    import html as html_mod
    from urllib.parse import parse_qs
    pin_headers = dict(headers, **{"Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                                   "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                                   "X-Content-Type-Options": "nosniff"})
    pin_tpl = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
               '<meta name="robots" content="noindex"><title>%(title)s</title><link rel="stylesheet" href="/theme.css"><style>'
               ':root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;'
               'background:var(--s-bg);color:var(--s-text);font:16px/1.5 var(--t-font);padding:16px}'
               'form{width:100%%;max-width:360px;background:var(--s-card);border:1px solid var(--s-line);border-radius:20px;padding:28px 22px;text-align:center}'
               '.ic{width:52px;height:52px;margin:0 auto 12px;border-radius:50%%;background:var(--s-raised);display:grid;place-items:center}'
               'svg{width:26px;height:26px;fill:none;stroke:var(--s-accent);stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}'
               'h1{font-size:20px;margin:0 0 4px;font-weight:500;letter-spacing:-.02em;overflow-wrap:anywhere}p{margin:0 0 18px;color:var(--s-muted);font-size:14px}'
               'input{width:100%%;font:inherit;font-size:20px;letter-spacing:.15em;text-align:center;padding:12px;border-radius:8px;'
               'border:1px solid var(--s-line-strong);background:var(--s-bg);color:var(--s-text);min-height:48px}'
               ':focus{outline:2px solid var(--s-accent);outline-offset:2px}'
               'button{width:100%%;margin-top:12px;font:inherit;font-weight:500;padding:12px;border:0;border-radius:8px;'
               'background:var(--s-accent);color:var(--s-on-accent);cursor:pointer;min-height:48px}'
               'button:hover{filter:brightness(1.08)}button:active{transform:translateY(1px) scale(.985)}'
               '.err{color:var(--s-bad);font-size:14px;margin:0 0 12px}.ar{direction:rtl;unicode-bidi:isolate}</style></head><body>'
               '<form method="post" autocomplete="off"><div class="ic"><svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="10" rx="2"/>'
               '<path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg></div><h1 dir="auto">%(title)s</h1>'
               '<p>This link needs a password.<br><span class="ar" lang="ar">هالرابط يبي له رقم سري.</span></p>%(msg)s'
               '<input type="password" name="pin" maxlength="%(max)d" autofocus required %(mode)s aria-label="Password"%(error_attr)s>'
               '<button type="submit">Open · افتح</button></form></body></html>')

    def client_ip(request):
        return request.client.host if request.client else "?"

    def pin_ok(request, token, pin):
        if not pin:
            return True
        want = pin_auth(token, pin)
        got = request.cookies.get(pin_cookie(token), "") or request.query_params.get("a", "")
        return bool(got) and hmac.compare_digest(got, want)

    def pin_form(title, pin, msg="", status=401):
        mode = 'inputmode="numeric"' if pin.isdigit() else ""
        return HTMLResponse(pin_tpl % {"title": html_mod.escape(title or "Sanad"), "max": PIN_MAX_LEN, "mode": mode,
                                       "msg": f'<div class="err" id="pin-error" role="alert">{msg}</div>' if msg else "",
                                       "error_attr": ' aria-invalid="true" aria-describedby="pin-error"' if msg else ""},
                            status_code=status, headers=pin_headers)

    def with_cookie(res, token, pin, prefix):
        res.set_cookie(pin_cookie(token), pin_auth(token, pin), max_age=30 * 86400, path=f"/{prefix}/{token}",
                       httponly=True, samesite="lax")
        return res

    async def pin_gate(request, token, pin, title, prefix):
        """None = go on. Else the password page, or (right password just typed) a redirect that sets the cookie."""
        if pin_ok(request, token, pin):
            return None
        if request.method != "POST":
            return pin_form(title, pin)
        ip = client_ip(request)
        if pin_blocked(token, ip):
            log.warning("drive: password attempts blocked for %s on %s %s", ip, prefix, title)
            return pin_form(title, pin, "Too many wrong tries. Wait a while and try again.<br>"
                                        '<span class="ar">دخلت الرقم غلط واجد. انتظر شوي وجرب بعدين.</span>', 429)
        body = await request.body()
        got = (parse_qs(body[:2048].decode("utf-8", "replace")).get("pin") or [""])[0].strip()
        if not hmac.compare_digest(got.encode(), pin.encode()):
            pin_failed(token, ip)
            log.info("drive: wrong password from %s for %s %s", ip, prefix, title)
            return pin_form(title, pin, 'Wrong password.<br><span class="ar">الرقم السري غلط.</span>')
        log.info("drive: %s opened %s %s with its password", ip, prefix, title)
        return with_cookie(Response(status_code=303, headers=dict(headers, Location=request.url.path)), token, pin, prefix)

    async def download(request):
        import asyncio
        found = await asyncio.to_thread(lookup, request.path_params["token"])
        if not found:
            return HTMLResponse(page % "This link has expired or the file was removed.<br>"
                                       "<span dir=\"rtl\">الرابط انتهى أو الملف انحذف.</span>",
                                status_code=404, headers=headers)
        p, _info, key = found
        gate = await pin_gate(request, request.path_params["token"], _info.get("pin", ""), p.name, "d")
        if gate:
            return gate
        if request.method == "POST":
            return Response(status_code=303, headers=dict(headers, Location=request.url.path))
        if request.query_params.get("t") == "1":                # thumbnail (pictures, videos), not counted
            return await thumb_reply(item_thumb, p)
        preview = request.query_params.get("p") == "1"
        if isinstance(p, PhoneItem):
            return await serve(request, p, None if preview else key)
        if p.is_dir():
            path, fname = await asyncio.to_thread(zip_for, p), p.name + ".zip"
        else:
            path, fname = p, p.name
        rng = request.headers.get("range", "")
        if request.method == "GET" and not preview and (not rng or rng.replace(" ", "").startswith("bytes=0-")):
            await asyncio.to_thread(count_download, p.name)
            log.info("download %s by %s", p.name, request.client.host if request.client else "?")
        if p.is_dir():
            return FileResponse(path, filename=fname, headers=headers, content_disposition_type="attachment")
        return await serve(request, p, None)

    async def phone_download(request, item, key, inline=False):
        """Stream a card file through adb, with Range support (resume / video seeking)."""
        from email.utils import formatdate
        from urllib.parse import quote
        import mimetypes
        from starlette.responses import StreamingResponse
        st = await asyncio.to_thread(phonestore.stat, item.rel)
        if not st and await asyncio.to_thread(phonestore.available, True):   # phone is there, the file isn't
            return HTMLResponse(page % "This link has expired or the file was removed.<br>"
                                       "<span dir=\"rtl\">الرابط انتهى أو الملف انحذف.</span>",
                                status_code=404, headers=headers)
        if not st:
            return HTMLResponse(page % "The file isn't reachable right now (it's kept on a phone that is offline). "
                                       "Try again later.<br><span dir=\"rtl\">الملف مو متاح الحين، جرب بعدين.</span>",
                                status_code=503, headers=headers)
        size, mtime = st
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").replace(" ", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), int(m[2]) if m[2] else size - 1
            else:
                start, end = max(0, size - int(m[2])), size - 1
            end = min(end, size - 1)
            if start > end:
                return Response(status_code=416, headers=dict(headers, **{"Content-Range": f"bytes */{size}"}))
            status = 206
        if request.method == "GET" and start == 0 and key:
            await asyncio.to_thread(count_download, key)
            log.info("download %s (phone) by %s", item.name, request.client.host if request.client else "?")
        q = quote(item.name)
        kind = "inline" if inline else "attachment"
        disp = f"{kind}; filename*=utf-8''{q}" if q != item.name else f'{kind}; filename="{item.name}"'
        h = dict(headers, **{"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": disp, "Last-Modified": formatdate(mtime, usegmt=True)})
        if status == 206:
            h["Content-Range"] = f"bytes {start}-{end}/{size}"
        mt = mimetypes.guess_type(item.name)[0] or "application/octet-stream"
        if request.method == "HEAD" or size == 0:
            return Response(status_code=status, headers=h, media_type=mt)
        return StreamingResponse(phonestore.stream(item.rel, start, end - start + 1), status_code=status,
                                 headers=h, media_type=mt)

    async def serve(request, t, key):
        """Download (attachment). ?inline=1 shows a PDF in the page's viewer instead (only PDFs: anything that
        could run script in our origin stays an attachment; images/video/audio/text previews don't need it)."""
        inline = request.query_params.get("inline") == "1" and t.name.lower().endswith(".pdf")
        if isinstance(t, PhoneItem):
            return await phone_download(request, t, key, inline)
        return FileResponse(t, filename=t.name, headers=dict(headers, **{"X-Content-Type-Options": "nosniff"}),
                            content_disposition_type="inline" if inline else "attachment")

    async def robots(request):
        return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")

    # the shared look (web/theme.css + its local fonts) for the upload and password pages: a fixed list of files,
    # nothing else of web/ is reachable from here
    theme_files = {"theme.css": "text/css; charset=utf-8", "fonts/reddit-sans-latin.woff2": "font/woff2",
                   "fonts/reddit-sans-latin-ext.woff2": "font/woff2", "fonts/jetbrains-mono-latin.woff2": "font/woff2",
                   "fonts/baloo-bhaijaan-2-latin-700.woff2": "font/woff2",     # the Cloud identity (2026-12-03)
                   "fonts/ibm-plex-sans-arabic-400.woff2": "font/woff2", "fonts/ibm-plex-sans-arabic-600.woff2": "font/woff2",
                   # the cloud mark on the shared-folder page (tab icon + the logo tile), drawn by brand.py
                   "brand/icon-32.png": "image/png", "brand/icon-64.png": "image/png", "brand/icon-180.png": "image/png"}

    async def theme_file(request):
        rel = request.url.path.lstrip("/")
        kind = theme_files.get(rel)
        fn = APP_DIR / "web" / rel
        if not kind or not fn.is_file():
            return await nothing(request)
        cache = "public, max-age=2592000" if rel.startswith(("fonts/", "brand/")) else "no-cache"
        return FileResponse(fn, media_type=kind, headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    thumb_headers = dict(headers, **{"Cache-Control": "private, max-age=604800", "X-Content-Type-Options": "nosniff"})

    async def thumb_reply(fn, *args):
        """A small JPEG (made now if needed), or 404 so the page shows its plain file tile."""
        try:
            t = await asyncio.to_thread(fn, *args)
        except (KeyError, ValueError):
            t = None
        except PhoneError:
            return Response(status_code=503, headers=headers)
        if not t:
            return Response(status_code=404, headers=headers)
        return FileResponse(t, media_type="image/jpeg", headers=thumb_headers)

    # ---- upload requests: /u/<token> page, /u/<token>/put chunks
    import asyncio
    from starlette.requests import ClientDisconnect
    from starlette.responses import JSONResponse

    gone = ("This upload link is closed or has expired.<br>"
            "<span dir=\"rtl\">رابط الرفع مقفل أو انتهى.</span>")
    up_headers = dict(headers, **{"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                                  "style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; img-src 'self' data: blob:; media-src 'self'; "
                                  "frame-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
                                  "X-Content-Type-Options": "nosniff"})
    busy = set()                       # upload ids being written right now

    def err(code, status, **kw):
        return JSONResponse(dict(ok=False, err=code, **kw), status_code=status, headers=headers)

    async def upload_page(request):
        found = await asyncio.to_thread(req_lookup, request.path_params["token"], True)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        token = request.path_params["token"]
        gate = await pin_gate(request, token, r.get("pin", ""), r["name"], "u")
        if gate:
            return gate
        if request.method == "POST" or (r.get("pin") and request.query_params.get("a")):
            # a re-post, or /admin's "Open" (?a=): set the cookie and land on the clean URL
            res = Response(status_code=303, headers=dict(headers, Location=request.url.path))
            return with_cookie(res, token, r["pin"], "u") if r.get("pin") else res
        live = req_live(r)
        left = await asyncio.to_thread(req_left, rid, r) if live else 0
        disk = await asyncio.to_thread(disk_left, r) if live else 0
        cfg = {"title": r["name"], "left": disk if left < 0 else min(left, disk), "chunk": 8 * 1024 * 1024,
               "manage": bool(r.get("manage")), "open": live, "limited": left >= 0}
        html_text = (APP_DIR / "web" / "drive_upload.html").read_text(encoding="utf-8")
        html_text = html_text.replace("/*CFG*/null", json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/"))
        return HTMLResponse(html_text, headers=up_headers)

    async def manage_lookup(request, closed_ok=True):
        found = await asyncio.to_thread(req_lookup, request.path_params["token"], closed_ok)
        if not found or not found[1].get("manage"):
            return None
        if not pin_ok(request, request.path_params["token"], found[1].get("pin", "")):
            return "pin"
        return found

    async def space_left(rid, r):
        if not req_live(r):
            return -1
        left = await asyncio.to_thread(req_left, rid, r)
        disk = await asyncio.to_thread(disk_left, r)
        return disk if left < 0 else min(left, disk)

    async def upload_files(request):
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        try:
            sub = clean_sub(request.query_params.get("path", ""))
            folders, files = await asyncio.to_thread(req_list, rid, r, sub)
        except (KeyError, ValueError):
            return err("nofolder", 404)
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "path": sub, "folders": folders, "files": files, "open": req_live(r),
                             "left": await space_left(rid, r)}, headers=headers)

    async def upload_get(request):
        found = await manage_lookup(request)
        if found == "pin":
            return HTMLResponse(page % "This link needs its password: open the link first.<br>"
                                       '<span dir="rtl">هالرابط يبي له رقم سري، افتح الرابط أول.</span>',
                                status_code=401, headers=headers)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        try:
            t = await asyncio.to_thread(req_target, rid, r, request.path_params["name"])
        except (KeyError, ValueError):
            return HTMLResponse(page % "This file was deleted.<br><span dir=\"rtl\">الملف انحذف.</span>",
                                status_code=404, headers=headers)
        except PhoneError:
            return HTMLResponse(page % "The file isn't reachable right now. Try again later.<br>"
                                       "<span dir=\"rtl\">الملف مو متاح الحين، جرب بعدين.</span>", status_code=503, headers=headers)
        return await serve(request, t, None)

    async def upload_mkdir(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)          # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        q = request.query_params
        try:
            name = await asyncio.to_thread(req_mkdir, rid, q.get("path", ""), q.get("name", ""))
        except (KeyError, ValueError):
            return err("bad", 400)
        except PhoneError:
            return err("offline", 503)
        except OSError as e:
            log.warning("inbox mkdir: %r", e)
            return err("server", 500)
        return JSONResponse({"ok": True, "name": name}, headers=headers)

    async def upload_color(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)          # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        q = request.query_params
        try:
            color = await asyncio.to_thread(req_color, found[0], q.get("path", ""), q.get("color", ""))
        except ValueError:
            return err("bad", 400)
        except KeyError:
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "color": color}, headers=headers)

    async def upload_del(request):
        if request.headers.get("x-sanad") != "1":       # a plain cross-site form can't set it
            return err("bad", 400)
        found = await manage_lookup(request, False)      # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        q = request.query_params
        try:
            tid = await asyncio.to_thread(req_remove, rid, q.get("path") or q.get("name", ""))
        except (KeyError, ValueError):
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        r = (await asyncio.to_thread(_rload)).get(rid, r)
        return JSONResponse({"ok": True, "left": await space_left(rid, r), "undo": tid}, headers=headers)

    async def upload_zip(request):
        """A folder (or the whole shared folder) as one .zip, made while it downloads (zipstream)."""
        from urllib.parse import quote
        from starlette.responses import StreamingResponse
        found = await manage_lookup(request)
        if found == "pin":
            return HTMLResponse(page % "This link needs its password: open the link first.<br>"
                                       '<span dir="rtl">هالرابط يبي له رقم سري، افتح الرابط أول.</span>',
                                status_code=401, headers=headers)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        try:
            fname, entries = await asyncio.to_thread(req_zip, rid, r, request.query_params.get("path", ""))
        except (KeyError, ValueError):
            return HTMLResponse(page % "This folder is empty or was deleted.<br>"
                                       '<span dir="rtl">المجلد فاضي أو انحذف.</span>', status_code=404, headers=headers)
        except PhoneError:
            return HTMLResponse(page % "The files aren't reachable right now. Try again later.<br>"
                                       "<span dir=\"rtl\">الملفات مو متاحة الحين، جرب بعدين.</span>",
                                status_code=503, headers=headers)
        size = zipstream.total(entries)
        log.info("zip download %s (%d files, %d bytes) by %s", fname, len(entries), size, client_ip(request))
        q = quote(fname)
        h = dict(headers, **{"Content-Length": str(size), "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": f"attachment; filename*=utf-8''{q}" if q != fname
                             else f'attachment; filename="{fname}"'})
        if request.method == "HEAD":
            return Response(headers=h, media_type="application/zip")
        return StreamingResponse(zipstream.stream(entries), headers=h, media_type="application/zip")

    async def upload_thumb(request):
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        return await thumb_reply(req_thumb, found[0], found[1], request.path_params["name"],
                                 request.query_params.get("big") == "1")

    async def upload_photos(request):
        """Every picture and video in the shared folder (sub-folders too), with the day it was taken."""
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        try:
            items, pending = await asyncio.to_thread(req_media, found[0], found[1])
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "items": items, "pending": pending}, headers=headers)

    async def upload_has(request):
        """Before sending: which of these files (size + quick hash) are already in the folder?"""
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await asyncio.to_thread(req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        try:
            body = json.loads((await request.body())[:65536] or b"{}")
            ask = [(int(x["size"]), str(x["q"])) for x in body.get("files", [])[:100]]
        except (ValueError, KeyError, TypeError):
            return err("bad", 400)
        if any(s < 0 or not re.fullmatch(r"[0-9a-f]{64}", q) for s, q in ask):
            return err("bad", 400)

        def check():
            out = []
            for s, q in ask:
                hit = req_same(rid, r, s, quick=q) if s else ""
                out.append(hit if not hit or r.get("manage") else "*")   # upload-only links: no names
            return out
        try:
            have = await asyncio.to_thread(check)
        except PhoneError:
            have = [""] * len(ask)
        return JSONResponse({"ok": True, "have": have}, headers=headers)

    async def upload_trash(request):
        """What was deleted from this shared folder and can still be put back."""
        found = await manage_lookup(request, False)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        items = await asyncio.to_thread(trash_of, found[0])
        return JSONResponse({"ok": True, "items": [{k: x[k] for k in ("id", "name", "path", "dir", "size", "count", "deleted", "purge_at")}
                                                   for x in items]}, headers=headers)

    async def upload_restore(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)      # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        tid = request.query_params.get("id", "")
        if not re.fullmatch(r"[0-9a-f]{12}", tid):
            return err("bad", 400)
        try:
            await asyncio.to_thread(trash_restore, tid, found[0])
        except KeyError:
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        except (ValueError, OSError) as e:
            log.warning("inbox restore: %r", e)
            return err("server", 500)
        r = (await asyncio.to_thread(_rload)).get(found[0], found[1])
        return JSONResponse({"ok": True, "left": await space_left(found[0], r)}, headers=headers)

    async def upload_left(request):
        found = await asyncio.to_thread(req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        left = await asyncio.to_thread(req_left, rid, r)
        disk = await asyncio.to_thread(disk_left, r)
        return JSONResponse({"ok": True, "left": disk if left < 0 else min(left, disk)}, headers=headers)

    async def upload_partial(request):
        """GET: unfinished uploads of this link (the page offers to carry on). POST ?id=: forget one."""
        found = await asyncio.to_thread(req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        if request.method == "POST":
            uid = request.query_params.get("id", "")
            if request.headers.get("x-sanad") != "1" or not re.fullmatch(r"[0-9a-f]{16,40}", uid):
                return err("bad", 400)
            if uid in busy:
                return err("busy", 429)
            part = PARTS_DIR / f"{rid}_{uid}.part"
            part.unlink(missing_ok=True)
            part_meta(part).unlink(missing_ok=True)
            log.info("inbox: %s: an unfinished upload was dropped by the sender", r["name"])
            return JSONResponse({"ok": True}, headers=headers)
        items = [x for x in await asyncio.to_thread(partials, rid) if x["id"] not in busy]
        return JSONResponse({"ok": True, "items": items}, headers=headers)

    async def upload_put(request):
        found = await asyncio.to_thread(req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        q = request.query_params
        uid = q.get("id", "")
        try:
            name = safe_name(q.get("name"))
            sub = clean_sub(q.get("path", "")) if found[1].get("manage") else ""
            offset, total = int(q.get("offset", "")), int(q.get("total", ""))
        except ValueError:
            return err("bad", 400)
        if not re.fullmatch(r"[0-9a-f]{16,40}", uid) or offset < 0 or total < 0 or offset > total:
            return err("bad", 400)
        if uid in busy:
            return err("busy", 429)
        busy.add(uid)            # before any await: two requests with one id must not both get in
        got, buf = 0, bytearray()
        try:
            PARTS_DIR.mkdir(parents=True, exist_ok=True)
            part = PARTS_DIR / f"{rid}_{uid}.part"
            have = part.stat().st_size if part.exists() else 0
            if offset != have:
                return err("offset", 409, have=have)
            claimed = None
            if offset:
                try:
                    claimed = int(json.loads(part_meta(part).read_text(encoding="utf-8"))["total"])
                except (OSError, ValueError, KeyError, TypeError):
                    claimed = None
            if claimed is not None and claimed != total:
                # a resumed upload keeps the size it reserved, so nobody can claim 1 MB and then send 100 GB
                return err("bad", 400, have=have)
            if claimed is None:
                held = await asyncio.to_thread(reserve_part, rid, r, part, name, sub, total)
                if held and held[0] == "quota":
                    log.info("inbox: %s: %s (%d bytes) waits, the link is out of space (%d left)", r["name"], name, total, held[1])
                    return err("quota", 413, left=held[1])
                if held:
                    log.warning("inbox: %s: no disk space for %s (%d bytes)", r["name"], name, total)
                    return err("disk", 507)
            with open(part, "ab") as f:
                try:
                    async for chunk in request.stream():
                        got += len(chunk)
                        if got > CHUNK_MAX or offset + got > total:
                            break
                        buf += chunk
                        if len(buf) >= 1024 * 1024:
                            await asyncio.to_thread(f.write, bytes(buf))
                            buf.clear()
                except ClientDisconnect:
                    pass                 # keep what arrived; the page resumes from there
                if buf and got <= CHUNK_MAX and offset + got <= total:
                    await asyncio.to_thread(f.write, bytes(buf))
            if got > CHUNK_MAX or offset + got > total:
                if offset:
                    with open(part, "r+b") as f:
                        f.truncate(offset)
                else:
                    part.unlink()
                    part_meta(part).unlink(missing_ok=True)
                return err("bad", 400, have=offset)
            have = part.stat().st_size
            if have < total:
                return JSONResponse({"ok": True, "have": have}, headers=headers)
            host = request.client.host if request.client else ""
            try:
                dup = await asyncio.to_thread(req_dup_of_part, rid, part)
            except (OSError, PhoneError) as e:
                log.info("inbox: same-file check: %r", e)
                dup = ""
            if dup and q.get("dup") != "keep":                 # identical file already there: not kept twice
                part.unlink(missing_ok=True)
                part_meta(part).unlink(missing_ok=True)
                log.info("inbox: %s: %s from %s is already there as %s, not kept twice", r["name"], name, host or "?", dup)
                return JSONResponse({"ok": True, "have": have, "done": True, "dup": dup if r.get("manage") else "*",
                                     "name": dup.rpartition("/")[2] if r.get("manage") else name}, headers=headers)
            final = await asyncio.to_thread(req_finish, rid, part, name, host, sub)
            part_meta(part).unlink(missing_ok=True)
            return JSONResponse({"ok": True, "have": have, "done": True, "name": final}, headers=headers)
        except KeyError:
            return err("gone", 404)
        except OSError as e:
            log.warning("inbox upload %s: %r", name, e)
            return err("server", 500)
        finally:
            busy.discard(uid)

    reports: dict = {}                 # ip -> [times]: at most 30 reports an hour from one sender

    async def upload_report(request):
        """The page says why a file couldn't be sent (the browser couldn't read it, retries ran out, ...).
        Those failures never reach /put, so without this the log shows nothing."""
        found = await asyncio.to_thread(req_lookup, request.path_params["token"], True)
        if not found or not pin_ok(request, request.path_params["token"], found[1].get("pin", "")):
            return err("gone", 404)
        ip, now = client_ip(request), time.time()
        recent = [t for t in reports.get(ip, []) if now - t < 3600]
        if len(recent) >= 30:
            return err("busy", 429)
        reports[ip] = recent + [now]
        if len(reports) > 2000:
            reports.clear()
        try:
            body = json.loads((await request.body())[:4096] or b"{}")
        except ValueError:
            return err("bad", 400)

        def clip(v, n):
            return re.sub(r"[\x00-\x1f]", " ", str(v if v is not None else ""))[:n]
        log.warning("inbox: %s: %s couldn't send %s (%s bytes): %s | %s", found[1]["name"], ip, clip(body.get("name"), 200),
                    clip(body.get("size"), 20), clip(body.get("why"), 300), clip(request.headers.get("user-agent"), 160))
        return JSONResponse({"ok": True}, headers=headers)

    return Starlette(routes=[Route("/d/{token}", download, methods=["GET", "HEAD", "POST"]),
                             Route("/d/{token}/{name:path}", download, methods=["GET", "HEAD", "POST"]),
                             Route("/u/{token}", upload_page, methods=["GET", "HEAD", "POST"]),
                             Route("/u/{token}/report", upload_report, methods=["POST"]),
                             Route("/u/{token}/put", upload_put, methods=["POST"]),
                             Route("/u/{token}/left", upload_left, methods=["GET"]),
                             Route("/u/{token}/partial", upload_partial, methods=["GET", "POST"]),
                             Route("/u/{token}/files", upload_files, methods=["GET"]),
                             Route("/u/{token}/f/{name:path}", upload_get, methods=["GET", "HEAD"]),
                             Route("/u/{token}/del", upload_del, methods=["POST"]),
                             Route("/u/{token}/mkdir", upload_mkdir, methods=["POST"]),
                             Route("/u/{token}/color", upload_color, methods=["POST"]),
                             Route("/u/{token}/t/{name:path}", upload_thumb, methods=["GET"]),
                             Route("/u/{token}/zip", upload_zip, methods=["GET", "HEAD"]),
                             Route("/u/{token}/photos", upload_photos, methods=["GET"]),
                             Route("/u/{token}/has", upload_has, methods=["POST"]),
                             Route("/u/{token}/trash", upload_trash, methods=["GET"]),
                             Route("/u/{token}/restore", upload_restore, methods=["POST"]),
                             Route("/robots.txt", robots),
                             Route("/theme.css", theme_file, methods=["GET", "HEAD"]),
                             Route("/fonts/{name}", theme_file, methods=["GET", "HEAD"]),
                             Route("/brand/{name}", theme_file, methods=["GET", "HEAD"]),
                             Route("/{rest:path}", nothing, methods=["GET", "HEAD", "POST"])])


def quiet_resets(loop, context) -> None:
    """Windows Proactor logs a full traceback when a client drops its socket first (phone page reload, hook curl
    timing out, a visitor closing a download): `_call_connection_lost` -> ConnectionResetError 10054. Harmless, so
    skip it; log everything else. Set on the hub's loop (server.lifespan) and on each Drive server's own loop:
    hub.log had 450+ of these tracebacks, all from the Drive threads, until 2026-12-04."""
    if isinstance(context.get("exception"), ConnectionResetError) and "_call_connection_lost" in str(context.get("handle", "")):
        return
    loop.default_exception_handler(context)


class ShareServer:
    def __init__(self, https=False):
        self.server = None
        self.thread = None
        self.port = 0
        self.error = ""
        self.https = https                  # serve with sanad/drive_tls/cert.pem + key.pem

    @property
    def running(self):
        return bool(self.server and self.thread and self.thread.is_alive() and self.server.started)

    def start(self, port):
        import uvicorn
        if self.running and self.port == port:
            return
        self.stop()
        self.port, self.error = port, ""
        import tls_ip
        tls = {"ssl_certfile": str(tls_ip.DIR / "cert.pem"), "ssl_keyfile": str(tls_ip.DIR / "key.pem")} if self.https else {}
        cfg = uvicorn.Config(build_app() if self.https else HttpFront(build_app()), host="0.0.0.0", port=port,
                             log_level="warning", access_log=False, server_header=False, proxy_headers=False,
                             timeout_keep_alive=10, **tls)
        self.server = uvicorn.Server(cfg)
        serve = self.server.serve

        async def quiet_serve(sockets=None):     # this thread's own loop: skip the harmless reset tracebacks too
            import asyncio
            asyncio.get_running_loop().set_exception_handler(quiet_resets)
            await serve(sockets=sockets)
        self.server.serve = quiet_serve

        def run():
            try:
                self.server.run()
            except BaseException as e:   # bind failure exits via SystemExit
                self.error = f"Couldn't start on port {port}: {e!r}"
            if not self.server.started and not self.error:
                self.error = f"Port {port} is busy (another program uses it)."
            if self.error:
                log.warning("share server: %s", self.error)

        self.thread = threading.Thread(target=run, name="drive-share", daemon=True)
        self.thread.start()
        for _ in range(40):
            if self.server.started or not self.thread.is_alive():
                break
            time.sleep(0.1)
        if self.server.started:
            log.info("share server listening on 0.0.0.0:%d%s", port, " (HTTPS)" if self.https else "")

    def reload_cert(self):
        """New certificate on disk (renewal): new connections use it, open downloads carry on."""
        import tls_ip
        ctx = self.server and getattr(self.server.config, "ssl", None)
        if ctx:
            ctx.load_cert_chain(str(tls_ip.DIR / "cert.pem"), str(tls_ip.DIR / "key.pem"))
            log.info("share server: HTTPS certificate reloaded")

    def stop(self):
        if self.server:
            self.server.should_exit = True
            if self.thread:
                self.thread.join(timeout=5)
            log.info("share server stopped")
        self.server = None
        self.thread = None


share = ShareServer()
share_tls = ShareServer(https=True)


def link(public_ip, port, token, name):
    return f"{public_base(public_ip, port)}/d/{token}" if public_ip else ""


# HTTPS state, set by routes_net.drive_apply: on = the HTTPS share server runs with a certificate for `ip`
TLS = {"on": False, "ip": "", "until": None, "error": ""}
HTTPS_PORT = 8771             # internal port of the HTTPS share server; the router forwards 443 to it


def public_base(public_ip, port):
    """https://<ip> when HTTPS is on for this IP, else the plain http://<ip>:<port>."""
    if TLS["on"] and public_ip and public_ip == TLS["ip"]:
        return f"https://{public_ip}"
    return f"http://{public_ip}:{port}"


def _private(host):
    import ipaddress
    try:
        a = ipaddress.ip_address(host)
        return a.is_private or a.is_loopback
    except ValueError:
        return False


class HttpFront:
    """The plain-HTTP share port: answers Let's Encrypt's http-01 check (tls_ip.pending, router 80 -> here while a
    check runs) and, once HTTPS is on, sends visitors from outside to the https:// address of the same path (old
    http links keep working). LAN/loopback (the /admin previews) still get the files over plain HTTP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path.startswith("/.well-known/acme-challenge/"):
            import tls_ip
            body = tls_ip.pending.get(path.rsplit("/", 1)[-1], "").encode()
            await send({"type": "http.response.start", "status": 200 if body else 404,
                        "headers": [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode())]})
            return await send({"type": "http.response.body", "body": body})
        client = (scope.get("client") or ("", 0))[0]
        if TLS["on"] and TLS["ip"] and not _private(client):
            qs = scope.get("query_string", b"").decode("latin-1")
            loc = f"https://{TLS['ip']}{path}" + (f"?{qs}" if qs else "")
            await send({"type": "http.response.start", "status": 308,
                        "headers": [(b"location", loc.encode("latin-1", "replace")), (b"content-length", b"0")]})
            return await send({"type": "http.response.body", "body": b""})
        return await self.app(scope, receive, send)


def listing(public_ip, port):
    items, phone_files, links = sync()
    out = []
    for f in phone_files or []:
        key = PHONE + f["name"]
        info = links.get(key, {})
        exp = info.get("expires", 0)
        out.append({"key": key, "name": f["name"], "where": "phone", "vol": f.get("vol", ""), "dir": False, "size": f["size"], "mtime": f["mtime"],
                    "url": link(public_ip, port, info.get("token", ""), f["name"]),
                    "local": f"http://127.0.0.1:{port}/d/{info.get('token', '')}",
                    "downloads": info.get("downloads", 0), "last": info.get("last", 0),
                    "pin": info.get("pin", ""), "auth": pin_auth(info.get("token", ""), info.get("pin", "")),
                    "expires": exp, "expired": bool(exp and time.time() > exp), "moving": key in jobs,
                    "off": bool(info.get("off"))})
    for p in items:
        info = links.get(p.name, {})
        is_dir = p.is_dir()
        try:
            st = p.stat()
            size = _dir_size(p) if is_dir else st.st_size
        except OSError:
            continue
        exp = info.get("expires", 0)
        out.append({"key": p.name, "name": p.name, "where": "pc", "moving": p.name in jobs,
                    "dir": is_dir, "size": size, "mtime": int(st.st_mtime),
                    "url": link(public_ip, port, info.get("token", ""), p.name),
                    "local": f"http://127.0.0.1:{port}/d/{info.get('token', '')}",
                    "downloads": info.get("downloads", 0), "last": info.get("last", 0),
                    "pin": info.get("pin", ""), "auth": pin_auth(info.get("token", ""), info.get("pin", "")),
                    "expires": exp, "expired": bool(exp and time.time() > exp), "off": bool(info.get("off"))})
    try:                                    # the Share shelf's side of each file: who sent it, its shelf id
        import share
        shelf = {i["name"]: i for i in share.items() if i.get("kind") == "file"}
    except Exception:
        shelf = {}
    for f in out:
        s = shelf.get(f["key"])
        f["from"], f["sid"] = (s.get("from", "pc"), s.get("id", "")) if s else ("pc", "")
    out.sort(key=lambda f: f["mtime"], reverse=True)
    return out


# ---------------------------------------------------------------- phone storage: background copies
import queue

_q: "queue.Queue" = queue.Queue()
jobs: dict = {}          # key -> {"what", "name", "size", "state": waiting|copying|failed, "error"}
_worker_thread = None
on_job_done = None       # main sets it: fn(text) for the admin activity feed


def jobs_list():
    return [dict(v, key=k) for k, v in list(jobs.items())]


def _enqueue(key, what, name, size, fn):
    if key in jobs and jobs[key].get("state") != "failed":
        raise ValueError(f"{name} is already being copied.")
    jobs[key] = {"what": what, "name": name, "size": size, "state": "waiting", "error": ""}
    _q.put((key, fn))


def _enqueue_inbox(rid, staged: Path):
    rel = staged.relative_to(STAGE_INBOX / rid).parts           # <hex>/<sub...>/<name>
    sub = "/".join(rel[1:-1])

    def run():
        reqs = _rload()
        if rid not in reqs:                                      # link deleted meanwhile
            staged.unlink(missing_ok=True)
            _rmdirs(staged.parent, STAGE_INBOX)
            return
        r = reqs[rid]
        size = staged.stat().st_size
        try:                                                     # noted for the same-file checks (cheap here, slow on the phone)
            sha, quick = media.sha256_file(staged), media.quick_file(staged)
        except OSError:
            sha = quick = None
        final = phonestore.push(staged, _join(f"inbox/{r['folder']}", sub), staged.name)
        if sha:
            media.hash_put("phone:" + _join(f"inbox/{r['folder']}", sub, final), size, sha=sha, quick=quick)
        staged.unlink()
        _rmdirs(staged.parent, STAGE_INBOX)
        log.info("inbox: %s is on the phone now (%s)", final, r["name"])
        if on_received:
            try:
                on_received(r["name"], final, size)
            except Exception as e:
                log.warning("inbox notify: %r", e)
    _enqueue("stage:" + str(staged), "inbox", staged.name, staged.stat().st_size, run)


def _enqueue_drive_upload(staged: Path, private=False):
    def run():
        final = phonestore.push(staged, "drive", staged.name)
        if private:                         # /admin's one drop zone: private until Get link (like a shelf file)
            try:
                set_private(PHONE + final, True, new_phone=True)
            except (KeyError, OSError) as e:
                log.warning("drive: couldn't make %s private: %r", final, e)
        staged.unlink()
        _rmdirs(staged.parent, STAGE_DRIVE)
        _done(f"{final} is on the phone now.")
    _enqueue("stage:" + str(staged), "upload", staged.name, staged.stat().st_size, run)


def _rmdirs(d: Path, stop: Path):
    while d != stop and d.is_dir():
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def _done(text):
    log.info("drive: %s", text)
    if on_job_done:
        try:
            on_job_done(text)
        except Exception:
            pass


def stage_upload(name) -> Path:
    """Where an admin upload meant for the phone is written first (then queue_staged)."""
    p = STAGE_DRIVE / secrets.token_hex(4) / safe_name(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def queue_staged(p: Path, private=False):
    _enqueue_drive_upload(p, private)


def phone_room():
    """Bytes the card can still take after the files already waiting for it."""
    return phonestore.free() - _dir_size(STAGE_DRIVE) - _dir_size(STAGE_INBOX)


def move(key, to):
    """Queue a Drive item's move between the PC and the phone. The link stays the same."""
    if to == "phone" and not is_phone(key):
        p = item_path(key)
        if p.is_dir():
            raise ValueError("Folders can't go to the phone. Zip it first, then move the .zip.")
        size = p.stat().st_size
        if size > phone_room():
            raise PhoneError("Not enough space on the phone.")

        def run():
            final = phonestore.push(p, "drive", p.name)
            with _lock:
                links = _load()
                info = links.pop(key, None)
                if info:
                    links[PHONE + final] = info
                _save(links)
                p.unlink()
            _done(f"Moved {p.name} to the phone (same link).")
        _enqueue(key, "to_phone", p.name, size, run)
    elif to == "pc" and is_phone(key):
        name = safe_name(key[len(PHONE):])
        st = phonestore.stat("drive/" + name)
        if not st:
            raise KeyError(key)

        def run():
            tmp = DRIVE_DIR / f".pull-{secrets.token_hex(4)}.part"
            try:
                phonestore.pull("drive/" + name, tmp)
                with _lock:
                    dest = unique_path(name)
                    os.replace(tmp, dest)
                    links = _load()
                    info = links.pop(key, None)
                    if info:
                        links[dest.name] = info
                    _save(links)
                    phonestore.remove("drive/" + name)
            finally:
                if tmp.exists():
                    tmp.unlink()
            _done(f"Moved {name} to this PC (same link).")
        _enqueue(key, "to_pc", name, st[0], run)
    else:
        raise ValueError("It's already there.")


def _worker():
    while True:
        key, fn = _q.get()
        job = jobs.get(key)
        if job is None:
            continue
        if key.startswith("stage:") and not Path(key[6:]).exists():     # its link (and file) was deleted
            jobs.pop(key, None)
            continue
        job["state"], job["error"] = "copying", ""
        try:
            fn()
            jobs.pop(key, None)
        except Exception as e:
            err = str(e) or repr(e)
            log.warning("phone copy %s failed: %s", job["name"], err)
            if key.startswith("stage:"):          # a file waiting on the PC: never lose it, try again later
                job.update(state="waiting", error=err)
                threading.Timer(30, _q.put, args=((key, fn),)).start()
            else:
                job.update(state="failed", error=err)
                threading.Timer(120, lambda k=key: jobs.get(k, {}).get("state") == "failed" and jobs.pop(k, None)).start()


def start_worker():
    """Start the copy thread and pick up files still waiting from before a restart."""
    global _worker_thread
    if _worker_thread:
        return
    _worker_thread = threading.Thread(target=_worker, name="drive-phone", daemon=True)
    _worker_thread.start()
    if phonestore.available():
        phonestore.clean_partials("drive")
        for r in _rload().values():
            if r.get("to") == "phone":
                phonestore.clean_partials(f"inbox/{r['folder']}")
    for f in sorted(STAGE_DRIVE.glob("*/*")) if STAGE_DRIVE.exists() else []:
        if f.is_file():
            _enqueue_drive_upload(f)
    for f in sorted(STAGE_INBOX.rglob("*")) if STAGE_INBOX.exists() else []:
        if f.is_file() and len(f.relative_to(STAGE_INBOX).parts) >= 3:
            _enqueue_inbox(f.relative_to(STAGE_INBOX).parts[0], f)
