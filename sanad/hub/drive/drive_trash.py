"""Sanad Drive, Trash: deleted things wait TRASH_DAYS in sanad/data/drive_trash/<id>/ (or the phone's Sanad/.trash/<id>/); restore, purge.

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


# drive_trash.json {id: {what: "drive" | "req" | "share", name, where: "pc" | "phone", dir, size, count, deleted, by,
#   path (drive: link key; req: path in the shared folder), link (drive: its drive_links.json record),
#   rid + req_name (req, share), req (share: the whole drive_requests.json record)}}


def _tload():
    try:
        return json.loads(D.TRASH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _tsave(t):
    tmp = D.TRASH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, D.TRASH_FILE)


def _trash_put(entry, pc_src: Path = None, phone_rel: str = None) -> str:
    """Move a PC path or a phone path (relative to Sanad/) into the trash and remember where it came from."""
    tid = secrets.token_hex(6)
    if pc_src is not None:
        dest = D.TRASH_DIR / tid / pc_src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(pc_src), str(dest))
        except Exception:
            D._rmdirs(dest.parent, D.TRASH_DIR)
            raise
        entry["name"] = pc_src.name
    else:
        phonestore.move(phone_rel, f"{D.PH_TRASH}/{tid}/{entry['name']}")
    entry["deleted"] = int(time.time())
    with D._lock:
        t = D._tload()
        t[tid] = entry
        D._tsave(t)
    return tid


def trash_listing():
    days = D.TRASH_DAYS or 30
    out = []
    for tid, e in sorted(D._tload().items(), key=lambda kv: kv[1].get("deleted", 0), reverse=True):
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
    t = D._tload()
    return [x for x in D.trash_listing() if x["what"] == "req" and t.get(x["id"], {}).get("rid") == rid]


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
    with D._lock:
        e = D._tload().get(tid)
    if not e or (rid is not None and (e.get("what") != "req" or e.get("rid") != rid)):
        raise KeyError(tid)
    what, name, phone = e.get("what"), e["name"], e.get("where") == "phone"
    src_rel = f"{D.PH_TRASH}/{tid}/{name}"
    src_pc = D.TRASH_DIR / tid / name
    if phone and not phonestore.available():
        raise PhoneError("The phone isn't connected; it's in the phone's trash.")
    if not phone and not src_pc.exists():
        raise ValueError("Its files are gone from the trash folder.")
    if what == "drive":
        if phone:
            final = D._free_name({f["name"].lower() for f in phonestore.listdir("drive", 0)}, name)
            phonestore.move(src_rel, "drive/" + final)
            key = D.PHONE + final
        else:
            dest = D.unique_path(name)
            shutil.move(str(src_pc), str(dest))
            key = dest.name
        with D._lock:
            links = D._load()
            if e.get("link") and key not in links:
                links[key] = e["link"]           # the same token: the link that was sent works again
                D._save(links)
        text = f"{key[len(D.PHONE):] if phone else key} is back in Files with links" + (" with the same link." if e.get("link") else ".")
    elif what == "req":
        with D._lock:
            reqs = D._rload()
        r = reqs.get(e.get("rid"))
        if not r:
            raise ValueError("Its shared folder was deleted. Restore the shared folder first.")
        if phone != (r.get("to") == "phone"):
            raise ValueError("Its shared folder moved.")
        sub = e.get("path", "").rpartition("/")[0]
        if phone:
            folders, files = phonestore.scan(D._join(D._proot(r), sub), 0)
            final = D._free_name({f["name"].lower() for f in folders + files}, name)
            phonestore.move(src_rel, D._join(D._proot(r), sub, final))
        else:
            d = D.INBOX_DIR / r["folder"] / sub if sub else D.INBOX_DIR / r["folder"]
            d.mkdir(parents=True, exist_ok=True)
            final = D._free_name({x.name.lower() for x in d.iterdir()}, name)
            shutil.move(str(src_pc), str(d / final))
        D._colors_put(e["rid"], D._join(sub, final), e.get("colors"))
        D._recount(e["rid"])
        text = f"{D._join(sub, final)} is back in “{r['name']}”."
    elif what == "share":
        r = dict(e["req"])
        with D._lock:
            reqs = D._rload()
            used = {x.get("folder") for x in reqs.values()}
            folder, i = r["folder"], 2
            while folder in used or (D.INBOX_DIR / folder).exists():
                folder = f"{r['folder']} ({i})"
                i += 1
            if phone:
                phonestore.move(src_rel, f"inbox/{folder}")
            else:
                D.INBOX_DIR.mkdir(exist_ok=True)
                shutil.move(str(src_pc), str(D.INBOX_DIR / folder))
            r["folder"] = folder
            new_rid = e["rid"] if e["rid"] not in reqs else secrets.token_hex(4)
            reqs[new_rid] = r                    # same token: the link that was sent works again
            D._rsave(reqs)
        D._recount(new_rid)
        text = f"The shared folder “{r['name']}” is back, with the same link."
    else:
        raise ValueError("Unknown trash item.")
    D._trash_drop(tid)
    log.info("trash: restored %s (%s)", name, what)
    return text


def _trash_drop(tid):
    with D._lock:
        t = D._tload()
        if t.pop(tid, None) is not None:
            D._tsave(t)
    shutil.rmtree(D.TRASH_DIR / tid, ignore_errors=True)


def trash_purge(tid):
    """Delete for good."""
    with D._lock:
        e = D._tload().get(tid)
    if not e:
        raise KeyError(tid)
    if e.get("where") == "phone":
        if not phonestore.available():
            raise PhoneError("The phone isn't connected; try again when it is.")
        phonestore.rmtree(f"{D.PH_TRASH}/{tid}")
    else:
        p = D.TRASH_DIR / tid
        if p.exists():
            shutil.rmtree(p)
    D._trash_drop(tid)
    log.info("trash: %s deleted for good", e.get("name"))


def trash_empty(only_old=False):
    """Delete everything in the trash (only_old: what's been there longer than TRASH_DAYS). Phone items wait while
    the phone is away. Returns how many went."""
    days = D.TRASH_DAYS or 30
    n = 0
    for tid, e in list(D._tload().items()):
        if only_old and time.time() - e.get("deleted", 0) < days * 86400:
            continue
        try:
            D.trash_purge(tid)
            n += 1
        except (PhoneError, OSError) as ex:
            log.info("trash: kept %s for now: %s", e.get("name"), ex)
    if only_old and D.TRASH_DIR.exists():         # folders left by a crash between the move and the record
        known = set(D._tload())
        for d in D.TRASH_DIR.iterdir():
            try:
                if d.name not in known and time.time() - d.stat().st_mtime > 86400:
                    shutil.rmtree(d)
            except OSError:
                pass
    return n
