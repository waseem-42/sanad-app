"""Sanad Drive on the phone: files live on the phone, the PC serves them over USB (adb).

"The phone" is one pool made of two volumes:
  - "int":  the phone's own storage, /storage/emulated/0/Sanad, capped at quota() bytes (settings drive.phone_gb or "auto",
            /admin → Drive) and never filling the phone past INT_RESERVE. Faster (~15 MB/s write) → used first.
  - "card": the microSD, /storage/<XXXX-XXXX>/Sanad, when one is mounted. A7: 8 GB exFAT ~5 MB/s; J6 (2026-11-22):
    32 GB, came as FAT32, reformatted exFAT (mkfs.exfat as root), ~16-18 MB/s write. A FAT32 card holds no file of
    4 GB or more, so pick_vol() keeps those off it.
Inside each: drive/<file> and inbox/<request folder>/<file>. A name is unique across both volumes, so callers
just use paths relative to Sanad/ ("drive/x.mp4") and this module finds the volume.
The adb shell user can read and write both (group sdcard_rw), so no root is needed. Files being written get a
hidden ".<name>.part" name and are renamed when complete. Both Sanad folders hold a .nomedia (not in Gallery).
Reads go through a small reader on the phone behind an adb forward (~33 MB/s from any offset; adb exec-out ~10 MB/s is the fallback).

Card encryption (2026-11-22, OFF by default: settings drive.card_encrypt, ENCRYPT_CARD; the user keeps the phone in
place and losing the key is the bigger risk). When on, files on the card are encrypted: someone who takes the card out can't read them. The phone's own storage
is already encrypted by Android, so only the card needs it. A card file is "<name>.senc" = AES-256-GCM in 64 KB
pieces, each stored as nonce(12) + ciphertext + tag(16) with its piece number as associated data, so any byte
range can be read by decrypting only the pieces it covers (Range downloads, video seeking). The key is
sanad/data/drive_card.key on the PC (never on the phone; gitignored). Lose it and the card's Sanad files are gone.
Writes stream through `adb exec-in "cat > ..."` (no temp copy on the PC). Plain files already on a card still work.
Names stay visible (only the contents are encrypted).
"""
import logging
import os
import re
import subprocess
import threading
import time

from config import ADB, DRIVE_CARD_KEY_FILE, PHONE_READER_KEY_FILE

log = logging.getLogger("phonestore")

ROOT_DIR = "Sanad"
INT_BASE = "/storage/emulated/0/" + ROOT_DIR
CARD_RESERVE = 100 * 1024 ** 2         # keep this much free on the card
INT_RESERVE = 1024 ** 3                # never leave the phone itself with less than this
QUOTA = 5 * 1024 ** 3                  # how much of the phone's own storage Sanad may use (main sets it)
QUOTA_AUTO = True                      # settings drive.phone_gb = "auto": AUTO_SHARE of whatever phone is plugged in
QUOTA_ALL = False                      # drive.phone_gb = "all": all of it (room() still leaves INT_RESERVE free)
AUTO_SHARE = 0.5
CREATE_NO_WINDOW = 0x08000000
_card = {"path": None, "at": 0.0, "fat32": False}
FAT32_MAX = 4 * 1024 ** 3 - 1             # biggest file a FAT32 card can hold
_up = {"ok": False, "at": 0.0}
_cache: dict = {}                      # rel dir -> (time, files)
_lock = threading.Lock()


class PhoneError(Exception):
    pass


# ---------------------------------------------------------------- card encryption
ENCRYPT_CARD = False                   # new files on the card get encrypted (routes_net sets it from settings)
ENC = ".senc"                          # suffix of an encrypted file on the card (read whatever the setting)
PIECE = 64 * 1024                      # plaintext bytes per piece
OVER = 12 + 16                         # nonce + GCM tag per piece
BLK = PIECE + OVER                     # one stored piece
KEY_FILE = DRIVE_CARD_KEY_FILE
_aead = None


