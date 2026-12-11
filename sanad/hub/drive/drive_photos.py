"""Sanad Drive, Photos, thumbnails, "same file" (duplicate) checks, zip of a shared folder, raw phone reads.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import logging
import os
import re
import threading
import time
from pathlib import Path

from drive import drive_media as media
from drive import phonestore
from drive.phonestore import PhoneError
from drive import drive as D

log = logging.getLogger("drive")


# ---------------------------------------------------------------- photos, thumbnails, same files
def _req_all(rid, r):
    """Every file in a shared folder (sub-folders too): [{path, name, size, mtime, local (Path) or rel (phone)}]."""
    out = []
    if r.get("to") == "phone":
        for f in phonestore.walk(D._proot(r)):
            out.append(dict(f, local=None, rel=D._join(D._proot(r), f["path"])))
        for p, sub in D._staged(rid):              # received, still waiting for the phone
            try:
                st = p.stat()
            except OSError:
                continue
            out.append({"path": D._join(sub, p.name), "name": p.name, "size": st.st_size, "mtime": int(st.st_mtime),
                        "local": p, "rel": None, "busy": True})
        return out
    root = D.INBOX_DIR / r["folder"]
    for dirpath, dirs, files in os.walk(root) if root.exists() else []:
        dirs[:] = [d for d in dirs if D._visible(Path(d))]
        for fn in files:
            p = Path(dirpath) / fn
            if not D._visible(p):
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
    sub = D.clean_sub(sub)
    pre = sub + "/" if sub else ""
    top = sub.rsplit("/", 1)[-1] if sub else (D.safe_name(r.get("name", "")) or "Sanad")
    entries = []
    for f in sorted(D._req_all(rid, r), key=lambda f: f["path"].lower()):
        if pre and not f["path"].startswith(pre):
            continue
        if f.get("local") is not None:
            read = (lambda p=f["local"]: D._file_chunks(p))
        else:
            read = (lambda rel=f["rel"], n=f["size"]: phonestore.stream(rel, 0, n))
        entries.append((top + "/" + f["path"][len(pre):], f["size"], f["mtime"], read))
    if not entries:
        raise KeyError(sub)
    return top + ".zip", entries


def _src_id(f):
    return str(f["local"]) if f.get("local") is not None else "phone:" + f["rel"]


def _fill_taken(rid, items):
    """Read the dates taken that weren't known yet (background: a phone folder can take a while)."""
    try:
        for f in items:
            media.taken(D._src_id(f), f["name"], f["size"], f["mtime"], local=f.get("local"), rel=f.get("rel"),
                        read=(lambda n, rel=f.get("rel"): phonestore.read(rel, 0, n)) if f.get("rel") else None)
        media.flush()
    except Exception as e:
        log.info("photos: dates taken: %r", e)
    finally:
        D._filling.discard(rid)


def req_media(rid, r, budget=2.0):
    """The pictures and videos in a shared folder, newest taken first: ([{path, name, size, mtime, taken, kind}],
    pending). pending = some dates aren't read yet (shown by file date for now; ask again in a few seconds)."""
    items, todo, t_end = [], [], time.time() + budget
    for f in D._req_all(rid, r):
        k = media.kind(f["name"])
        if not k or f.get("busy"):
            continue
        t, known = media.cached_taken(D._src_id(f), f["size"], f["mtime"])
        if not known:
            if time.time() < t_end:
                t = media.taken(D._src_id(f), f["name"], f["size"], f["mtime"], local=f.get("local"), rel=f.get("rel"),
                                read=(lambda n, rel=f.get("rel"): phonestore.read(rel, 0, n)) if f.get("rel") else None)
            else:
                todo.append(f)
        items.append({"path": f["path"], "name": f["name"], "size": f["size"], "mtime": f["mtime"], "taken": t, "kind": k})
    media.flush()
    if todo and rid not in D._filling:
        D._filling.add(rid)
        threading.Thread(target=D._fill_taken, args=(rid, todo), name="drive-dates", daemon=True).start()
    items.sort(key=lambda x: (x["taken"], x["mtime"]), reverse=True)
    return items, bool(todo)


def req_thumb(rid, r, path, big=False):
    """Thumbnail (Path) of a file in a shared folder, or None. KeyError if there's no such file.
    big: a JPEG of a picture for the viewer (HEIC / TIFF that the browser can't show) instead."""
    path = D.clean_sub(path)
    sub, _, name = path.rpartition("/")
    make = media.big if big else media.thumb
    if r.get("to") == "phone":
        rel = D._join(D._proot(r), path)
        hit = next((f for f in phonestore.listdir(D._join(D._proot(r), sub)) if f["name"] == name), None)
        if not hit:
            raise KeyError(path)
        return make("phone:" + rel, name, hit["size"], hit["mtime"], rel=rel)
    p = D.req_target(rid, r, path)
    st = p.stat()
    return make(str(p), p.name, st.st_size, int(st.st_mtime), local=p)


def item_thumb(item):
    """Thumbnail of a Drive item (Path or PhoneItem), or None."""
    if isinstance(item, D.PhoneItem):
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
    for f in D._req_all(rid, r):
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
                if D._phone_sha(f["rel"], size) == sha:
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
    r = D._rget(D._rload(), rid)
    size = part.stat().st_size
    if not size or not any(f["size"] == size for f in D._req_all(rid, r)):
        return ""
    return D.req_same(rid, r, size, sha=media.sha256_file(part))


def drive_same(p: Path):
    """Name of another file in the Drive folder (this PC) with the same content as p, else ''."""
    size = p.stat().st_size
    for x in D.DRIVE_DIR.iterdir():
        try:
            if x != p and x.is_file() and D._visible(x) and x.stat().st_size == size and \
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
