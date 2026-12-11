"""Share shelf between the PC and the phone (2026-12-03): share.py, routes_share.py, Jarvis's "share" tool.
Everything in tmp_path; opening / showing files and the clipboard are faked (conftest.no_real_pc)."""
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from pc import actions
from routes import routes_share
from drive import share


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(share, "SHARE_DIR", tmp_path / "share")
    monkeypatch.setattr(share, "INDEX", tmp_path / "share.json")
    monkeypatch.setattr(share, "listeners", [])
    return tmp_path / "share"


@pytest.fixture
def client(shelf):
    app = FastAPI()
    app.include_router(routes_share.router)
    return TestClient(app)


def test_notes_and_files_newest_first(shelf):
    share.add_text("hello", "phone")
    p = share.new_path("photo.jpg")
    p.write_bytes(b"x" * 10)
    share.added(p, "pc")
    got = share.items()
    assert [i["kind"] for i in got] == ["file", "text"]
    assert got[0]["from"] == "pc" and got[0]["size"] == 10 and got[1]["from"] == "phone"


def test_names_are_safe_and_unique(shelf):
    a = share.new_path("../../evil.txt")
    assert a.parent == shelf and a.name == "evil.txt"
    a.write_text("1")
    assert share.new_path("evil.txt").name == "evil (2).txt"
    with pytest.raises(ValueError):
        share.new_path("..")


def test_hand_dropped_and_hand_deleted_files(shelf):
    shelf.mkdir()
    (shelf / "dropped.pdf").write_bytes(b"%PDF")
    (shelf / "half.zip.part").write_bytes(b"x")
    names = [i["name"] for i in share.items()]
    assert names == ["dropped.pdf"]
    (shelf / "dropped.pdf").unlink()
    assert share.items() == []


def test_delete_and_clear(shelf):
    t = share.add_text("a", "pc")
    p = share.new_path("b.bin")
    p.write_bytes(b"1")
    f = share.added(p, "phone")
    assert share.delete(f["id"]) and not p.exists()
    assert not share.delete("nope")
    assert share.clear() == 1 and share.get(t["id"]) is None


def test_listeners_hear_new_items(shelf):
    heard = []
    share.listeners.append(heard.append)
    share.add_text("ping", "phone")
    assert heard and heard[0]["text"] == "ping"


