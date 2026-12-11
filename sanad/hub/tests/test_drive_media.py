"""Drive ideas from Immich (2026-11-23): thumbnails, Photos by date taken, the trash, duplicates.
Everything runs in tmp_path: never the user's sanad/drive, inbox, links or the real phone."""
import hashlib
import shutil
import struct
import subprocess
import time

import pytest
from starlette.testclient import TestClient

from drive import drive
from drive import drive_media as media
from drive import phonestore

HAS_FFMPEG = bool(media.FFMPEG)


def exif_jpeg(when="2024:05:17 14:03:22", body=b"\xff\xd9"):
    """A tiny 'JPEG' (SOI + APP1 Exif with DateTimeOriginal) for the date parser."""
    dt = when.encode() + b"\0"
    exif_ifd = 8 + 2 + 12 + 4
    dt_off = exif_ifd + 2 + 12 + 4
    t = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 1) + struct.pack("<HHII", 0x8769, 4, 1, exif_ifd) + struct.pack("<I", 0)
    t += struct.pack("<H", 1) + struct.pack("<HHII", 0x9003, 2, len(dt), dt_off) + struct.pack("<I", 0) + dt
    app1 = b"Exif\0\0" + t
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + body


def real_jpeg(path, when=None):
    """A real picture made by ffmpeg, with an EXIF date spliced in when asked."""
    subprocess.run([media.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x480",
                    "-frames:v", "1", str(path)], check=True, stdin=subprocess.DEVNULL)
    if when:
        d = path.read_bytes()
        path.write_bytes(exif_jpeg(when, b"") + d[2:])          # SOI + our APP1, then the rest of the real JPEG


