"""Sanad Drive, Upload requests and shared folders (inbox): drive_requests.json, create/set/delete, listing, mkdir/remove/colors,
chunked resumable uploads (.part files), req_finish, req_listing.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import json
import logging
import os
import secrets
import shutil
import time
from pathlib import Path

from drive import phonestore
from drive.phonestore import PhoneError
from drive import drive as D

log = logging.getLogger("drive")


# ---------------------------------------------------------------- upload requests (inbox)
def _rload():
    try:
        return json.loads(D.REQ_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _rsave(reqs):
    tmp = D.REQ_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, D.REQ_FILE)


def _rget(reqs, rid):
    if rid not in reqs:
        raise KeyError(rid)
    return reqs[rid]


def req_live(r):
    return bool(r.get("open", True)) and not (r.get("expires") and time.time() > r["expires"])


def req_create(name, days=0, max_gb=5, to="pc", manage=True, pin=""):
    name = D.safe_name(name or time.strftime("Upload %Y-%m-%d"))[:80]
    pin = D.clean_pin(pin)
    with D._lock:
        reqs = D._rload()
        D.INBOX_DIR.mkdir(exist_ok=True)
        used = {r.get("folder") for r in reqs.values()}
        folder, i = name, 2
        while folder in used or (D.INBOX_DIR / folder).exists():
            folder = f"{name} ({i})"
            i += 1
        if to != "phone":
            (D.INBOX_DIR / folder).mkdir()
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
        D._rsave(reqs)
        return rid, reqs[rid]


def req_never_expire() -> int:
    """Shared folders never expire (user, 2026-12-07 Files Q&A: "remove the link expired", also the old dates).
    Clears every end date; run at startup. Returns how many changed."""
    with D._lock:
        reqs = D._rload()
        n = 0
        for r in reqs.values():
            if isinstance(r, dict) and r.get("expires"):
                r["expires"] = 0
                n += 1
        if n:
            D._rsave(reqs)
        return n


def req_set(rid, **kw):
    with D._lock:
        reqs = D._rload()
        r = D._rget(reqs, rid)
        if "open" in kw:
            r["open"] = bool(kw["open"])
        if "days" in kw:
            r["expires"] = int(time.time() + float(kw["days"]) * 86400) if kw["days"] else 0
        if "max_gb" in kw:
            r["max_bytes"] = int(float(kw["max_gb"]) * 1024 ** 3) if kw["max_gb"] else 0
        if "manage" in kw:
            r["manage"] = bool(kw["manage"])
        if "pin" in kw:
            pin = D.clean_pin(kw["pin"])
            if pin:
                r["pin"] = pin
            else:
                r.pop("pin", None)
        D._rsave(reqs)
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
        out.append(D.safe_name(x)[:120])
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
    with D._lock:
        reqs = D._rload()
        r = D._rget(reqs, rid)
        reqs.pop(rid)
        D._rsave(reqs)
    if D.PARTS_DIR.exists():
        for part in list(D.PARTS_DIR.glob(f"{rid}_*.part")) + list(D.PARTS_DIR.glob(f"{rid}_*.json")):
            try:
                part.unlink()
            except OSError:
                pass
    if not files:
        return
    shutil.rmtree(D.STAGE_INBOX / rid, ignore_errors=True)
    if D.TRASH_DAYS:                       # the whole folder + the link's record go to the trash: a restore brings both back
        entry = {"what": "share", "name": r["folder"], "dir": True, "rid": rid, "req_name": r["name"], "req": r,
                 "size": r.get("bytes", 0), "count": r.get("files", 0), "by": "admin"}
        try:
            if r.get("to") == "phone":
                entry["where"] = "phone"
                D._trash_put(entry, phone_rel=D._proot(r))
            else:
                d = D.INBOX_DIR / r["folder"]
                if d.exists() and d.parent == D.INBOX_DIR:
                    entry["where"] = "pc"
                    D._trash_put(entry, pc_src=d)
        except KeyError:
            pass                         # nothing was in it
        log.info("inbox: deleted the link %s, its files are in the trash", r["name"])
        return
    if r.get("to") == "phone":
        phonestore.rmtree(D._proot(r))
    else:
        d = D.INBOX_DIR / r["folder"]
        if d.exists() and d.parent == D.INBOX_DIR:
            D.recycle(d)
    log.info("inbox: deleted the link %s and its files", r["name"])


def req_on_phone(rid):
    return D._rget(D._rload(), rid).get("to") == "phone"


def req_folder(rid) -> Path:
    r = D._rget(D._rload(), rid)
    if r.get("to") == "phone":
        raise PhoneError("Those files are on the phone (Sanad/inbox), not on this PC.")
    d = D.INBOX_DIR / r["folder"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def req_lookup(token, closed_ok=False):
    """token -> (id, request) for an open, unexpired request, else None.
    closed_ok: a closed (but unexpired) "manage" request counts too: its sender may still browse and download."""
    if not token or len(token) > 64:
        return None
    with D._lock:
        for rid, r in D._rload().items():
            if secrets.compare_digest(r.get("token", ""), token):
                if D.req_live(r):
                    return rid, r
                expired = r.get("expires") and time.time() > r["expires"]
                return (rid, r) if closed_ok and r.get("manage") and not expired else None
    return None


def _staged(rid):
    """Files received for a phone request still waiting for the phone: [(Path, sub)]."""
    base = D.STAGE_INBOX / rid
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
    sub = D.clean_sub(sub)
    if r.get("to") == "phone":
        folders, files = phonestore.scan(D._join(D._proot(r), sub))
        folders, files = [dict(f) for f in folders], [dict(f, busy=False) for f in files]
        names = {f["name"] for f in folders}
        for f, fsub in D._staged(rid):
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
            if leaf not in {f["name"] for f in phonestore.scan(D._join(D._proot(r), parent), 0)[0]}:
                raise KeyError(sub)
    else:
        d = D.INBOX_DIR / r["folder"] / sub if sub else D.INBOX_DIR / r["folder"]
        if sub and not d.is_dir():
            raise KeyError(sub)
        folders, files = [], []
        for x in d.iterdir() if d.exists() else []:
            if not D._visible(x):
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
        c = colors.get(D._join(sub, f["name"]))
        if c:
            f["color"] = c
    folders.sort(key=lambda f: f["name"].lower())
    files.sort(key=lambda f: f["mtime"], reverse=True)
    return folders, files


def req_target(rid, r, path):
    """A file in a shared folder by its path ('a/b/x.jpg') -> Path (PC) or PhoneItem. KeyError if none."""
    path = D.clean_sub(path)
    if not path:
        raise KeyError(path)
    sub, _, name = path.rpartition("/")
    if r.get("to") == "phone":
        if not any(f["name"] == name for f in phonestore.listdir(D._join(D._proot(r), sub), 0)):
            raise KeyError(name)
        return D.PhoneItem(name, D._join(D._proot(r), path))
    root = D.INBOX_DIR / r["folder"]
    p = root / path
    if not p.is_file() or not D._visible(p) or root not in p.parents:
        raise KeyError(name)
    return p


def _recount(rid):
    """Set the link's bytes/files to what is in its folder now (+ files still waiting for the phone)."""
    with D._lock:
        reqs = D._rload()
        if rid not in reqs:
            return
        r = reqs[rid]
    if r.get("to") == "phone":
        size, count = phonestore.du(D._proot(r))
        for f, _ in D._staged(rid):
            try:
                size, count = size + f.stat().st_size, count + 1
            except OSError:
                pass
    else:
        size = count = 0
        d = D.INBOX_DIR / r["folder"]
        for root, dirs, fs in os.walk(d) if d.exists() else []:
            for f in fs:
                if D._visible(Path(f)):
                    try:
                        size, count = size + os.path.getsize(os.path.join(root, f)), count + 1
                    except OSError:
                        pass
    with D._lock:
        reqs = D._rload()
        if rid in reqs:
            reqs[rid]["bytes"], reqs[rid]["files"] = size, count
            D._rsave(reqs)