def test_upload_and_download(client, shelf):
    r = client.post("/api/share/upload?name=pic.png&side=phone", content=b"\x89PNG data",
                    headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200 and r.json()["item"]["from"] == "phone"
    item_id = r.json()["item"]["id"]
    got = client.get(f"/api/share/file/{item_id}")
    assert got.content == b"\x89PNG data" and got.headers["content-type"] == "image/png"
    assert "inline" in got.headers["content-disposition"]
    assert "sandbox" in got.headers["content-security-policy"] and got.headers["x-content-type-options"] == "nosniff"
    dl = client.get(f"/api/share/file/{item_id}?dl=1")
    assert "attachment" in dl.headers["content-disposition"]


def test_chunked_upload_clears_partial_when_disk_fills(client, shelf, monkeypatch):
    checks = iter([True, False])
    monkeypatch.setattr(share, "room_for", lambda size: next(checks))
    response = client.post("/api/share/upload?name=large.mp4", content=iter([b"x" * (4 * 1024 * 1024)]),
                           headers={"Content-Type": "application/octet-stream"})
    assert response.status_code == 507
    assert list(shelf.iterdir()) == []


def test_simultaneous_upload_names_are_reserved(shelf):
    first, _, a = share.reserve_upload("video.mp4")
    with a:
        second, _, b = share.reserve_upload("video.mp4")
        b.close()
    assert first.name == "video.mp4" and second.name == "video (2).mp4"


def test_html_never_shows_inline(client, shelf):
    """A received page must not run in the hub's origin (it could press buttons, read the shelf...)."""
    r = client.post("/api/share/upload?name=x.html", content=b"<script>alert(1)</script>",
                    headers={"Content-Type": "application/octet-stream"})
    item_id = r.json()["item"]["id"]
    got = client.get(f"/api/share/file/{item_id}")
    assert "attachment" in got.headers["content-disposition"]
    assert got.headers["content-type"] == "application/octet-stream"


def test_other_websites_are_refused(client):
    r = client.post("/api/share/text", json={"text": "hi"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/share/upload?name=a.txt", content=b"x", headers={"Content-Type": "text/plain"})
    assert r.status_code == 403          # a plain HTML form can't send octet-stream


def test_programs_are_only_shown_never_run(client, shelf, monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "open_path", lambda p: calls.append(("open", p)) or "opened")
    monkeypatch.setattr(actions, "reveal_path", lambda p: calls.append(("reveal", p)) or "shown")
    r = client.post("/api/share/upload?name=setup.exe", content=b"MZ", headers={"Content-Type": "application/octet-stream"})
    item_id = r.json()["item"]["id"]
    r = client.post("/api/share/open", json={"id": item_id})
    assert r.json()["ok"] and calls == [("reveal", str(shelf / "setup.exe"))]
    r = client.post("/api/share/upload?name=song.mp3", content=b"ID3", headers={"Content-Type": "application/octet-stream"})
    client.post("/api/share/open", json={"id": r.json()["item"]["id"]})
    assert calls[-1] == ("open", str(shelf / "song.mp3"))


def test_clipboard_both_ways(client, shelf):
    from jarvis import assist
    r = client.post("/api/share/clipboard", json={})
    assert r.json()["item"]["from"] == "pc"           # the faked clipboard's text is now on the shelf
    note = client.post("/api/share/text", json={"text": "from phone", "side": "phone"}).json()["item"]
    r = client.post("/api/share/copy", json={"id": note["id"]})
    assert r.json()["ok"] and assist.read_clipboard().endswith("from phone")


def test_jarvis_share_tool(shelf, monkeypatch):
    assert share.act("list") == "The share shelf is empty."
    share.add_text("the wifi password is on the fridge", "phone")
    assert "note from your phone" in share.act("list")
    assert share.act("copy_latest_note").startswith("Copied the note")
    p = share.new_path("clip.mp4")
    p.write_bytes(b"v")
    share.added(p, "phone")
    opened = []
    monkeypatch.setattr(actions, "open_path", lambda path: opened.append(path) or "Opened clip.mp4.")
    assert share.act("open_latest") == "Opened clip.mp4." and opened == [str(p)]
    assert "Cleared" in share.act("clear")


def test_hello_tells_the_phone_how_to_reach_the_pc(client, monkeypatch):
    """Sanad Pocket's LAN scan and health check (2026-12-04): app id, PC name, home + Tailscale addresses."""
    from net import ports
    from net import tailnet
    monkeypatch.setattr(routes_share, "_hello_cache", {"t": 0.0, "ts": None})
    monkeypatch.setattr(ports, "lan_ip", lambda: "192.168.100.3")
    monkeypatch.setattr(tailnet, "self_ip", lambda: "100.101.102.103")
    j = client.get("/api/share/hello").json()
    assert j["ok"] and j["app"] == "sanad" and j["api"] == 1 and j["pc"]
    assert j["lan"] == f"http://192.168.100.3:{routes_share.PORT}"
    assert j["tailscale"] == f"http://100.101.102.103:{routes_share.PORT}"


def test_pocket_seen_ignores_ordinary_browser_requests(client, monkeypatch):
    monkeypatch.setattr(routes_share, "pocket_last_seen", None)
    assert client.get("/api/share").status_code == 200
    assert routes_share.pocket_last_seen is None
    assert client.get("/api/share", headers={"User-Agent": "WebView SanadPocket/1.2"}).status_code == 200
    seen = routes_share.pocket_last_seen
    assert seen is not None
    client.get("/api/share", headers={"User-Agent": "Chrome"})
    assert routes_share.pocket_last_seen == seen


def test_hello_never_reports_a_public_or_odd_address(client, monkeypatch):
    from net import ports
    from net import tailnet
    monkeypatch.setattr(routes_share, "_hello_cache", {"t": 0.0, "ts": None})
    monkeypatch.setattr(ports, "lan_ip", lambda: "8.8.8.8")
    monkeypatch.setattr(tailnet, "self_ip", lambda: "8.8.4.4")
    j = client.get("/api/share/hello").json()
    assert j["lan"] is None and j["tailscale"] is None
    monkeypatch.setattr(routes_share, "_hello_cache", {"t": 0.0, "ts": None})
    monkeypatch.setattr(ports, "lan_ip", lambda: "")
    monkeypatch.setattr(tailnet, "self_ip", lambda: None)
    j = client.get("/api/share/hello").json()
    assert j["lan"] is None and j["tailscale"] is None


def test_hello_is_refused_to_other_websites():
    """The phone app's native probe sends no Origin (allowed); a page on another site can't read it (DNS rebinding)."""
    import server
    guard = server.SameOriginOnly(None)

    def scope(**h):
        return {"type": "http", "method": "GET", "path": "/api/share/hello",
                "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in h.items()]}
    assert guard.why_refused(scope(host="192.168.100.3:8765")) is None
    assert guard.why_refused(scope(host="evil.example:8765"))
    assert guard.why_refused(scope(host="192.168.100.3:8765", origin="https://evil.example", sec_fetch_site="cross-site"))


def test_pocket_latest_tells_the_app_which_build_the_pc_has(client, tmp_path, monkeypatch):
    import hashlib
    import json
    apk = tmp_path / "Sanad-Pocket.apk"
    monkeypatch.setattr(routes_share, "POCKET_APK", apk)
    assert client.get("/api/pocket/latest").json()["ok"] is False          # nothing built yet
    apk.write_bytes(b"PK fake apk")
    apk.with_suffix(".json").write_text(json.dumps({"version_code": 1500000, "version_name": "1.3.261204.1550"}))
    j = client.get("/api/pocket/latest", headers={"user-agent": "x SanadPocket/1.3"}).json()
    assert j == {"ok": True, "version_code": 1500000, "version_name": "1.3.261204.1550", "built": "",
                 "size": 11, "sha256": hashlib.sha256(b"PK fake apk").hexdigest(), "url": "/pocket.apk"}
    apk.write_bytes(b"PK newer apk!")                                       # a rebuild: the hash follows
    assert client.get("/api/pocket/latest").json()["sha256"] == hashlib.sha256(b"PK newer apk!").hexdigest()


def test_shelf_and_drive_are_one_place(tmp_path, monkeypatch):
    """2026-12-05, user: "make the share and the drive together". Shelf files live in Drive's folder with a private
    link until "Get link"; Drive files show on the shelf; Clear all never removes the other Drive files."""
    from drive import drive
    d = tmp_path / "drive"
    d.mkdir()
    for mod, attr, val in [(drive, "DRIVE_DIR", d), (drive, "LINKS_FILE", tmp_path / "links.json"),
                           (drive, "TRASH_DAYS", 0), (share, "SHARE_DIR", d),
                           (share, "INDEX", tmp_path / "share.json"), (share, "OLD_SHARE_DIR", tmp_path / "old")]:
        monkeypatch.setattr(mod, attr, val)
    monkeypatch.setattr(drive.phonestore, "available", lambda: False)
    monkeypatch.setattr(drive, "recycle", lambda p: p.unlink())
    (d / "report.pdf").write_bytes(b"%PDF")                       # a Drive file (uploaded as a link)
    p = share.new_path("photo.jpg")
    p.write_bytes(b"jpg")
    share.added(p, "phone")                                        # sent from the phone through the shelf
    files = {f["name"]: f for f in drive.listing("1.2.3.4", 8770)}
    assert files["photo.jpg"]["off"] and files["photo.jpg"]["from"] == "phone" and files["photo.jpg"]["sid"]
    assert not files["report.pdf"]["off"] and files["report.pdf"]["from"] == "pc"
    tok = drive._load()["photo.jpg"]["token"]
    assert drive.lookup(tok) is None                               # private: the public server refuses it
    drive.set_private("photo.jpg", False)                          # "Get link"
    assert drive.lookup(tok)[2] == "photo.jpg"
    assert {i["name"] for i in share.items() if i["kind"] == "file"} == {"photo.jpg", "report.pdf"}
    share.add_text("hello", "pc")
    share.clear()
    assert not (d / "photo.jpg").exists() and (d / "report.pdf").exists()
    assert [i["name"] for i in share.items()] == ["report.pdf"]


def test_old_shelf_files_move_into_drive(tmp_path, monkeypatch):
    from drive import drive
    d, old = tmp_path / "drive", tmp_path / "old"
    d.mkdir(), old.mkdir()
    for mod, attr, val in [(drive, "DRIVE_DIR", d), (drive, "LINKS_FILE", tmp_path / "links.json"),
                           (share, "SHARE_DIR", d), (share, "INDEX", tmp_path / "share.json"),
                           (share, "OLD_SHARE_DIR", old)]:
        monkeypatch.setattr(mod, attr, val)
    (d / "a.txt").write_text("drive")
    (old / "a.txt").write_text("shelf")
    share.INDEX.write_text('[{"id": "x1", "kind": "file", "name": "a.txt", "from": "phone", "t": 5}]', encoding="utf-8")
    assert share.migrate() == 1 and not old.exists()
    assert (d / "a (2).txt").read_text() == "shelf" and (d / "a.txt").read_text() == "drive"
    item = next(i for i in share.items() if i["id"] == "x1")
    assert item["name"] == "a (2).txt" and item["from"] == "phone" and item["shelf"]
    assert drive._load()["a (2).txt"]["off"] is True


def test_jarvis_makes_a_link_for_the_phones_file(tmp_path, monkeypatch):
    from jarvis import assist
    from drive import drive
    from net import ports
    d = tmp_path / "drive"
    d.mkdir()
    for mod, attr, val in [(drive, "DRIVE_DIR", d), (drive, "LINKS_FILE", tmp_path / "links.json"), (share, "SHARE_DIR", d),
                           (share, "INDEX", tmp_path / "share.json")]:
        monkeypatch.setattr(mod, attr, val)
    monkeypatch.setattr(drive.phonestore, "available", lambda: False)
    monkeypatch.setattr(ports, "public_ip", lambda *a: "5.6.7.8")
    copied = []
    monkeypatch.setattr(assist, "copy_to_clipboard", lambda t: copied.append(t) or "ok")
    p = share.new_path("trip.jpg")
    p.write_bytes(b"x")
    share.added(p, "phone")
    assert drive._load()["trip.jpg"]["off"]
    out = share.act("link_latest")
    assert "trip.jpg works now" in out and "5.6.7.8" in copied[0] and not drive._load()["trip.jpg"].get("off")