def _cipher():
    global _aead
    if _aead is None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if not KEY_FILE.exists():
            # Never make a new key while the card holds files made with the old one: they'd look broken for good.
            c = card()
            if c and sh(f"find {q(c + '/' + ROOT_DIR)} -name '*{ENC}' 2>/dev/null | head -1; true", 15).strip():
                raise PhoneError(f"The memory card key is missing: put your backup of {KEY_FILE.name} back in "
                                 f"{KEY_FILE.parent} (the card's Sanad files can't be read without it).")
            KEY_FILE.write_bytes(os.urandom(32))
            log.info("memory card key made: %s (back it up: without it the card's Sanad files can't be read)", KEY_FILE)
        key = KEY_FILE.read_bytes()
        if len(key) != 32:
            raise PhoneError(f"{KEY_FILE.name} is damaged (not 32 bytes).")
        _aead = AESGCM(key)
    return _aead


def enc_size(n: int) -> int:
    """Stored size of an n-byte file."""
    full, rem = divmod(n, PIECE)
    return full * BLK + (rem + OVER if rem else 0)


def plain_size(e: int) -> int:
    """Real size of a stored (encrypted) file of e bytes."""
    full, rem = divmod(e, BLK)
    return full * PIECE + max(0, rem - OVER)


def seal(piece: bytes, i: int) -> bytes:
    nonce = os.urandom(12)
    return nonce + _cipher().encrypt(nonce, piece, i.to_bytes(8, "big"))


def unseal(blob: bytes, i: int) -> bytes:
    from cryptography.exceptions import InvalidTag
    try:
        return _cipher().decrypt(blob[:12], blob[12:], i.to_bytes(8, "big"))
    except InvalidTag:
        raise PhoneError("A file on the memory card can't be decrypted (damaged, or made with another key).")


def _read_full(f, n):
    buf = b""
    while len(buf) < n:
        b = f.read(n - len(buf))
        if not b:
            break
        buf += b
    return buf