def _colors_under(colors, path):
    """{rest: color} of `path` itself ("") and everything below it ("x/y")."""
    return {("" if k == path else k[len(path) + 1:]): v for k, v in colors.items() if k == path or k.startswith(path + "/")}


def req_color(rid, path, color):
    """Colour of a folder inside a shared folder (the public page's "Color"). '' puts back the default.
    KeyError if there's no such folder, ValueError for an unknown colour."""
    path, color = D.clean_sub(path), str(color or "").strip().lower()
    if not path or (color and color not in D.FOLDER_COLORS):
        raise ValueError(color)
    r = D._rget(D._rload(), rid)
    sub, _, name = path.rpartition("/")
    if name not in {f["name"] for f in D.req_list(rid, r, sub)[0]}:
        raise KeyError(path)
    with D._lock:
        reqs = D._rload()
        colors = D._rget(reqs, rid).setdefault("colors", {})
        if color:
            colors[path] = color
        else:
            colors.pop(path, None)
        if not colors:
            reqs[rid].pop("colors")
        D._rsave(reqs)
    return color


def _colors_edit(rid, fn):
    with D._lock:
        reqs = D._rload()
        r = reqs.get(rid)
        if not r:
            return {}
        colors = dict(r.get("colors") or {})
        out = fn(colors)
        if colors:
            r["colors"] = colors
        else:
            r.pop("colors", None)
        D._rsave(reqs)
        return out


