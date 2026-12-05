"""Sanad Drive media helpers (2026-11-23, ideas from Immich; our own code): thumbnails, date taken, same-file checks.

- Thumbnails: small JPEGs (THUMB_PX on the short side, at most 2x that on the long side) made with ffmpeg for
  pictures (also HEIC, which browsers can't show) and a frame of videos. ffmpeg 8 turns pictures by their EXIF
  orientation itself. Cached in logs/drive_thumbs/<key>.jpg, key = hash of (where, size, mtime), so a changed
  file gets a new one; a file ffmpeg can't read gets a <key>.none marker and is not tried again.
  Phone files: ffmpeg reads them over HTTP from the hub itself (RAW_BASE = /api/admin/drive/raw, loopback only,
  random RAW_KEY per run), so it can seek like in a local file (videos keep their index at the end).
- Date taken: EXIF DateTimeOriginal (JPEG, HEIC, WebP: any "Exif\\0\\0" + TIFF block in the first 256 KB), videos:
  ffprobe creation_time. Falls back to the file's mtime. Cached in logs/drive_thumbs/meta.json by the same key.
- Same file: sha256 of whole files (cached by path + size + mtime) and a "quick" hash = sha256(size, first MB,
  last MB) that a browser can compute without reading a whole video. Callers only hash files of the same size.
"""
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import struct
import subprocess
import threading
import time
from calendar import timegm
from pathlib import Path
from urllib.parse import quote

from config import CREATE_NO_WINDOW, LOG_DIR

log = logging.getLogger("drive")

THUMB_DIR = LOG_DIR / "drive_thumbs"
META_FILE = THUMB_DIR / "meta.json"
THUMB_PX = 320
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
RAW_BASE = ""                       # server sets it: http://127.0.0.1:<hub port>/api/admin/drive/raw
RAW_KEY = secrets.token_urlsafe(18)
QUICK = 1024 * 1024                 # bytes from each end in the quick hash
PHONE_IMG_MAX = 80 * 1024 ** 2      # bigger pictures on the phone get no thumbnail (they'd stream for too long)
_gen = threading.BoundedSemaphore(2)
_lock = threading.RLock()
_meta: dict = {}
_meta_dirty = [False, 0.0]

IMG_EXT = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif", "heic", "heif", "tif", "tiff"}
VID_EXT = {"mp4", "m4v", "mov", "webm", "mkv", "ogv", "avi", "3gp", "mts", "m2ts", "wmv"}


def kind(name: str) -> str:
    """'img' / 'vid' / ''."""
    e = name.rpartition(".")[2].lower() if "." in name else ""
    return "img" if e in IMG_EXT else "vid" if e in VID_EXT else ""


def key(src_id: str, size: int, mtime: int) -> str:
    return hashlib.sha1(f"{src_id}\0{size}\0{int(mtime)}".encode("utf-8", "replace")).hexdigest()[:32]


def raw_url(rel: str) -> str:
    """Where ffmpeg reads a phone file (hub route, loopback only)."""
    return f"{RAW_BASE}?rel={quote(rel)}&k={RAW_KEY}" if RAW_BASE else ""


# ---------------------------------------------------------------- thumbnails
def _ffmpeg_thumb(inp: str, out: Path, video: bool, px: int = THUMB_PX):
    """True = made, False = this file can't have one, None = try again later (ffmpeg timed out: a busy phone)."""
    if not FFMPEG:
        return False
    s = px
    if px == THUMB_PX:
        vf = f"scale={s}:{s}:force_original_aspect_ratio=increase,crop='min(iw,{2 * s})':'min(ih,{2 * s})'"
    else:                                        # a big view (pictures the browser can't show): fit, never upscale
        vf = f"scale='min({s},iw)':'min({s},ih)':force_original_aspect_ratio=decrease"
    tmp = out.with_suffix(".tmp.jpg")
    late = False
    for seek in (["-ss", "1"], []) if video else ([],):
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *seek, "-i", inp, "-frames:v", "1",
               "-vf", vf, "-q:v", "5", "-f", "image2", "-c:v", "mjpeg", str(tmp)]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=45, stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            log.info("thumbnail: ffmpeg took too long for %s", out.name)
            late, r = True, None
        except OSError as e:
            log.info("thumbnail: ffmpeg %r", e)
            r = None
        if r is not None and r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, out)
            return True
        if late:
            break
    tmp.unlink(missing_ok=True)
    return None if late else False


def thumb(src_id: str, name: str, size: int, mtime: int, local: Path = None, rel: str = None):
    """Path of a cached JPEG thumbnail, making it now if needed. None = no thumbnail for this file.
    local: a file on this PC; rel: a phone file ("inbox/<folder>/a.jpg", read through raw_url)."""
    k = kind(name)
    if not k:
        return None
    if rel is not None and (not RAW_BASE or (k == "img" and size > PHONE_IMG_MAX)):
        return None
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    h = key(src_id, size, mtime)
    out, none = THUMB_DIR / f"{h}.jpg", THUMB_DIR / f"{h}.none"
    if out.exists():
        return out
    if none.exists():
        return None
    with _gen:                                   # at most two ffmpeg at a time
        if out.exists():
            return out
        ok = _ffmpeg_thumb(str(local) if local is not None else raw_url(rel), out, k == "vid")
    if ok is False:
        none.write_text("")
    return out if ok else None


