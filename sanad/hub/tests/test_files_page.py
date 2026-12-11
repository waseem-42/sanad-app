"""The simplified Files page (2026-12-07, the user's Files Q&A): one drop zone where every upload is private until
Get link (and on the shelf, so Sanad Pocket sees it), phone uploads private too, shared folders that never expire.
Everything in tmp_path; nothing touches the real Drive folder or the phone."""
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from drive import drive
import server  # noqa: F401  (routes_net needs server imported first)
from routes import routes_net
from drive import share


@pytest.fixture
def box(tmp_path, monkeypatch):
    d = tmp_path / "drive"
    d.mkdir()
    for mod, attr, val in [(drive, "DRIVE_DIR", d), (drive, "LINKS_FILE", tmp_path / "links.json"),
                           (drive, "REQ_FILE", tmp_path / "reqs.json"), (drive, "INBOX_DIR", tmp_path / "inbox"),
                           (share, "SHARE_DIR", d), (share, "INDEX", tmp_path / "share.json"),
                           (share, "listeners", [])]:
        monkeypatch.setattr(mod, attr, val)
    monkeypatch.setattr(drive.phonestore, "available", lambda: False)
    return d


@pytest.fixture
def client(box):
    app = FastAPI()
    app.include_router(routes_net.router)
    return TestClient(app)


def upload(client, name, body, private):
    return client.post(f"/api/admin/drive/upload?name={name}" + ("&private=1" if private else ""), content=body,
                       headers={"Content-Type": "application/octet-stream"})


def test_drop_zone_uploads_are_private_and_on_the_shelf(client, box):
    r = upload(client, "plan.pdf", b"%PDF-1", True)
    assert r.status_code == 200 and r.json()["name"] == "plan.pdf"
    assert drive._load()["plan.pdf"]["off"] is True                       # no public link until Get link
    tok = drive._load()["plan.pdf"]["token"]
    assert drive.lookup(tok) is None
    item = next(i for i in share.items() if i.get("name") == "plan.pdf")
    assert item["shelf"] and item["from"] == "pc"                         # Sanad Pocket lists it


def test_upload_without_private_keeps_the_old_live_link(client, box):
    assert upload(client, "open.txt", b"hello", False).status_code == 200
    files = {f["name"]: f for f in drive.listing("1.2.3.4", 8770)}
    assert not files["open.txt"]["off"]


def test_a_phone_upload_can_start_private():
    """_enqueue_drive_upload(private=True) turns the link off right after the copy; only that path may create a
    phone file's entry (a bogus phone key from a page stays a KeyError)."""
    links = {}
    key = drive.PHONE + "clip.mp4"
    with pytest.MonkeyPatch.context() as m:
        m.setattr(drive, "_load", lambda: links)
        m.setattr(drive, "_save", lambda x: None)
        with pytest.raises(KeyError):
            drive.set_private(key, True)
        drive.set_private(key, True, new_phone=True)
    assert links[key]["off"] is True and links[key]["token"]


def test_shared_folders_never_expire(box):
    rid, r = drive.req_create("Trip photos")
    assert r["expires"] == 0                                              # the default is no end date
    old, _ = drive.req_create("Old one", 7)                               # made before 2026-12-07 with an end date
    assert drive._rload()[old]["expires"] > 0
    assert drive.req_never_expire() == 1                                  # startup clears every end date
    assert all(not x["expires"] for x in drive._rload().values())
    assert drive.req_never_expire() == 0                                  # nothing left to change