@pytest.fixture
def box(tmp_path, monkeypatch):
    """drive.* pointed at a temp folder, phone away, trash on (30 days)."""
    for attr, sub in [("DRIVE_DIR", "drive"), ("INBOX_DIR", "inbox"), ("TRASH_DIR", "drive_trash")]:
        (tmp_path / sub).mkdir()
        monkeypatch.setattr(drive, attr, tmp_path / sub)
    monkeypatch.setattr(drive, "PARTS_DIR", tmp_path / "inbox" / ".parts")
    monkeypatch.setattr(drive, "STAGE_INBOX", tmp_path / "inbox" / ".tophone")
    monkeypatch.setattr(drive, "STAGE_DRIVE", tmp_path / "drive" / ".tophone")
    monkeypatch.setattr(drive, "LINKS_FILE", tmp_path / "drive_links.json")
    monkeypatch.setattr(drive, "REQ_FILE", tmp_path / "drive_requests.json")
    monkeypatch.setattr(drive, "TRASH_FILE", tmp_path / "drive_trash.json")
    monkeypatch.setattr(drive, "SECRET_FILE", tmp_path / "drive_secret.key")
    monkeypatch.setattr(drive, "_secret_val", b"")
    monkeypatch.setattr(drive, "TRASH_DAYS", 30)
    monkeypatch.setattr(drive, "DISK_RESERVE", 0)
    monkeypatch.setattr(drive, "on_received", None)
    monkeypatch.setattr(drive, "recycle", lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink())
    monkeypatch.setattr(media, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(media, "META_FILE", tmp_path / "thumbs" / "meta.json")
    monkeypatch.setattr(media, "HASH_FILE", tmp_path / "thumbs" / "hashes.json")
    monkeypatch.setattr(media, "_meta", {})
    monkeypatch.setattr(media, "_hashes", {})
    monkeypatch.setattr(media, "_sha_cache", {})
    monkeypatch.setattr(phonestore, "available", lambda force=False: False)
    monkeypatch.setattr(phonestore, "vols", lambda: [])
    return tmp_path


def shared(name="Trip"):
    rid, r = drive.req_create(name, 7, 0, "pc", True, "")
    return rid, r, f"/u/{r['token']}"


def client():
    return TestClient(drive.build_app())


H = {"X-Sanad": "1"}


def put(c, base, name, data, path="", uid=None, extra=""):
    uid = uid or hashlib.sha1(name.encode() + data[:64]).hexdigest()[:24]
    q = f"?id={uid}&name={name}&offset=0&total={len(data)}" + (f"&path={path}" if path else "") + extra
    return c.post(base + "/put" + q, content=data).json()


# ---------------------------------------------------------------- date taken
def test_exif_date_and_video_tags():
    want = int(time.mktime(time.strptime("2024:05:17 14:03:22", "%Y:%m:%d %H:%M:%S")))
    assert media.exif_taken(exif_jpeg()) == want
    assert media.exif_taken(b"no exif here") is None
    assert media.exif_taken(exif_jpeg("0000:00:00 00:00:00")) is None          # cameras with no clock set
    # HEIC keeps the same Exif block inside its item data: any "Exif\0\0" + TIFF in the head counts
    assert media.exif_taken(b"\0\0\0\x18ftypheic" + b"x" * 300 + exif_jpeg()[4:]) == want
    utc = 1715954602                                                          # 2024-05-17 14:03:22 UTC
    assert media.video_time([{"creation_time": "2024-05-17T14:03:22.000000Z"}]) == utc
    assert media.video_time([{"com.apple.quicktime.creationdate": "2024-05-17T17:03:22+0300"},
                             {"creation_time": "2030-01-01T00:00:00Z"}]) == utc   # Apple's local time + zone wins
    assert media.video_time([{"creation_time": "1970-01-01T00:00:00Z"}]) is None


def test_quick_hash_matches_whole_small_files():
    small = b"abc" * 100
    assert media.quick_of(len(small), small, b"") == hashlib.sha256(f"{len(small)}\n".encode() + small).hexdigest()
    big = bytes(range(256)) * 20000                                            # 5 MB: first + last MB only
    want = hashlib.sha256(f"{len(big)}\n".encode() + big[:media.QUICK] + big[-media.QUICK:]).hexdigest()
    assert media.quick_stream(len(big), lambda s, n: big[s:s + n]) == want


# ---------------------------------------------------------------- thumbnails + photos
@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_thumbnails_and_photos_view(box):
    rid, r, base = shared()
    folder = box / "inbox" / r["folder"]
    (folder / "2024").mkdir()
    real_jpeg(folder / "2024" / "beach.jpg", "2024:05:17 14:03:22")
    real_jpeg(folder / "new.jpg")
    (folder / "notes.txt").write_text("hi")
    c = client()
    t = c.get(base + "/t/2024/beach.jpg")
    assert t.status_code == 200 and t.headers["content-type"] == "image/jpeg" and t.content[:2] == b"\xff\xd8"
    assert "max-age" in t.headers["cache-control"]
    assert len(list((box / "thumbs").glob("*.jpg"))) == 1                       # cached
    assert c.get(base + "/t/2024/beach.jpg").content == t.content
    assert c.get(base + "/t/notes.txt").status_code == 404                     # no thumbnail: the page shows its tile
    assert c.get(base + "/t/../drive_links.json").status_code == 404
    assert c.get(base + "/t/nope.jpg").status_code == 404
    ph = c.get(base + "/photos").json()
    assert ph["ok"] and not ph["pending"]
    assert [x["path"] for x in ph["items"]] == ["new.jpg", "2024/beach.jpg"]  # newest taken first, sub-folders too
    assert ph["items"][1]["taken"] == int(time.mktime(time.strptime("2024:05:17 14:03:22", "%Y:%m:%d %H:%M:%S")))
    # a download link's thumbnail: /d/<token>?t=1
    shutil.copy(folder / "new.jpg", box / "drive" / "pic.jpg")
    _, _, links = drive.sync()
    d = c.get(f"/d/{links['pic.jpg']['token']}?t=1")
    assert d.status_code == 200 and d.content[:2] == b"\xff\xd8"
    assert drive._load()["pic.jpg"]["downloads"] == 0                         # thumbnails don't count as downloads


def test_photos_needs_a_shared_folder(box):
    rid, r = drive.req_create("Only uploads", 7, 0, "pc", False, "")
    c = client()
    assert c.get(f"/u/{r['token']}/photos").status_code == 404
    assert c.get(f"/u/{r['token']}/t/x.jpg").status_code == 404


def test_broken_picture_is_not_tried_twice(box, monkeypatch):
    rid, r, base = shared()
    (box / "inbox" / r["folder"] / "bad.jpg").write_bytes(b"not a picture")
    calls = []
    monkeypatch.setattr(media, "_ffmpeg_thumb", lambda *a: calls.append(a) or False)
    c = client()
    assert c.get(base + "/t/bad.jpg").status_code == 404
    assert c.get(base + "/t/bad.jpg").status_code == 404
    assert len(calls) == 1


# ---------------------------------------------------------------- trash
def test_shared_folder_delete_goes_to_trash_and_comes_back(box):
    rid, r, base = shared()
    folder = box / "inbox" / r["folder"]
    (folder / "a").mkdir()
    (folder / "a" / "x.txt").write_text("one")
    (folder / "y.txt").write_text("two!")
    drive._recount(rid)
    c = client()
    res = c.post(base + "/del?path=y.txt", headers=H).json()
    assert res["ok"] and len(res["undo"]) == 12
    assert not (folder / "y.txt").exists() and (box / "drive_trash" / res["undo"] / "y.txt").read_text() == "two!"
    assert drive._rload()[rid]["files"] == 1                                   # trashed files don't fill the link
    tr = c.get(base + "/trash").json()["items"]
    assert [(x["name"], x["path"], x["size"]) for x in tr] == [("y.txt", "y.txt", 4)]
    assert c.post(base + "/restore?id=" + res["undo"]).status_code == 400      # needs the page's header
    assert c.post(base + "/restore?id=" + res["undo"], headers=H).json()["ok"]
    assert (folder / "y.txt").read_text() == "two!" and not c.get(base + "/trash").json()["items"]
    # a folder, and a restore whose name was taken meanwhile
    tid = c.post(base + "/del?path=a", headers=H).json()["undo"]
    (folder / "a").mkdir()
    assert c.post(base + "/restore?id=" + tid, headers=H).json()["ok"]
    assert (folder / "a (2)" / "x.txt").read_text() == "one"
    # another link can't see or restore it
    rid2, r2, base2 = shared("Other")
    tid = c.post(base + "/del?path=y.txt", headers=H).json()["undo"]
    assert not c.get(base2 + "/trash").json()["items"]
    assert c.post(base2 + "/restore?id=" + tid, headers=H).status_code == 404
    # a closed link can't delete or restore
    drive.req_set(rid, open=False)
    assert c.post(base + "/restore?id=" + tid, headers=H).status_code == 404


def test_trash_off_deletes_at_once(box, monkeypatch):
    monkeypatch.setattr(drive, "TRASH_DAYS", 0)
    rid, r, base = shared()
    (box / "inbox" / r["folder"] / "y.txt").write_text("two")
    res = client().post(base + "/del?path=y.txt", headers=H).json()
    assert res["ok"] and res["undo"] == "" and not drive._tload()


def test_drive_item_keeps_its_link_through_the_trash(box):
    (box / "drive" / "doc.pdf").write_bytes(b"%PDF-1.4 hello")
    _, _, links = drive.sync()
    token = links["doc.pdf"]["token"]
    drive.set_pin("doc.pdf", "1234")
    drive.delete("doc.pdf")
    assert not (box / "drive" / "doc.pdf").exists() and drive.lookup(token) is None
    (tid, e), = drive._tload().items()
    assert e["what"] == "drive" and e["link"]["token"] == token
    assert "same link" in drive.trash_restore(tid)
    assert drive.lookup(token)[2] == "doc.pdf" and drive._load()["doc.pdf"]["pin"] == "1234"
    assert not drive._tload() and not (box / "drive_trash" / tid).exists()


def test_deleted_shared_folder_comes_back_with_its_link(box):
    rid, r, base = shared()
    (box / "inbox" / r["folder"] / "x.txt").write_text("x")
    drive.req_delete(rid)
    assert drive.req_lookup(r["token"]) is None and not (box / "inbox" / r["folder"]).exists()
    (tid, e), = drive._tload().items()
    assert e["what"] == "share"
    with pytest.raises(KeyError):                                              # a link can't restore it
        drive.trash_restore(tid, rid)
    drive.trash_restore(tid)
    assert drive.req_lookup(r["token"])[0] == rid
    assert (box / "inbox" / r["folder"] / "x.txt").read_text() == "x"


def test_trash_purge_and_auto_empty(box):
    rid, r, base = shared()
    for n in ("old.txt", "new.txt"):
        (box / "inbox" / r["folder"] / n).write_text(n)
    old = drive.req_remove(rid, "old.txt")
    new = drive.req_remove(rid, "new.txt")
    t = drive._tload()
    t[old]["deleted"] -= 31 * 86400
    drive._tsave(t)
    (box / "drive_trash" / "stray").mkdir()                                    # a crash left a folder with no record
    import os
    os.utime(box / "drive_trash" / "stray", (time.time() - 2 * 86400,) * 2)
    assert drive.trash_empty(only_old=True) == 1
    assert set(drive._tload()) == {new} and not (box / "drive_trash" / old).exists()
    assert not (box / "drive_trash" / "stray").exists()
    drive.trash_purge(new)
    assert not drive._tload() and not (box / "drive_trash" / new).exists()
    with pytest.raises(KeyError):
        drive.trash_purge(new)


def test_restore_into_a_deleted_shared_folder_says_why(box):
    rid, r, base = shared()
    (box / "inbox" / r["folder"] / "x.txt").write_text("x")
    tid = drive.req_remove(rid, "x.txt")
    drive.req_delete(rid)
    with pytest.raises(ValueError):
        drive.trash_restore(tid)


# ---------------------------------------------------------------- duplicates
def test_same_upload_is_not_kept_twice(box):
    rid, r, base = shared()
    c = client()
    data = b"holiday video bytes " * 5000
    first = put(c, base, "clip.mp4", data)
    assert first["done"] and first["name"] == "clip.mp4" and "dup" not in first
    again = put(c, base, "clip copy.mp4", data, path="Sub")
    assert again["done"] and again["dup"] == "clip.mp4"
    assert not (box / "inbox" / r["folder"] / "Sub").exists()
    assert not list((box / "inbox" / ".parts").glob("*"))                       # the part was dropped
    other = put(c, base, "other.mp4", data[:-1] + b"!")                         # same size, different bytes
    assert other["done"] and "dup" not in other
    kept = put(c, base, "keep.mp4", data, extra="&dup=keep")                    # "Send anyway"
    assert kept["name"] == "keep.mp4" and "dup" not in kept
    # before sending: the page asks with the quick hash
    q = media.quick_of(len(data), data, b"")
    res = c.post(base + "/has", json={"files": [{"size": len(data), "q": q}, {"size": 5, "q": "0" * 64}]}, headers=H).json()
    assert res["have"][0] in ("clip.mp4", "keep.mp4") and res["have"][1] == ""
    assert c.post(base + "/has", json={"files": [{"size": 1, "q": "../x"}]}, headers=H).status_code == 400
    assert c.post(base + "/has", json={"files": []}).status_code == 400           # needs the page's header


def test_upload_only_link_hides_names_of_duplicates(box):
    rid, r = drive.req_create("Drop box", 7, 0, "pc", False, "")
    base, c, data = f"/u/{r['token']}", client(), b"z" * 3000
    put(c, base, "a.bin", data)
    assert put(c, base, "b.bin", data)["dup"] == "*"
    q = media.quick_of(len(data), data, b"")
    assert c.post(base + "/has", json={"files": [{"size": len(data), "q": q}]}, headers=H).json()["have"] == ["*"]


def test_admin_upload_duplicate_found(box):
    (box / "drive" / "a.zip").write_bytes(b"same" * 100)
    (box / "drive" / "b.zip").write_bytes(b"same" * 100)
    (box / "drive" / "c.zip").write_bytes(b"diff" * 100)
    assert drive.drive_same(box / "drive" / "b.zip") == "a.zip"
    assert drive.drive_same(box / "drive" / "c.zip") == ""


# ---------------------------------------------------------------- phone side (adb faked)
def test_phone_walk_and_move_commands(monkeypatch):
    monkeypatch.setattr(phonestore, "vols", lambda: [("int", "/s/int/Sanad"), ("card", "/s/card/Sanad")])
    out = "#int\n12/1700000000/./a.jpg\n7/1700000001/./Trip/b.mp4\n#card\n%d/1700000002/./c.jpg.senc\n" % phonestore.enc_size(100)
    sent = []
    monkeypatch.setattr(phonestore, "sh", lambda cmd, timeout=20: sent.append(cmd) or out)
    files = phonestore.walk("inbox/Trip")
    assert [(f["path"], f["size"], f["vol"]) for f in files] == [("a.jpg", 12, "int"), ("Trip/b.mp4", 7, "int"), ("c.jpg", 100, "card")]
    assert "! -path '*/.*'" in sent[0]                                          # hidden files / .trash never listed
    sent.clear()
    monkeypatch.setattr(phonestore, "sh", lambda cmd, timeout=20: sent.append(cmd) or ("__mv" if "/s/int/" in cmd else ""))
    phonestore.move("inbox/Trip/a.jpg", ".trash/abc/a.jpg")
    assert len(sent) == 2 and "mv '/s/int/Sanad/inbox/Trip/a.jpg' '/s/int/Sanad/.trash/abc/a.jpg'" in sent[0]
    assert "'/s/card/Sanad/inbox/Trip/a.jpg.senc' '/s/card/Sanad/.trash/abc/a.jpg.senc'" in sent[1]
    monkeypatch.setattr(phonestore, "sh", lambda cmd, timeout=20: "")
    with pytest.raises(KeyError):
        phonestore.move("inbox/Trip/gone.jpg", ".trash/abc/gone.jpg")
    with pytest.raises(phonestore.PhoneError):
        phonestore.move("inbox", ".trash/abc/inbox")
    with pytest.raises(phonestore.PhoneError):
        phonestore.move("inbox/../x", ".trash/x")


def test_phone_shared_folder_trash_and_hash_index(box, monkeypatch):
    """A phone shared folder: deletes become a move into Sanad/.trash/<id>/, the restore moves it back."""
    files = {"inbox/Trip/a.jpg": 10}
    moves = []
    monkeypatch.setattr(phonestore, "available", lambda force=False: True)
    monkeypatch.setattr(phonestore, "scan", lambda rel, max_age=3.0: (
        [], [{"name": p.rpartition("/")[2], "size": s, "mtime": 1, "vol": "int"} for p, s in files.items() if p.rpartition("/")[0] == rel]))
    monkeypatch.setattr(phonestore, "walk", lambda rel: [
        {"path": p[len(rel) + 1:], "name": p.rpartition("/")[2], "size": s, "mtime": 1, "vol": "int"}
        for p, s in files.items() if p.startswith(rel + "/")])
    monkeypatch.setattr(phonestore, "du", lambda rel: (sum(files.values()), len(files)))

    def move(a, b):
        moves.append((a, b))
        files[b] = files.pop(a)
    monkeypatch.setattr(phonestore, "move", move)
    rid, r = drive.req_create("Trip", 7, 0, "phone", True, "")
    tid = drive.req_remove(rid, "a.jpg")
    assert moves == [("inbox/Trip/a.jpg", f".trash/{tid}/a.jpg")]
    drive.trash_restore(tid, rid)
    assert moves[-1] == (f".trash/{tid}/a.jpg", "inbox/Trip/a.jpg") and "inbox/Trip/a.jpg" in files
    # the sha noted when the file reached the phone finds the duplicate without reading the phone
    media.hash_put("phone:inbox/Trip/a.jpg", 10, sha="ab" * 32)
    assert drive.req_same(rid, drive._rget(drive._rload(), rid), 10, sha="ab" * 32) == "a.jpg"
    assert drive.req_same(rid, drive._rget(drive._rload(), rid), 10, sha="cd" * 32) == ""


def test_phone_raw_range(monkeypatch):
    from starlette.requests import Request
    data = bytes(range(200))
    monkeypatch.setattr(phonestore, "stat", lambda rel: (len(data), 1) if rel == "inbox/T/v.mp4" else None)
    monkeypatch.setattr(phonestore, "stream", lambda rel, s, n: iter([data[s:s + n]]))

    def req(rng=""):
        return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                        "headers": [(b"range", rng.encode())] if rng else []})
    res = drive.phone_raw(req("bytes=10-19"), "inbox/T/v.mp4")
    assert res.status_code == 206 and res.headers["content-range"] == "bytes 10-19/200"
    assert drive.phone_raw(req(), "inbox/T/nope.mp4").status_code == 404
    assert drive.phone_raw(req("bytes=500-"), "inbox/T/v.mp4").status_code == 416