def _write_encrypted(local, dest, size):
    """Encrypt a PC file into `dest` on the phone through adb exec-in."""
    p = subprocess.Popen([str(ADB), "exec-in", f"cat > {q(dest)}"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    killer = threading.Timer(120 + size / (2 * 1024 ** 2), p.kill)     # a stuck phone mustn't hang the worker
    killer.start()
    try:
        with open(local, "rb") as f:
            i = 0
            while True:
                piece = _read_full(f, PIECE)
                if not piece:
                    break
                p.stdin.write(seal(piece, i))
                i += 1
        p.stdin.close()
        rc = p.wait()
    except OSError as e:
        p.kill()
        raise PhoneError(f"Copy to the memory card broke off: {e}")
    finally:
        killer.cancel()
    if rc != 0:
        raise PhoneError((p.stderr.read() or b"").decode("utf-8", "replace").strip()[-200:] or "adb exec-in failed")


def q(s: str) -> str:
    """Quote for the phone's sh."""
    return "'" + s.replace("'", "'\\''") + "'"


def _run(args, timeout=20):
    r = subprocess.run([str(ADB), *args], capture_output=True, timeout=timeout,
                       stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def sh(cmd: str, timeout=20) -> str:
    rc, out, err = _run(["shell", cmd + "; echo \"__rc=$?\""], timeout)
    m = re.search(r"__rc=(\d+)\s*$", out)
    if rc != 0 or not m:
        raise PhoneError((err or out or "phone not reachable").strip()[:200])
    if m.group(1) != "0":
        raise PhoneError(out[:m.start()].strip()[:200] or f"command failed ({m.group(1)})")
    return out[:m.start()]


def _probe(force=False):
    """Refresh (every 30 s): is the phone reachable, and where is the card."""
    if not force and time.time() - _up["at"] < 30:
        return
    ok, path = False, None
    try:
        out = sh("ls /storage", 8)
        ok = True
        ids = [x for x in out.split() if re.fullmatch(r"[0-9A-F]{4}-[0-9A-F]{4}", x)]
        path = f"/storage/{ids[0]}" if ids else None
        if path and path != _card["path"]:       # file system of the card (Samsung: "sdfat ... fs=vfat:32")
            mnt = sh(f"grep ' /mnt/media_rw/{ids[0]} ' /proc/mounts || true", 8)
            _card["fat32"] = bool(re.search(r" vfat |fs=vfat", mnt))
    except Exception:
        pass
    if path != _card["path"] or ok != _up["ok"]:
        log.info("phone storage: %s, card %s%s", "reachable" if ok else "unreachable", path or "none",
                 " (FAT32: no files of 4 GB or more)" if path and _card["fat32"] else "")
        if ok:
            try:                                  # keep Sanad's files out of the Gallery / music player
                bases = [INT_BASE] + ([f"{path}/{ROOT_DIR}"] if path else [])
                sh("; ".join(f"mkdir -p {q(b)} && touch {q(b + '/.nomedia')}" for b in bases), 8)
            except Exception:
                pass
    _up.update(ok=ok, at=time.time())
    _card.update(path=path, at=time.time())


def card(force=False):
    """'/storage/XXXX-XXXX' of the mounted microSD, or None."""
    _probe(force)
    return _card["path"]


def available(force=False) -> bool:
    """The phone is reachable over adb (its own storage is always there)."""
    _probe(force)
    return _up["ok"]


def vols():
    """[(id, base)] of the usable volumes, fastest first."""
    if not available():
        return []
    out = [("int", INT_BASE)]
    if card():
        out.append(("card", f"{card()}/{ROOT_DIR}"))
    return out


def _base(vol):
    for v, b in vols():
        if v == vol:
            return b
    raise PhoneError("The phone isn't reachable (unplugged?)." if vol == "int" else
                     "The phone's memory card isn't available.")


def _check(rel):
    if ".." in rel.split("/"):
        raise PhoneError("bad path")


def _statfs(path):
    a, s, b = sh(f"mkdir -p {q(path)} && stat -f -c '%a %S %b' {q(path)}", 8).split()
    return int(a) * int(s), int(b) * int(s)


def _used_int():
    try:
        return int(sh(f"du -sk {q(INT_BASE)} 2>/dev/null | cut -f1", 15).strip() or 0) * 1024
    except Exception:
        return 0


def quota(fs_total: int | None = None) -> int:
    """Bytes of the phone's own storage Sanad may use: a fixed size, or (auto) a share of this phone's storage."""
    if not QUOTA_AUTO and not QUOTA_ALL:
        return QUOTA
    if fs_total is None:
        try:
            fs_total = _statfs(INT_BASE)[1]
        except Exception:
            return 0
    return int(fs_total if QUOTA_ALL else fs_total * AUTO_SHARE)


def room(vol) -> int:
    """Bytes Sanad may still put on one volume."""
    try:
        base = _base(vol)
        free, tot = _statfs(base)
        if vol == "card":
            return max(0, free - CARD_RESERVE)
        return max(0, min(free - INT_RESERVE, quota(tot) - _used_int()))
    except Exception:
        return 0


def free() -> int:
    """Bytes Sanad may still put on the phone (own storage up to the quota + the card); 0 if unreachable."""
    return sum(room(v) for v, _ in vols())


def usage() -> dict:
    """For /admin: per volume {room, used, size} (size = quota for the phone's own storage)."""
    out = {}
    for v, base in vols():
        try:
            fs_free, fs_total = _statfs(base)
        except Exception:
            continue
        if v == "int":
            out[v] = {"room": room(v), "used": _used_int(), "size": quota(fs_total), "fs_free": fs_free}
        else:
            out[v] = {"room": room(v), "used": max(0, fs_total - fs_free), "size": fs_total, "fs_free": fs_free}
    return out


def total() -> int:
    return sum(u["size"] for u in usage().values())


def scan(rel: str, max_age=3.0):
    """(folders, files) in Sanad/<rel>, both volumes merged. folders: [{name, mtime}] (a folder may exist on
    both volumes: listed once); files: [{name, size, mtime, vol}], newest first. Hidden/partial entries skipped.
    Raises PhoneError when the phone isn't reachable (callers must not treat that as "empty")."""
    _check(rel)
    now = time.time()
    with _lock:
        hit = _cache.get(rel)
        if hit and now - hit[0] < max_age:
            return hit[1]
    vs = vols()
    if not vs:
        raise PhoneError("The phone isn't reachable (unplugged?).")
    script = "; ".join(
        f"echo '#{v}'; cd {q(b + '/' + rel)} 2>/dev/null && for f in *; do "
        f"if [ -d \"$f\" ]; then echo \"D/$(stat -c %Y \"$f\")/$f\"; "
        f"elif [ -f \"$f\" ]; then stat -c '%s/%Y/%n' \"$f\"; fi; done" for v, b in vs) + "; true"
    out = sh(script, 15)
    files, dirs, vol = [], {}, None
    for line in out.splitlines():
        line = line.rstrip("\r")
        if line.startswith("#") and line[1:] in ("int", "card"):
            vol = line[1:]
            continue
        parts = line.split("/", 2)
        if not vol or len(parts) != 3 or parts[2].startswith(".") or parts[2] == "*":
            continue
        if parts[0] == "D":
            m = int(parts[1] or 0)
            dirs[parts[2]] = max(m, dirs.get(parts[2], 0))
        elif parts[0].isdigit():
            name, size = parts[2], int(parts[0])
            enc = vol == "card" and name.endswith(ENC) and len(name) > len(ENC)   # only card files are encrypted
            if enc:
                name, size = name[:-len(ENC)], plain_size(size)
            files.append({"name": name, "size": size, "mtime": int(parts[1] or 0), "vol": vol, "file": parts[2], "enc": enc})
    files.sort(key=lambda f: f["mtime"], reverse=True)
    folders = sorted(({"name": n, "mtime": m} for n, m in dirs.items()), key=lambda f: f["name"].lower())
    with _lock:
        _cache[rel] = (time.time(), (folders, files))
    return folders, files


def listdir(rel: str, max_age=3.0):
    """Files (not folders) in Sanad/<rel> on every volume: [{name, size, mtime, vol}], newest first."""
    return scan(rel, max_age)[1]


def mkdir(rel: str):
    """Make a folder (on the phone's own storage; the card gets it too when a file lands there)."""
    _check(rel)
    sh(f"mkdir -p {q(_base(vols()[0][0]) + '/' + rel)}", 8)
    forget(rel.rpartition("/")[0])


def du(rel: str):
    """(bytes, files) under Sanad/<rel> on both volumes."""
    _check(rel)
    total = count = 0
    for v, b in vols():
        out = sh(f"cd {q(b + '/' + rel)} 2>/dev/null && find . -type f ! -name '.*' -exec stat -c '%s/%n' {{}} + ; true", 30)
        for line in out.splitlines():
            x, _, n = line.strip().partition("/")
            if x.isdigit():
                total += plain_size(int(x)) if v == "card" and n.endswith(ENC) else int(x)
                count += 1
    return total, count


def rmtree(rel: str):
    """Delete a folder and everything in it, on both volumes."""
    _check(rel)
    if not rel.strip("/") or rel.strip("/") in ("drive", "inbox"):
        raise PhoneError("refusing to delete a top folder")
    for _, b in vols():
        sh(f"rm -rf {q(b + '/' + rel)}", 60)
    forget()


def walk(rel: str):
    """Every file under Sanad/<rel> on both volumes (hidden files / folders skipped):
    [{path ('a/b.jpg', relative to rel), name, size, mtime, vol}]. Raises PhoneError when the phone isn't reachable."""
    _check(rel)
    vs = vols()
    if not vs:
        raise PhoneError("The phone isn't reachable (unplugged?).")
    script = "; ".join(f"echo '#{v}'; cd {q(b + '/' + rel)} 2>/dev/null && find . -type f ! -path '*/.*' "
                       f"-exec stat -c '%s/%Y/%n' {{}} + " for v, b in vs) + "; true"
    out, vol, files = sh(script, 30), None, []
    for line in out.splitlines():
        line = line.rstrip("\r")
        if line.startswith("#") and line[1:] in ("int", "card"):
            vol = line[1:]
            continue
        size, _, rest = line.partition("/")
        mtime, _, path = rest.partition("/")
        if not vol or not size.isdigit() or not path.startswith("./"):
            continue
        path, size = path[2:], int(size)
        if vol == "card" and path.endswith(ENC) and len(path.rpartition("/")[2]) > len(ENC):
            path, size = path[:-len(ENC)], plain_size(size)
        files.append({"path": path, "name": path.rpartition("/")[2], "size": size, "mtime": int(mtime or 0), "vol": vol})
    return files


def move(rel_src: str, rel_dst: str):
    """Move a file or folder inside Sanad/ on every volume that has it (the trash: inbox/x -> .trash/<id>/x).
    An encrypted card file keeps its .senc. The destination must not exist. KeyError if nothing was there."""
    _check(rel_src)
    _check(rel_dst)
    if not rel_src.strip("/") or rel_src.strip("/") in ("drive", "inbox", ".trash"):
        raise PhoneError("refusing to move a top folder")
    moved = False
    for _, b in vols():
        s, d, parent = f"{b}/{rel_src}", f"{b}/{rel_dst}", f"{b}/{rel_dst.rpartition('/')[0]}"
        out = sh(f"if [ -e {q(s)} ]; then mkdir -p {q(parent)} && mv {q(s)} {q(d)} && echo __mv; "
                 f"elif [ -f {q(s + ENC)} ]; then mkdir -p {q(parent)} && mv {q(s + ENC)} {q(d + ENC)} && echo __mv; fi", 60)
        moved = moved or "__mv" in out
    forget()
    if not moved:
        raise KeyError(rel_src)


def read(rel: str, start: int, length: int) -> bytes:
    """A few bytes of a phone file (EXIF header, quick hash)."""
    return b"".join(stream(rel, start, length))


def forget(rel_dir: str = None):
    with _lock:
        if rel_dir is None:
            _cache.clear()
        else:
            _cache.pop(rel_dir, None)


def find(rel: str, fresh=False) -> tuple:
    """(absolute phone path, encrypted?, volume) of an existing file (whichever volume has it). KeyError if none."""
    _check(rel)
    d, _, name = rel.rpartition("/")
    try:
        found = listdir(d, 0 if fresh else 3.0)
    except PhoneError:
        found = []
    for f in found:
        if f["name"] == name:
            return f"{_base(f['vol'])}/{d + '/' if d else ''}{f['file']}", f["enc"], f["vol"]
    if not fresh:
        return find(rel, True)
    raise KeyError(rel)


def locate(rel: str, fresh=False) -> str:
    """Absolute phone path of an existing file. KeyError if none."""
    return find(rel, fresh)[0]


def stat(rel: str):
    """(size, mtime) or None. Size is the real one (an encrypted card file is a little bigger on the card)."""
    try:
        path, enc, _ = find(rel)
        s, m = sh(f"stat -c '%s %Y' {q(path)}", 8).split()
        return (plain_size(int(s)) if enc else int(s)), int(m)
    except Exception:
        return None


def unique_name(rel_dir: str, name: str) -> str:
    names = {f["name"] for f in listdir(rel_dir, 0)}
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    out, i = name, 2
    while out in names:
        out = f"{stem} ({i}){dot}{ext}"
        i += 1
    return out


def pick_vol(size: int) -> str:
    """The phone's own storage while it has room in its quota (faster), else the card (not for 4 GB+ on FAT32)."""
    too_big = False
    for v, _ in vols():
        if v == "card" and _card["fat32"] and size > FAT32_MAX:
            too_big = True
            continue
        if size <= room(v):
            return v
    if too_big:
        raise PhoneError("Too big for the memory card (FAT32 holds files under 4 GB) and the phone's own storage "
                         "share is full. Keep it on the PC, or format the card as exFAT.")
    raise PhoneError("Not enough space on the phone (its storage share and the memory card are full).")


def push(local, rel_dir: str, name: str, vol: str = None) -> str:
    """Copy a PC file to the phone (as a hidden .part, then renamed; encrypted when it goes to the card).
    Returns the final name (made unique)."""
    _check(rel_dir)
    size = os.path.getsize(local)
    vol = vol or pick_vol(size)
    enc = vol == "card" and ENCRYPT_CARD
    d = f"{_base(vol)}/{rel_dir}"
    sh(f"mkdir -p {q(d)}", 8)
    tmp = f"{d}/.{name}.part"
    want = enc_size(size) if enc else size
    try:
        if enc:
            _write_encrypted(local, tmp, size)
        else:
            rc, out, err = _run(["push", str(local), tmp], 120 + size / (2 * 1024 ** 2))   # card ~5 MB/s; allow 2
            if rc != 0:
                raise PhoneError((err or out).strip()[-200:] or "adb push failed")
        if sh(f"stat -c '%s' {q(tmp)}", 8).strip() != str(want):
            raise PhoneError("The copy on the phone came out the wrong size.")
    except Exception:
        try:
            sh(f"rm -f {q(tmp)}", 8)
        except Exception:
            pass
        raise
    final = unique_name(rel_dir, name)
    sh(f"mv {q(tmp)} {q(d + '/' + final + (ENC if enc else ''))}", 8)
    forget(rel_dir)
    log.info("pushed %s to the phone (%s%s, %s, %d bytes)", final, vol, ", encrypted" if enc else "", rel_dir, size)
    return final


def pull(rel: str, local) -> int:
    """Copy a phone file to the PC (decrypted). Returns its size."""
    st = stat(rel)
    if not st:
        raise PhoneError("That file isn't on the phone anymore.")
    if find(rel)[1]:
        with open(local, "wb") as f:
            for chunk in stream(rel, 0, st[0]):
                f.write(chunk)
        if os.path.getsize(local) != st[0]:
            raise PhoneError("The copy from the memory card came out the wrong size.")
        return st[0]
    timeout = 120 + st[0] / (3 * 1024 ** 2)
    rc, out, err = _run(["pull", locate(rel), str(local)], timeout)
    if rc != 0 or not os.path.exists(local) or os.path.getsize(local) != st[0]:
        raise PhoneError((err or out).strip()[-200:] or "adb pull failed")
    return st[0]


def remove(rel: str):
    try:
        path = locate(rel, True)
    except KeyError:
        return
    sh(f"rm -f {q(path)}", 10)
    forget(rel.rsplit("/", 1)[0])


def copy(rel_src: str, rel_dir: str, name: str) -> str:
    """Copy on the phone itself (inbox -> drive). Returns the final name. Between the phone's storage and the card
    the file goes through the PC, so it gets encrypted / decrypted on the way."""
    _check(rel_dir)
    src, src_enc, _ = find(rel_src)
    st = stat(rel_src)
    size = st[0] if st else 0
    vol = pick_vol(size)
    if src_enc != (vol == "card" and ENCRYPT_CARD):
        import tempfile
        fd, tmp_pc = tempfile.mkstemp(prefix="sanad-", suffix=".part")
        os.close(fd)
        try:
            pull(rel_src, tmp_pc)
            return push(tmp_pc, rel_dir, name, vol)
        finally:
            os.unlink(tmp_pc)
    d = f"{_base(vol)}/{rel_dir}"
    tmp = f"{d}/.{name}.part"
    sh(f"mkdir -p {q(d)} && cp {q(src)} {q(tmp)}", 60 + size / (2 * 1024 ** 2))
    final = unique_name(rel_dir, name)
    sh(f"mv {q(tmp)} {q(d + '/' + final + (ENC if src_enc else ''))}", 8)
    forget(rel_dir)
    return final


def clean_partials(rel_dir: str):
    """Drop .part files left by a copy that was cut off (hub restart, phone unplugged)."""
    for _, b in vols():
        try:
            sh(f"cd {q(b + '/' + rel_dir)} 2>/dev/null && rm -f .*.part; true", 10)
        except Exception:
            pass


BLOCK = 64 * 1024

# ---------------------------------------------------------------- fast reads (2026-11-26)
# adb exec-out tops out at ~10 MB/s (adb's shell service is the limit: /dev/zero is no faster), and adb pull (~37
# MB/s) can't start at an offset. An adb forward to a tiny reader on the phone gets ~33 MB/s from any offset (J6
# over USB): toybox `nc -L` runs a sh script for every connection, with the socket as its stdin/stdout. Video
# seeking, previews, thumbnails and downloads of phone files use it; adb exec-out dd stays as the fallback.
# The script answers only with this PC's key (sanad/data/phone_reader.key; on the phone a 0600 file of the shell user, so
# phone apps can't read it) and only for paths under /storage/*/Sanad/. Every answer starts with "SNRD": no magic = nothing listening (adb
# restarted, phone rebooted), so the reader is started again once, else the fallback is used for a minute.
FAST_PORT = 28765                      # on the phone, 127.0.0.1 only
FAST_DIR = "/data/local/tmp"
FAST_MAGIC = b"SNRD"
READER_KEY_FILE = PHONE_READER_KEY_FILE   # gitignored
FAST_SCRIPT = (
    'IFS=" " read -r t s b\n'
    'IFS= read -r p\n'
    'IFS= read -r k < ' + FAST_DIR + '/sanad_rd.key\n'
    '[ -n "$k" ] && [ "$t" = "$k" ] || exit 0\n'
    'case "$s$b" in ""|*[!0-9]*) exit 0;; esac\n'
    'case "$p" in */../*|*/..) exit 0;; /storage/*/Sanad/*) ;; *) exit 0;; esac\n'
    'printf SNRD\n'
    'exec dd if="$p" bs="$b" skip="$s" 2>/dev/null\n')
_fast = {"key": None, "serial": None, "port": None, "off_until": 0.0, "ok": False}
_fast_lock = threading.Lock()


class _NoFast(Exception):
    pass


def _reader_key(secrets):
    """One key per PC (READER_KEY_FILE), so the hub, tests and scripts never lock each other out."""
    try:
        k = READER_KEY_FILE.read_text(encoding="ascii").strip()
        if re.fullmatch(r"[0-9a-f]{32}", k):
            return k
    except OSError:
        pass
    k = secrets.token_hex(16)
    try:
        READER_KEY_FILE.write_text(k, encoding="ascii")
    except OSError as e:
        log.info("can't save %s: %r", READER_KEY_FILE.name, e)
    return k


def _fast_setup(restart=False):
    """Local TCP port that reaches the phone's reader (script, key, server and forward made as needed), else None."""
    import secrets
    serial = os.environ.get("ANDROID_SERIAL", "")
    with _fast_lock:
        if time.monotonic() < _fast["off_until"]:
            return None
        if _fast["port"] and _fast["serial"] == serial and not restart:
            return _fast["port"]
        try:
            if not _fast["key"]:
                _fast["key"] = _reader_key(secrets)
            sh(f"cd {FAST_DIR} && printf %s {q(FAST_SCRIPT)} > sanad_rd.sh && echo {_fast['key']} > sanad_rd.key"
               f" && chmod 600 sanad_rd.sh sanad_rd.key", 8)
            run = (f"setsid nohup nc -s 127.0.0.1 -p {FAST_PORT} -L sh {FAST_DIR}/sanad_rd.sh"
                   " </dev/null >/dev/null 2>&1 &")
            if restart:
                sh(f"pkill -f sanad_rd.sh; ({run})", 8)
            else:
                sh(f"pgrep -f sanad_rd.sh >/dev/null || ({run})", 8)
            rc, out, err = _run(["forward", "tcp:0", f"tcp:{FAST_PORT}"], 8)
            port = int(out.strip()) if rc == 0 and out.strip().isdigit() else 0
            if not port:
                raise PhoneError((err or out).strip()[:200] or "adb forward failed")
        except (PhoneError, OSError, subprocess.SubprocessError, ValueError) as e:
            _fast.update(port=None, off_until=time.monotonic() + 60)
            log.info("fast phone reads not available now (%s); using adb exec-out", e)
            return None
        _fast.update(port=port, serial=serial)
        return port


def _recv_n(s, n):
    buf = b""
    while len(buf) < n:
        b = s.recv(n - len(buf))
        if not b:
            break
        buf += b
    return buf


def _fast_read(path: str, offset: int):
    """Bytes of a phone file from `offset` to its end through the phone's reader. _NoFast if it can't be used."""
    import socket
    skip, trim = divmod(offset, BLOCK)
    s = None
    for attempt in (0, 1):
        port = _fast_setup(restart=attempt == 1)
        if not port:
            raise _NoFast()
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=10)
            s.sendall(f"{_fast['key']} {skip} {BLOCK}\n{path}\n".encode("utf-8"))
            if _recv_n(s, len(FAST_MAGIC)) == FAST_MAGIC:
                break
        except OSError:
            pass
        if s is not None:
            s.close()
            s = None
    if s is None:
        with _fast_lock:
            _fast.update(port=None, off_until=time.monotonic() + 60, ok=False)
        log.info("fast phone reads: the phone's reader doesn't answer; using adb exec-out for a minute")
        raise _NoFast()
    if not _fast["ok"]:
        _fast["ok"] = True
        log.info("fast phone reads on (adb forward to the phone's reader)")
    try:
        s.settimeout(30)
        while True:
            chunk = s.recv(256 * 1024)
            if not chunk:
                return
            if trim:
                chunk, trim = chunk[trim:], max(0, trim - len(chunk))
            if chunk:
                yield chunk
    finally:
        s.close()


def _dd_read(path: str, offset: int):
    """The same through adb exec-out + dd (toybox has no head -c): ~10 MB/s, but needs nothing on the phone."""
    skip, trim = divmod(offset, BLOCK)
    p = subprocess.Popen([str(ADB), "exec-out", f"dd if={q(path)} bs={BLOCK} skip={skip} 2>/dev/null"],
                         stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=CREATE_NO_WINDOW)
    try:
        while True:
            chunk = p.stdout.read(BLOCK * 4)
            if not chunk:
                return
            if trim:
                chunk, trim = chunk[trim:], max(0, trim - len(chunk))
            if chunk:
                yield chunk
    finally:
        if p.poll() is None:
            p.kill()
        p.stdout.close()


def _reader(path: str, offset: int):
    """Bytes of a phone file (absolute path) from `offset` to its end: the fast reader, else adb exec-out."""
    try:
        yield from _fast_read(path, offset)
    except _NoFast:
        yield from _dd_read(path, offset)


def _bytes(path: str, start: int, length: int):
    """`length` bytes from `start` (fewer only at the end of the file). A read that breaks off (adb hiccup, a busy
    phone) carries on from where it stopped, up to 3 times."""
    done = 0
    for _ in range(3):
        before = done
        g = _reader(path, start + done)
        try:
            for chunk in g:
                if len(chunk) > length - done:
                    chunk = chunk[:length - done]
                done += len(chunk)
                yield chunk
                if done >= length:
                    return
        except OSError as e:
            log.info("phone read of %s broke off at %d: %r", path.rsplit("/", 1)[-1], start + done, e)
        finally:
            g.close()
        if done == before:               # nothing new: end of the file, or the phone is gone
            return


def stream(rel: str, start: int, length: int):
    """Yield `length` bytes of a phone file from `start`.
    Card files are decrypted piece by piece, starting at the piece that holds `start`."""
    path, enc, _ = find(rel)
    if enc:
        yield from _stream_enc(path, start, length)
        return
    yield from _bytes(path, start, length)


def _stream_enc(path: str, start: int, length: int):
    i, trim = divmod(start, PIECE)
    left = length
    g = _bytes(path, i * BLK, ((trim + length + PIECE - 1) // PIECE) * BLK)
    buf = bytearray()
    try:
        while left > 0:
            while len(buf) < BLK:
                more = next(g, b"")
                if not more:
                    break
                buf += more
            blob, buf = bytes(buf[:BLK]), buf[BLK:]
            if len(blob) <= OVER:
                break
            piece = unseal(blob, i)[trim:]
            i, trim = i + 1, 0
            if len(piece) > left:
                piece = piece[:left]
            left -= len(piece)
            if piece:
                yield piece
    finally:
        g.close()