def _colors_take(rid, path):
    """A folder was deleted: drop its colours (and its sub-folders') and return them, so a restore brings them back."""
    def fn(colors):
        took = D._colors_under(colors, path)
        for k in took:
            colors.pop(D._join(path, k), None)
        return took
    return D._colors_edit(rid, fn)


def _colors_put(rid, path, took):
    """The folder came back at `path`: its colours too."""
    if took:
        D._colors_edit(rid, lambda colors: colors.update({D._join(path, k): v for k, v in took.items()}))


def req_mkdir(rid, sub, name):
    """New folder inside a shared folder. Returns its (unique) name."""
    r = D._rget(D._rload(), rid)
    sub, name = D.clean_sub(sub), D.safe_name(name)[:120]
    folders, files = D.req_list(rid, r, sub)
    taken = {f["name"].lower() for f in folders} | {f["name"].lower() for f in files}
    final, i = name, 2
    while final.lower() in taken:
        final = f"{name} ({i})"
        i += 1
    if r.get("to") == "phone":
        phonestore.mkdir(D._join(D._proot(r), sub, final))
    else:
        (D.INBOX_DIR / r["folder"] / sub / final if sub else D.INBOX_DIR / r["folder"] / final).mkdir(parents=True)
    log.info("inbox: folder %s made in %s", D._join(sub, final), r["name"])
    return final


def req_remove(rid, path):
    """Delete a file or a folder (with everything in it) from a shared folder. PC: Recycle Bin."""
    """Returns the trash id ('' when the trash is off)."""
    r = D._rget(D._rload(), rid)
    path = D.clean_sub(path)
    if not path:
        raise KeyError(path)
    tid = ""
    entry = {"what": "req", "rid": rid, "req_name": r["name"], "path": path, "name": path.rpartition("/")[2], "by": "link"}
    took = D._colors_under(r.get("colors") or {}, path)
    if took:
        entry["colors"] = took                   # a restore paints it again
    if r.get("to") == "phone":
        sub, _, name = path.rpartition("/")
        folders, files = phonestore.scan(D._join(D._proot(r), sub), 0)
        hit = next((f for f in files if f["name"] == name), None)
        if hit:
            if D.TRASH_DAYS:
                tid = D._trash_put(dict(entry, where="phone", dir=False, size=hit["size"], count=1), phone_rel=D._join(D._proot(r), path))
            else:
                phonestore.remove(D._join(D._proot(r), path))
        elif any(f["name"] == name for f in folders):
            if D.TRASH_DAYS:
                size, count = phonestore.du(D._join(D._proot(r), path))
                tid = D._trash_put(dict(entry, where="phone", dir=True, size=size, count=count), phone_rel=D._join(D._proot(r), path))
            else:
                phonestore.rmtree(D._join(D._proot(r), path))
        else:
            raise KeyError(path)
    else:
        root = D.INBOX_DIR / r["folder"]
        p = root / path
        if not p.exists() or root not in p.parents:
            raise KeyError(path)
        if D.TRASH_DAYS:
            d = p.is_dir()
            tid = D._trash_put(dict(entry, where="pc", dir=d, size=D._dir_size(p) if d else p.stat().st_size,
                                  count=sum(len(f) for _, _, f in os.walk(p)) if d else 1), pc_src=p)
        else:
            D.recycle(p)
    if took:
        D._colors_take(rid, path)
    D._recount(rid)
    log.info("inbox: %s deleted from %s%s", path, r["name"], " (to the trash)" if tid else "")
    return tid