BIG_PX = 1600
BIG_EXT = {"heic", "heif", "tif", "tiff", "avif"}   # pictures many browsers can't show: the viewer gets a JPEG


def big(src_id: str, name: str, size: int, mtime: int, local: Path = None, rel: str = None):
    """A JPEG of a picture for the viewer (at most BIG_PX), made once and cached like the thumbnails. None = can't."""
    if kind(name) != "img" or (rel is not None and not RAW_BASE):
        return None
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    h = key(src_id, size, mtime) + "b"
    out, none = THUMB_DIR / f"{h}.jpg", THUMB_DIR / f"{h}.none"
    if out.exists():
        return out
    if none.exists():
        return None
    with _gen:
        if out.exists():
            return out
        ok = _ffmpeg_thumb(str(local) if local is not None else raw_url(rel), out, False, BIG_PX)
    if ok is False:
        none.write_text("")
    return out if ok else None


def drop_thumb(src_id: str, size: int, mtime: int):
    h = key(src_id, size, mtime)
    for p in (THUMB_DIR / f"{h}.jpg", THUMB_DIR / f"{h}.none", THUMB_DIR / f"{h}b.jpg", THUMB_DIR / f"{h}b.none"):
        p.unlink(missing_ok=True)


def clean_thumbs(max_age=60 * 86400):
    """Thumbnails nobody asked for in two months go (they're remade when needed)."""
    if not THUMB_DIR.exists():
        return
    now = time.time()
    for p in THUMB_DIR.iterdir():
        try:
            if p.suffix in (".jpg", ".none") and now - p.stat().st_atime > max_age:
                p.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- date taken
def _exif_dt(tiff: bytes):
    """DateTimeOriginal (else DateTime) of a TIFF/EXIF block -> 'YYYY:MM:DD HH:MM:SS' or None."""
    if len(tiff) < 8 or tiff[:4] not in (b"II*\0", b"MM\0*"):
        return None
    e = "<" if tiff[:2] == b"II" else ">"

    def entries(off):
        if off + 2 > len(tiff):
            return
        n = struct.unpack_from(e + "H", tiff, off)[0]
        for i in range(min(n, 400)):
            p = off + 2 + i * 12
            if p + 12 > len(tiff):
                return
            yield struct.unpack_from(e + "HHI", tiff, p) + (p + 8,)

    def text(cnt, voff):
        o = struct.unpack_from(e + "I", tiff, voff)[0] if cnt > 4 else voff
        s = tiff[o:o + cnt].split(b"\0")[0].decode("ascii", "replace").strip()
        return s if re.fullmatch(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", s) and not s.startswith("0000") else None

    ifd0 = struct.unpack_from(e + "I", tiff, 4)[0]
    found = None
    for tag, typ, cnt, voff in entries(ifd0):
        if tag == 0x0132 and typ == 2:
            found = text(cnt, voff) or found
        elif tag == 0x8769:
            sub = struct.unpack_from(e + "I", tiff, voff)[0]
            for t2, ty2, c2, v2 in entries(sub):
                if t2 in (0x9003, 0x9004) and ty2 == 2:
                    got = text(c2, v2)
                    if got:
                        return got
    return found


def exif_taken(head: bytes):
    """Seconds since 1970 (taken as the PC's local time, like the camera's clock) or None."""
    i = 0
    while True:
        i = head.find(b"Exif\0\0", i)
        if i < 0:
            return None
        s = _exif_dt(head[i + 6:])
        if s:
            try:
                return int(time.mktime(time.strptime(s, "%Y:%m:%d %H:%M:%S")))
            except (ValueError, OverflowError):
                return None
        i += 6


def _video_taken(inp: str):
    if not FFPROBE:
        return None
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", inp],
                           capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        d = json.loads(r.stdout or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    tags = [{k.lower(): str(v) for k, v in t.items()}
            for t in [d.get("format", {}).get("tags", {})] + [s.get("tags", {}) for s in d.get("streams", [])]]
    return video_time(tags)


def video_time(tags):
    """Seconds since 1970 from ffprobe tags (lower-case keys). Apple's creationdate (local time + zone) first,
    then creation_time (UTC)."""
    for name in ("com.apple.quicktime.creationdate", "creation_time"):
        for t in tags:
            v = t.get(name, "")
            m = re.match(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)", v)
            if not m or v.startswith(("1970", "1904", "0000")):
                continue
            utc = timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0))
            zone = re.search(r"\d\d([+-])(\d\d):?(\d\d)$", v)
            if zone:
                return utc - (int(zone[2]) * 3600 + int(zone[3]) * 60) * (1 if zone[1] == "+" else -1)
            if v.endswith("Z") or name == "creation_time":
                return utc
            return int(time.mktime(tuple(int(x) for x in m.groups()) + (0, 0, -1)))
    return None


