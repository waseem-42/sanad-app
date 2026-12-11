"""Sanad Drive, Phone storage: the background worker that copies staged files to the phone, queue + jobs, move() between PC and phone.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import logging
import os
import secrets
import threading
from pathlib import Path

from drive import drive_media as media
from drive import phonestore
from drive.phonestore import PhoneError
from drive import drive as D

log = logging.getLogger("drive")


def jobs_list():
    return [dict(v, key=k) for k, v in list(D.jobs.items())]


def _enqueue(key, what, name, size, fn):
    if key in D.jobs and D.jobs[key].get("state") != "failed":
        raise ValueError(f"{name} is already being copied.")
    D.jobs[key] = {"what": what, "name": name, "size": size, "state": "waiting", "error": ""}
    D._q.put((key, fn))


def _enqueue_inbox(rid, staged: Path):
    rel = staged.relative_to(D.STAGE_INBOX / rid).parts           # <hex>/<sub...>/<name>
    sub = "/".join(rel[1:-1])

    def run():
        reqs = D._rload()
        if rid not in reqs:                                      # link deleted meanwhile
            staged.unlink(missing_ok=True)
            D._rmdirs(staged.parent, D.STAGE_INBOX)
            return
        r = reqs[rid]
        size = staged.stat().st_size
        try:                                                     # noted for the same-file checks (cheap here, slow on the phone)
            sha, quick = media.sha256_file(staged), media.quick_file(staged)
        except OSError:
            sha = quick = None
        final = phonestore.push(staged, D._join(f"inbox/{r['folder']}", sub), staged.name)
        if sha:
            media.hash_put("phone:" + D._join(f"inbox/{r['folder']}", sub, final), size, sha=sha, quick=quick)
        staged.unlink()
        D._rmdirs(staged.parent, D.STAGE_INBOX)
        log.info("inbox: %s is on the phone now (%s)", final, r["name"])
        if D.on_received:
            try:
                D.on_received(r["name"], final, size)
            except Exception as e:
                log.warning("inbox notify: %r", e)
    D._enqueue("stage:" + str(staged), "inbox", staged.name, staged.stat().st_size, run)


def _enqueue_drive_upload(staged: Path, private=False):
    def run():
        final = phonestore.push(staged, "drive", staged.name)
        if private:                         # /admin's one drop zone: private until Get link (like a shelf file)
            try:
                D.set_private(D.PHONE + final, True, new_phone=True)
            except (KeyError, OSError) as e:
                log.warning("drive: couldn't make %s private: %r", final, e)
        staged.unlink()
        D._rmdirs(staged.parent, D.STAGE_DRIVE)
        D._done(f"{final} is on the phone now.")
    D._enqueue("stage:" + str(staged), "upload", staged.name, staged.stat().st_size, run)


def _rmdirs(d: Path, stop: Path):
    while d != stop and d.is_dir():
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def _done(text):
    log.info("drive: %s", text)
    if D.on_job_done:
        try:
            D.on_job_done(text)
        except Exception:
            pass


def stage_upload(name) -> Path:
    """Where an admin upload meant for the phone is written first (then queue_staged)."""
    p = D.STAGE_DRIVE / secrets.token_hex(4) / D.safe_name(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def queue_staged(p: Path, private=False):
    D._enqueue_drive_upload(p, private)


def phone_room():
    """Bytes the card can still take after the files already waiting for it."""
    return phonestore.free() - D._dir_size(D.STAGE_DRIVE) - D._dir_size(D.STAGE_INBOX)


def move(key, to):
    """Queue a Drive item's move between the PC and the phone. The link stays the same."""
    if to == "phone" and not D.is_phone(key):
        p = D.item_path(key)
        if p.is_dir():
            raise ValueError("Folders can't go to the phone. Zip it first, then move the .zip.")
        size = p.stat().st_size
        if size > D.phone_room():
            raise PhoneError("Not enough space on the phone.")

        def run():
            final = phonestore.push(p, "drive", p.name)
            with D._lock:
                links = D._load()
                info = links.pop(key, None)
                if info:
                    links[D.PHONE + final] = info
                D._save(links)
                p.unlink()
            D._done(f"Moved {p.name} to the phone (same link).")
        D._enqueue(key, "to_phone", p.name, size, run)
    elif to == "pc" and D.is_phone(key):
        name = D.safe_name(key[len(D.PHONE):])
        st = phonestore.stat("drive/" + name)
        if not st:
            raise KeyError(key)

        def run():
            tmp = D.DRIVE_DIR / f".pull-{secrets.token_hex(4)}.part"
            try:
                phonestore.pull("drive/" + name, tmp)
                with D._lock:
                    dest = D.unique_path(name)
                    os.replace(tmp, dest)
                    links = D._load()
                    info = links.pop(key, None)
                    if info:
                        links[dest.name] = info
                    D._save(links)
                    phonestore.remove("drive/" + name)
            finally:
                if tmp.exists():
                    tmp.unlink()
            D._done(f"Moved {name} to this PC (same link).")
        D._enqueue(key, "to_pc", name, st[0], run)
    else:
        raise ValueError("It's already there.")


def _worker():
    while True:
        key, fn = D._q.get()
        job = D.jobs.get(key)
        if job is None:
            continue
        if key.startswith("stage:") and not Path(key[6:]).exists():     # its link (and file) was deleted
            D.jobs.pop(key, None)
            continue
        job["state"], job["error"] = "copying", ""
        try:
            fn()
            D.jobs.pop(key, None)
        except Exception as e:
            err = str(e) or repr(e)
            log.warning("phone copy %s failed: %s", job["name"], err)
            if key.startswith("stage:"):          # a file waiting on the PC: never lose it, try again later
                job.update(state="waiting", error=err)
                threading.Timer(30, D._q.put, args=((key, fn),)).start()
            else:
                job.update(state="failed", error=err)
                threading.Timer(120, lambda k=key: D.jobs.get(k, {}).get("state") == "failed" and D.jobs.pop(k, None)).start()


def start_worker():
    """Start the copy thread and pick up files still waiting from before a restart."""
    if D._worker_thread:
        return
    D._worker_thread = threading.Thread(target=D._worker, name="drive-phone", daemon=True)
    D._worker_thread.start()
    if phonestore.available():
        phonestore.clean_partials("drive")
        for r in D._rload().values():
            if r.get("to") == "phone":
                phonestore.clean_partials(f"inbox/{r['folder']}")
    for f in sorted(D.STAGE_DRIVE.glob("*/*")) if D.STAGE_DRIVE.exists() else []:
        if f.is_file():
            D._enqueue_drive_upload(f)
    for f in sorted(D.STAGE_INBOX.rglob("*")) if D.STAGE_INBOX.exists() else []:
        if f.is_file() and len(f.relative_to(D.STAGE_INBOX).parts) >= 3:
            D._enqueue_inbox(f.relative_to(D.STAGE_INBOX).parts[0], f)
