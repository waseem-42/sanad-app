"""The public share server: the plain-HTTP port once HTTPS is on (Let's Encrypt check, redirect), and unfinished uploads."""
import asyncio

from drive import drive
from drive import tls_ip


def call(app, path, client, qs=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)
    scope = {"type": "http", "path": path, "query_string": qs, "client": (client, 5555), "method": "GET", "headers": []}
    asyncio.run(app(scope, receive, send))
    start = sent[0]
    return start["status"], dict(start.get("headers", [])), b"".join(m.get("body", b"") for m in sent[1:])


async def inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"file"})


def test_http_front(monkeypatch):
    app = drive.HttpFront(inner)
    monkeypatch.setitem(drive.TLS, "on", True)
    monkeypatch.setitem(drive.TLS, "ip", "51.0.0.1")
    st, h, _ = call(app, "/d/abc", "93.1.2.3", b"p=1")
    assert st == 308 and h[b"location"] == b"https://51.0.0.1/d/abc?p=1"
    assert call(app, "/d/abc", "192.168.100.3")[2] == b"file"          # LAN (admin previews) not redirected
    monkeypatch.setitem(tls_ip.pending, "tok", "tok.thumb")
    assert call(app, "/.well-known/acme-challenge/tok", "3.4.5.6")[2] == b"tok.thumb"
    assert call(app, "/.well-known/acme-challenge/nope", "3.4.5.6")[0] == 404
    monkeypatch.setitem(drive.TLS, "on", False)
    assert call(app, "/d/abc", "93.1.2.3")[2] == b"file"                 # HTTPS off: plain http as before


def test_links_follow_https(monkeypatch):
    monkeypatch.setitem(drive.TLS, "on", True)
    monkeypatch.setitem(drive.TLS, "ip", "51.0.0.1")
    assert drive.link("51.0.0.1", 8770, "t", "x") == "https://51.0.0.1/d/t"
    assert drive.link("51.0.0.2", 8770, "t", "x") == "http://51.0.0.2:8770/d/t"     # IP changed: until renewed


def test_unfinished_uploads_listed_and_cleaned(tmp_path, monkeypatch):
    """An upload cut off when the page closed is offered again (partials) and dropped after a week."""
    import json
    import os
    import time
    monkeypatch.setattr(drive, "PARTS_DIR", tmp_path)
    part = tmp_path / "r1_aaaaaaaaaaaaaaaa.part"
    part.write_bytes(b"x" * 300)
    drive.part_meta(part).write_text(json.dumps({"name": "v.mp4", "path": "Trip", "total": 1000}))
    (tmp_path / "r2_bbbbbbbbbbbbbbbb.part").write_bytes(b"y")              # another link's: not listed
    (tmp_path / "r1_cccccccccccccccc.json").write_text("{}")               # its .part is gone
    assert drive.partials("r1") == [{"id": "aaaaaaaaaaaaaaaa", "name": "v.mp4", "path": "Trip", "total": 1000,
                                     "have": 300, "at": int(part.stat().st_mtime)}]
    drive.clean_parts()
    assert part.exists() and not (tmp_path / "r1_cccccccccccccccc.json").exists()
    old = time.time() - 8 * 86400
    os.utime(part, (old, old))
    drive.clean_parts()
    assert not part.exists() and not drive.part_meta(part).exists()