def _load_meta():
    if not _meta and META_FILE.exists():
        try:
            _meta.update(json.loads(META_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass


def _save_meta(force=False):
    with _lock:
        if not _meta_dirty[0] or (not force and time.time() - _meta_dirty[1] < 5):
            return
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        if len(_meta) > 50000:                   # never grows without bound: drop the oldest half
            for k in sorted(_meta, key=lambda k: _meta[k].get("at", 0))[:25000]:
                del _meta[k]
        tmp = META_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_meta), encoding="utf-8")
        os.replace(tmp, META_FILE)
        _meta_dirty[:] = [False, time.time()]


def cached_taken(src_id, size, mtime):
    """(taken, known): taken from the cache, or (mtime, False) when it hasn't been read yet."""
    with _lock:
        _load_meta()
        m = _meta.get(key(src_id, size, mtime))
    if m is None:
        return int(mtime), False
    return int(m.get("t") or mtime), True


def taken(src_id: str, name: str, size: int, mtime: int, local: Path = None, rel: str = None, read=None) -> int:
    """When the photo / video was taken (cached). read(n) -> the first n bytes (phone files)."""
    t, known = cached_taken(src_id, size, mtime)
    if known:
        return t
    k, got = kind(name), None
    try:
        if k == "img":
            if local is not None:
                with open(local, "rb") as f:
                    head = f.read(262144)
            else:
                head = read(262144) if read else b""
            got = exif_taken(head)
        elif k == "vid":
            got = _video_taken(str(local) if local is not None else raw_url(rel)) if local is not None or RAW_BASE else None
    except Exception as e:
        log.info("date taken of %s: %r", name, e)
        return int(mtime)                        # not cached: try again another time
    with _lock:
        _meta[key(src_id, size, mtime)] = {"t": got or 0, "at": int(time.time())}
        _meta_dirty[:] = [True, _meta_dirty[1]]
    _save_meta()
    return int(got or mtime)


def flush():
    _save_meta(True)


# ---------------------------------------------------------------- same file
_sha_cache: dict = {}               # (path, size, mtime) -> sha256 hex
HASH_FILE = THUMB_DIR / "hashes.json"   # phone files: {"phone:<rel>": {size, sha, quick}} noted when they arrive
_hashes: dict = {}


def _hload():
    if not _hashes and HASH_FILE.exists():
        try:
            _hashes.update(json.loads(HASH_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass


def hash_get(k: str, size: int, field: str) -> str:
    with _lock:
        _hload()
        e = _hashes.get(k)
        return (e or {}).get(field, "") if e and e.get("size") == size else ""


def hash_put(k: str, size: int, sha: str = None, quick: str = None):
    with _lock:
        _hload()
        e = _hashes.get(k)
        if not e or e.get("size") != size:
            e = _hashes[k] = {"size": size}
        if sha:
            e["sha"] = sha
        if quick:
            e["quick"] = quick
        if len(_hashes) > 50000:
            for x in list(_hashes)[:25000]:
                del _hashes[x]
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = HASH_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_hashes), encoding="utf-8")
        os.replace(tmp, HASH_FILE)


def sha256_file(p: Path) -> str:
    st = p.stat()
    k = (str(p), st.st_size, int(st.st_mtime))
    with _lock:
        if k in _sha_cache:
            return _sha_cache[k]
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    with _lock:
        if len(_sha_cache) > 20000:
            _sha_cache.clear()
        _sha_cache[k] = h.hexdigest()
    return _sha_cache[k]


def quick_of(size: int, first: bytes, last: bytes) -> str:
    """sha256 of: the size as text, a newline, the first QUICK bytes, the last QUICK bytes (the whole file once
    when it's 2 MB or smaller). The upload page computes the same with crypto.subtle."""
    h = hashlib.sha256(f"{size}\n".encode())
    h.update(first)
    if size > 2 * QUICK:
        h.update(last)
    return h.hexdigest()


def quick_file(p: Path) -> str:
    size = p.stat().st_size
    with open(p, "rb") as f:
        if size <= 2 * QUICK:
            return quick_of(size, f.read(), b"")
        first = f.read(QUICK)
        f.seek(size - QUICK)
        return quick_of(size, first, f.read(QUICK))


def quick_stream(size: int, read_at) -> str:
    """Quick hash of a file read with read_at(start, length) -> bytes (phone files)."""
    if size <= 2 * QUICK:
        return quick_of(size, read_at(0, size), b"")
    return quick_of(size, read_at(0, QUICK), read_at(size - QUICK, QUICK))
