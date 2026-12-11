"""/admin -> Files "Download" (GET /api/share/download?key=): any Drive file as an attachment with its real name,
never counted as a public download, nothing outside the Drive folder."""
from fastapi import FastAPI
from starlette.testclient import TestClient

from drive import drive
from routes import routes_share


def make_client():
    app = FastAPI()
    app.include_router(routes_share.router)
    return TestClient(app)


def test_download_private_and_linked_files(tmp_path, monkeypatch):
    (tmp_path / "shot é.png").write_bytes(b"\x89PNG-data")
    (tmp_path / "note.txt").write_bytes(b"hello")
    links = {"shot é.png": {"token": "t" * 20, "off": True, "downloads": 3},
             "note.txt": {"token": "n" * 20, "downloads": 5}, "../evil.txt": {"token": "e" * 20}}
    monkeypatch.setattr(drive, "DRIVE_DIR", tmp_path)
    monkeypatch.setattr(drive, "_load", lambda: links)
    c = make_client()
    r = c.get("/api/share/download", params={"key": "shot é.png"})
    assert r.status_code == 200 and r.content == b"\x89PNG-data"
    assert r.headers["content-disposition"].startswith("attachment")
    assert "UTF-8''sh" in r.headers["content-disposition"] or "shot" in r.headers["content-disposition"]
    r = c.get("/api/share/download", params={"key": "note.txt"})
    assert r.content == b"hello" and "note.txt" in r.headers["content-disposition"]
    assert links["note.txt"]["downloads"] == 5 and links["shot é.png"]["downloads"] == 3   # public counters untouched


def test_download_refuses_outside_the_drive_folder(tmp_path, monkeypatch):
    (tmp_path.parent / "secret.txt").write_text("no")
    monkeypatch.setattr(drive, "DRIVE_DIR", tmp_path)
    monkeypatch.setattr(drive, "_load", lambda: {"../secret.txt": {"token": "s" * 20}})
    c = make_client()
    for key in ("../secret.txt", "nope.txt", "", "C:/Windows/win.ini"):
        assert c.get("/api/share/download", params={"key": key}).status_code == 404


def test_download_phone_file_gets_a_name(monkeypatch):
    from starlette.responses import Response
    key = drive.PHONE + "clip.mp4"
    monkeypatch.setattr(drive, "_load", lambda: {key: {"token": "p" * 20}})
    monkeypatch.setattr(drive, "phone_raw", lambda request, rel: Response(b"video", media_type="application/octet-stream"))
    r = make_client().get("/api/share/download", params={"key": key})
    assert r.content == b"video"
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''clip.mp4"