def _put_app(tmp_path, monkeypatch, max_bytes=1000):
    from starlette.testclient import TestClient
    monkeypatch.setattr(drive, "PARTS_DIR", tmp_path / "parts")
    monkeypatch.setattr(drive, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(drive, "DISK_RESERVE", 0)
    r = {"name": "Trip", "token": "tok", "folder": "trip", "max_bytes": max_bytes, "bytes": 0, "open": True}
    monkeypatch.setattr(drive, "req_lookup", lambda token, closed_ok=False: ("r1", r) if token == "tok" else None)
    return TestClient(drive.build_app())


def test_uploads_started_together_share_the_quota(tmp_path, monkeypatch):
    """Each upload reserves its declared size when it starts, so two at once can't both take the whole quota
    (before 2026-11-24 only bytes already received counted, and later chunks were never re-checked)."""
    c = _put_app(tmp_path, monkeypatch)
    a, b = "a" * 16, "b" * 16
    res = c.post(f"/u/tok/put?id={a}&name=x.bin&offset=0&total=1000", content=b"x" * 10)
    assert res.status_code == 200 and res.json()["have"] == 10
    res = c.post(f"/u/tok/put?id={b}&name=y.bin&offset=0&total=1000", content=b"y" * 10)
    assert res.status_code == 413 and res.json()["left"] == 0
    assert drive.req_left("r1", {"max_bytes": 1000}) == 0


def test_resumed_upload_keeps_its_reserved_size(tmp_path, monkeypatch):
    c = _put_app(tmp_path, monkeypatch, max_bytes=0)
    a = "a" * 16
    assert c.post(f"/u/tok/put?id={a}&name=x.bin&offset=0&total=100", content=b"x" * 10).status_code == 200
    res = c.post(f"/u/tok/put?id={a}&name=x.bin&offset=10&total=100000000000", content=b"x" * 10)
    assert res.status_code == 400
    assert (tmp_path / "parts" / f"r1_{a}.part").stat().st_size == 10
    assert c.post(f"/u/tok/put?id={a}&name=x.bin&offset=10&total=100", content=b"x" * 10).json()["have"] == 20


def test_safe_name_avoids_windows_devices():
    assert drive.safe_name("CON") == "_CON"
    assert drive.safe_name("nul.txt") == "_nul.txt"
    assert drive.safe_name("com1.jpg") == "_com1.jpg"
    assert drive.safe_name("console.txt") == "console.txt"
    assert drive.safe_name("photo. ") == "photo"


def test_folder_colors_kept_through_trash(tmp_path, monkeypatch):
    """The public page's folder colours: saved per shared folder, listed with the folder, and a deleted folder
    comes back from the trash with its colours (its sub-folders' too)."""
    import pytest
    for k, v in {"INBOX_DIR": tmp_path / "inbox", "REQ_FILE": tmp_path / "req.json", "TRASH_DIR": tmp_path / "trash",
                 "TRASH_FILE": tmp_path / "trash.json", "STAGE_INBOX": tmp_path / "inbox" / ".tophone"}.items():
        monkeypatch.setattr(drive, k, v)
    monkeypatch.setattr(drive, "TRASH_DAYS", 30)
    rid, r = drive.req_create("Trip")
    drive.req_mkdir(rid, "", "Day 1")
    drive.req_mkdir(rid, "Day 1", "Beach")
    assert drive.req_color(rid, "Day 1", "Blue") == "blue"
    drive.req_color(rid, "Day 1/Beach", "pink")
    r = drive._rload()[rid]
    assert drive.req_list(rid, r)[0] == [{"name": "Day 1", "mtime": drive.req_list(rid, r)[0][0]["mtime"], "color": "blue"}]
    with pytest.raises(ValueError):
        drive.req_color(rid, "Day 1", "chartreuse")
    with pytest.raises(KeyError):
        drive.req_color(rid, "Nope", "red")
    tid = drive.req_remove(rid, "Day 1")
    assert "colors" not in drive._rload()[rid]
    drive.trash_restore(tid, rid)
    assert drive._rload()[rid]["colors"] == {"Day 1": "blue", "Day 1/Beach": "pink"}
    drive.req_color(rid, "Day 1", "")
    assert drive._rload()[rid]["colors"] == {"Day 1/Beach": "pink"}


def test_admin_preview_finds_private_shelf_files(tmp_path, monkeypatch):
    """2026-12-05: a screenshot sent from the phone (private link, "off") said "Preview unavailable" in /admin.
    /admin's own preview (GET /api/admin/drive/view) reads the file itself; the public lookup still refuses it."""
    (tmp_path / "shot.png").write_bytes(b"\x89PNG")
    links = {"shot.png": {"token": "t" * 20, "off": True}, "../evil.txt": {"token": "e" * 20}}
    monkeypatch.setattr(drive, "DRIVE_DIR", tmp_path)
    monkeypatch.setattr(drive, "_load", lambda: links)
    assert drive.lookup("t" * 20) is None                    # still private for the outside world
    assert drive.own_file("shot.png") == tmp_path / "shot.png"
    assert drive.own_file("nope.png") is None and drive.own_file("../evil.txt") is None
    phone = drive.own_file(drive.PHONE + "clip.mp4") if links.setdefault(drive.PHONE + "clip.mp4", {}) == {} else None
    assert isinstance(phone, drive.PhoneItem) and phone.rel == "drive/clip.mp4"