def _parts(prefix="", skip=None):
    """Unfinished uploads: [(bytes arrived, bytes declared)]. A part never grows past its declared size
    (upload_put refuses it), so the declared size is what it will end up taking."""
    out = []
    for p in D.PARTS_DIR.glob(f"{prefix}*.part") if D.PARTS_DIR.exists() else []:
        if p == skip:
            continue
        try:
            have = p.stat().st_size
        except OSError:
            continue
        try:
            want = int(json.loads(D.part_meta(p).read_text(encoding="utf-8")).get("total", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            want = 0
        out.append((have, max(have, want)))
    return out


def _parts_size(rid, skip=None):
    """Bytes this request's unfinished uploads claim: their declared size, not just what has arrived.
    Counting only what arrived let several uploads started at once each pass the quota check (2026-11-24)."""
    return sum(want for _, want in D._parts(f"{rid}_", skip))


def _parts_pending(skip=None):
    """Bytes every unfinished upload (all links) may still write to this PC."""
    return sum(want - have for have, want in D._parts("", skip))


def req_left(rid, r, skip=None):
    """Bytes this request may still take (-1 = no limit of its own; the disk reserve still applies)."""
    if not r.get("max_bytes"):
        return -1
    return max(0, r["max_bytes"] - r.get("bytes", 0) - D._parts_size(rid, skip))


def disk_left(r=None, skip=None):
    """Bytes uploads may still use: free space minus the reserve and what unfinished uploads will still write.
    For a phone request: also what the phone can still take, minus files waiting to be copied there."""
    D.INBOX_DIR.mkdir(exist_ok=True)
    pc = max(0, shutil.disk_usage(D.INBOX_DIR).free - D.DISK_RESERVE - D._parts_pending(skip))
    if not r or r.get("to") != "phone":
        return pc
    waiting = D._dir_size(D.STAGE_INBOX) + D._dir_size(D.STAGE_DRIVE) + sum(want for _, want in D._parts("", skip))
    return max(0, min(pc, phonestore.free() - waiting))


def reserve_part(rid, r, part: Path, name, sub, total):
    """Start an upload: check the link's quota and the disk, then claim `total` bytes by writing the part's
    meta, all in one step so uploads started at the same moment can't all pass. None, or ("quota"|"disk", left)."""
    with D._reserve_lock:
        left = D.req_left(rid, r, part)
        if 0 <= left < total:
            return "quota", left
        if D.disk_left(r, part) < total:
            return "disk", 0
        D.part_meta(part).write_text(json.dumps({"name": name, "path": sub, "total": total}), encoding="utf-8")
        return None


def clean_parts(max_age=7 * 86400):
    """Drop unfinished uploads nobody resumed for a week (the page offers them again until then)."""
    if not D.PARTS_DIR.exists():
        return
    for p in D.PARTS_DIR.glob("*.part"):
        try:
            if time.time() - p.stat().st_mtime > max_age:
                p.unlink()
                D.part_meta(p).unlink(missing_ok=True)
                log.info("inbox: dropped stale upload %s", p.name)
        except OSError:
            pass
    for m in D.PARTS_DIR.glob("*.json"):              # its .part finished or went away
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
    if not D.PARTS_DIR.exists():
        return out
    for m in D.PARTS_DIR.glob(f"{rid}_*.json"):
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
    sub = D.clean_sub(sub)
    with D._lock:
        reqs = D._rload()
        r = D._rget(reqs, rid)
        size = part.stat().st_size
        if r.get("to") == "phone":
            staged = D.STAGE_INBOX / rid / secrets.token_hex(4) / sub / name if sub else D.STAGE_INBOX / rid / secrets.token_hex(4) / name
            staged.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part, staged)
            r["files"] = r.get("files", 0) + 1
            r["bytes"] = r.get("bytes", 0) + size
            r["last"] = int(time.time())
            D._rsave(reqs)
            log.info("inbox: %s received %s (%d bytes) from %s, copying to the phone", r["name"], D._join(sub, name), size, sender or "?")
            D._enqueue_inbox(rid, staged)
            return name
        d = D.INBOX_DIR / r["folder"] / sub if sub else D.INBOX_DIR / r["folder"]
        d.mkdir(parents=True, exist_ok=True)
        dest = d / name
        stem, ext = os.path.splitext(name)
        i = 2
        while dest.exists():
            dest = d / f"{stem} ({i}){ext}"
            i += 1
        os.replace(part, dest)
        D._mark_from_internet(dest)
        r["files"] = r.get("files", 0) + 1
        r["bytes"] = r.get("bytes", 0) + size
        r["last"] = int(time.time())
        D._rsave(reqs)
        rname = r["name"]
    log.info("inbox: %s received %s (%d bytes) from %s", rname, D._join(sub, dest.name), size, sender or "?")
    if D.on_received:
        try:
            D.on_received(rname, dest.name, size)
        except Exception as e:
            log.warning("inbox notify: %r", e)
    return dest.name


def req_listing(public_ip, port):
    out = []
    phone_ok = None
    for rid, r in sorted(D._rload().items(), key=lambda kv: kv[1].get("created", 0), reverse=True):
        on_phone = r.get("to") == "phone"
        if on_phone and phone_ok is None:
            phone_ok = phonestore.available()
        exp = r.get("expires", 0)
        out.append({"id": rid, "name": r["name"], "created": r.get("created", 0), "token": r["token"],
                    "folder": f"Phone: Sanad/inbox/{r['folder']}" if on_phone else str(D.INBOX_DIR / r["folder"]),
                    "where": "phone" if on_phone else "pc", "offline": on_phone and not phone_ok,
                    "manage": bool(r.get("manage")), "pin": r.get("pin", ""),
                    "auth": D.pin_auth(r["token"], r.get("pin", "")),
                    "url": f"{D.public_base(public_ip, port)}/u/{r['token']}" if public_ip else "",
                    "open": bool(r.get("open", True)), "expires": exp, "expired": bool(exp and time.time() > exp),
                    "max_bytes": r.get("max_bytes", 0), "received": r.get("bytes", 0), "count": r.get("files", 0),
                    "last": r.get("last", 0), "uploading": D._parts_size(rid) > 0,
                    "waiting": len(D._staged(rid)) if on_phone else 0})
    return out
