"""The hub never crashes on bad or missing data from the phone panel, /admin, Pocket or a script (2026-12-06).

Every endpoint in server / routes_admin / routes_net / routes_share / routes_remote answers junk with a 4xx and a
clear text, never a 500; /ws/ui, /ws/admin and /ws/remote ignore bad frames and keep going; a broadcast to a dead or
stuck page never raises or holds up the others. Nothing here acts on the PC: conftest.no_real_pc fakes every real
effect, settings / buttons / history / the shelf are faked or point at tmp_path, and every body sent is one the hub
must refuse BEFORE it does anything."""
import asyncio
import json
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.testclient import TestClient

from phone import pcaudio
from pc import remote_view
import server
from routes import routes_admin
from routes import routes_net
from routes import routes_phone
from routes import routes_remote
from routes import routes_share
from drive import share


# ------------------------------------------------------------------ a test app with the hub's real routes + guards
def make_app() -> FastAPI:
    app = FastAPI()
    for exc, handler in server.ERROR_HANDLERS.items():
        app.add_exception_handler(exc, handler)
    app.add_middleware(server.TextFramesOnly)
    for mod in (routes_phone, routes_admin, routes_net, routes_share, routes_remote):
        app.include_router(mod.router)
    return app


@pytest.fixture
def hub(monkeypatch, tmp_path):
    """The real server module, with every file it could write pointed away from the user's own."""
    saved = []
    monkeypatch.setattr(server, "save_settings", lambda s: saved.append(json.dumps(s, default=str)))
    monkeypatch.setattr(server.ui, "clients", set())
    monkeypatch.setattr(server.ui, "admins", set())
    monkeypatch.setattr(server.ui, "history", deque(maxlen=150))
    monkeypatch.setattr(server.ui, "_save_history_soon", lambda: None)     # never the real history.json
    monkeypatch.setattr(server.ui, "_idle_dimmed", False)                  # a page connecting never dims the phone
    monkeypatch.setattr(routes_admin, "BUTTONS_FILE", tmp_path / "buttons.json")
    monkeypatch.setattr(share, "SHARE_DIR", tmp_path / "share")
    monkeypatch.setattr(share, "INDEX", tmp_path / "share.json")
    monkeypatch.setattr(share, "listeners", [])
    return SimpleNamespace(saved=saved)


@pytest.fixture
def client(hub):
    # raise_server_exceptions (the default): any 500 makes the test fail with the traceback
    with TestClient(make_app(), client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8765") as c:
        yield c


def test_the_real_app_keeps_its_guards_and_gets_the_error_answers():
    kinds = [m.cls for m in server.app.user_middleware]
    for guard in (server.LanOnly, server.LoopbackOnly, server.SameOriginOnly, server.TextFramesOnly):
        assert guard in kinds
    for exc in (StarletteHTTPException, json.JSONDecodeError, UnicodeDecodeError, Exception):
        assert exc in server.app.exception_handlers
    assert issubclass(routes_share.BadRequest, HTTPException)


# ------------------------------------------------------------------ broadcasts
class Page:
    def __init__(self, how="ok"):
        self.how, self.sent, self.closed = how, [], False
        self.client = ("192.168.1.9", 1)

    async def send_text(self, data):
        if self.how == "dead":
            raise RuntimeError('Cannot call "send" once a close message has been sent.')
        if self.how == "stuck":                       # a phone asleep on Wi-Fi: the send never finishes
            await asyncio.sleep(3600)
        self.sent.append(data)

    async def close(self, code=1000):
        self.closed = True


async def test_a_dead_or_stuck_page_never_blocks_the_others(monkeypatch):
    monkeypatch.setattr(server, "SEND_TIMEOUT", 0.05)
    good, dead, stuck, good2 = Page(), Page("dead"), Page("stuck"), Page()
    pages = {good, dead, stuck, good2}
    t0 = time.monotonic()
    await server.broadcast(pages, '{"type": "toast"}')
    assert time.monotonic() - t0 < 1
    assert pages == {good, good2} and good.sent == good2.sent == ['{"type": "toast"}']
    await asyncio.sleep(0.02)
    assert dead.closed and stuck.closed                # closed: those pages reconnect by themselves
    await server.broadcast(set(), "x")                 # nobody there: nothing to do


async def test_send_all_survives_odd_messages(monkeypatch):
    ui = server.UIHub()
    monkeypatch.setattr(ui, "_save_history_soon", lambda: None)
    page, admin = Page(), Page()
    ui.clients.add(page)
    ui.admins.add(admin)
    await ui.send_all({"type": "reply", "text": "hi", "route": "local"})            # no "secs"
    await ui.send_all({"type": "reply", "text": "hi", "route": "local", "secs": "x"})
    await ui.send_all({"type": "event", "kind": "x", "text": "at", "when": time})    # not JSON: sent as text
    assert len(page.sent) == 3 and len(admin.sent) == 3
    assert json.loads(admin.sent[0])["item"]["secs"] == 0.0


# ------------------------------------------------------------------ the sockets
def _until(ws, want):
    for _ in range(100):
        msg = json.loads(ws.receive_text())
        if want(msg):
            return msg
    raise AssertionError("never came")


@pytest.mark.parametrize("path", ["/ws/ui", "/ws/admin"])
def test_sockets_shrug_off_bad_frames(client, path):
    with client.websocket_connect(path) as ws:
        ws.send_text("ping")                           # the pages' keepalive
        ws.send_bytes(b"\x00\xff" * 5000)              # binary: used to kill the loop (KeyError in receive_text)
        ws.send_text("not json {")
        ws.send_text(json.dumps({"type": "nonsense", "x": [1, 2]}))
        ws.send_text("x" * 200_000)
        ws.send_bytes(b"")
        r = client.post("/api/admin/toast", json={"text": "still here"})     # a broadcast reaches the same page
        assert r.status_code == 200
        assert _until(ws, lambda m: m.get("type") in ("toast", "history") and "still here" in json.dumps(m))
    assert not server.ui.clients and not server.ui.admins       # the page left: dropped from the broadcast sets


# ------------------------------------------------------------------ bodies the hub must refuse (before acting)
J = {"content-type": "application/json"}
BAD = [
    ("put", "/api/admin/settings", "not json"),
    ("put", "/api/admin/settings", "[1, 2]"),
    ("put", "/api/admin/settings", ""),
    ("put", "/api/admin/settings", '{"brain": "groq"}'),                   # a section as a plain value
    ("put", "/api/admin/settings", '{"talk_mode": {"x": 1}}'),             # a value as a section
    ("put", "/api/admin/settings", '{"screensaver": null}'),
    ("put", "/api/admin/settings", '{"phone": {"brightness": "loud"}}'),
    ("put", "/api/admin/settings", b'\xff\xfe{'),                          # not UTF-8
    ("put", "/api/admin/buttons", '{"not": "a list"}'),
    ("put", "/api/admin/buttons", '[{"action": ["a", "list"]}]'),
    ("put", "/api/admin/buttons", "nope"),
    ("post", "/api/phone/idle", "[true]"),
    ("post", "/api/phone/idle", ""),
    ("post", "/api/admin/say", '"hello"'),
    ("post", "/api/admin/toast", "[1]"),
    ("post", "/api/admin/run", '{"action": ["volume_up"]}'),
    ("post", "/api/admin/run", '{"action": "volume_up", "args": "loud"}'),
    ("post", "/api/admin/run", "[]"),
    ("put", "/api/admin/commands", '{"x": 1}'),
    ("put", "/api/admin/commands", "[1]"),
    ("put", "/api/admin/commands", '[{"phrases": [1, 2], "steps": []}]'),
    ("put", "/api/admin/commands", '[{"phrases": ["hi"], "steps": ["volume_up"]}]'),
    ("post", "/api/admin/commands/run", '{"command": "volume_up"}'),
    ("post", "/api/admin/commands/run", "{"),
    ("post", "/api/admin/me/entry", '{"id": ["x"]}'),
    ("post", "/api/admin/me/entry", "[1]"),
    ("post", "/api/admin/me/restore", '{"name": 5}'),
    ("post", "/api/admin/me/open", '{"path": ["x"]}'),
    ("put", "/api/admin/approval-rules", '[{"kind": "command", "value": "ls", "uses": "lots"}]'),
    ("put", "/api/admin/approval-rules", '{"x": 1}'),
    ("post", "/api/admin/aiskills/x/install", '{"target": 1}'),
    ("post", "/api/admin/providers/test", "[1]"),
    ("post", "/api/admin/providers/remove", '{"id": ["x"]}'),
    ("post", "/api/admin/phone/desk", "[1]"),
    ("post", "/api/admin/router/rename", '{"macs": "aa:bb:cc:dd:ee:ff", "name": "x"}'),
    ("post", "/api/admin/router/rename", "[1]"),
    ("post", "/api/admin/router/login", '{"password": ["x"]}'),
    ("post", "/api/admin/sites/block", "[1]"),
    ("post", "/api/admin/drive/req-new", '{"days": "soon"}'),
    ("post", "/api/admin/drive/req-limit", '{"id": "x", "max_gb": [1]}'),
    ("post", "/api/admin/drive/nothing-like-this", "[1]"),
    ("post", "/api/share/text", "nope"),
    ("post", "/api/share/text", '{"text": ["a", "b"]}'),
    ("post", "/api/share/text", "[1]"),
    ("post", "/api/share/delete", "[1]"),
    ("post", "/api/admin/remote/password", '{"password": ["x"]}'),
]


@pytest.mark.parametrize("method,path,body", BAD)
def test_bad_bodies_get_a_clear_4xx(client, hub, method, path, body):
    r = getattr(client, method)(path, content=body, headers=J) if method != "patch" else \
        client.request("PATCH", path, content=body, headers=J)
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    j = r.json()
    assert j.get("text") or j.get("detail"), j          # something a page can show
    assert hub.saved == []                              # nothing was saved on the way


def test_no_body_still_works_where_it_always_did(client, hub):
    """Error paths only: what pages send today keeps its answer."""
    assert client.post("/api/admin/say", json={}).json() == {"ok": True}           # nothing to say: nothing said
    assert client.post("/api/admin/toast", json={"text": "  "}).json() == {"ok": True}
    assert client.post("/api/share/clear", headers=J).json()["ok"]                  # no body at all = {}
    r = client.post("/api/share/delete", json={"id": None})                         # null = missing
    assert r.status_code == 400 and r.json()["text"]


async def test_helpers_take_a_tests_fake_request():
    """Other tests call endpoints with a fake request that only has .json() / .body(): still works."""
    class Req:
        def __init__(self, body=None, raw=b""):
            self._b, self._r = body, raw

        async def json(self):
            return self._b

        async def body(self):
            return self._r
    assert await routes_share.json_body(Req({"a": 1})) == {"a": 1}
    assert await routes_share.json_body(Req(None), empty={}) == {}
    with pytest.raises(HTTPException) as e:
        await routes_share.json_body(Req([1]))
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        await routes_admin.admin_me_entry(Req({"text": 5}))
    assert await routes_share.read_body(Req(raw=b"abc"), 2) is None
    body = {"name": None, "on": True}
    routes_share.check_fields(body, name=str, on=bool)
    assert body == {"on": True}
    with pytest.raises(HTTPException):
        routes_share.check_fields({"on": 1}, on=bool)


def test_a_bad_settings_patch_never_breaks_settings(client, hub):
    before = json.dumps(server.settings["brain"], sort_keys=True, default=str)
    assert client.put("/api/admin/settings", content='{"brain": "groq"}', headers=J).status_code == 400
    assert json.dumps(server.settings["brain"], sort_keys=True, default=str) == before


def test_a_huge_body_is_refused_before_it_is_read_whole(client, monkeypatch):
    monkeypatch.setattr(routes_share, "JSON_MAX", 1000)
    r = client.post("/api/admin/toast", content=json.dumps({"text": "x" * 5000}), headers=J)
    assert r.status_code == 413 and "too much" in r.json()["text"]


def test_uploads_refuse_empty_files_and_folders(client, hub, tmp_path):
    assert client.post("/api/admin/adhan?name=adhan.mp3", content=b"").status_code == 400
    assert client.post("/api/admin/adhan?name=evil.exe", content=b"x").status_code == 400
    assert client.post("/api/admin/gifs?name=../../x.gif", content=b"").status_code == 400
    assert client.post("/api/admin/gifs?name=notes.txt", content=b"x").status_code == 400
    r = client.delete("/api/admin/gifs/%2E%2E")         # GIF_DIR's parent folder: never deleted, never a 500
    assert 400 <= r.status_code < 500 and routes_admin.GIF_DIR.parent.is_dir()
    octet = {"content-type": "application/octet-stream"}
    r = client.post("/api/share/upload?name=a.txt", content=b"", headers=octet)
    assert r.status_code == 400 and "empty" in r.json()["text"]
    assert not list((tmp_path / "share").glob("*"))      # no empty file, no .part left behind
    r = client.post("/api/admin/drive/upload?name=a.txt", content=b"", headers=octet)
    assert r.status_code == 400 and "empty" in r.json()["text"]


def test_shelf_survives_damaged_entries(hub, tmp_path):
    (tmp_path / "share.json").write_text(json.dumps([
        {"id": "a", "kind": "text", "text": "hi", "t": "yesterday"},
        {"id": "b", "kind": "text", "text": "yo", "t": 5},
        {"id": "c", "kind": "file", "name": "bad\u0000name", "t": 1},
        "junk", {"no": "id"}]), encoding="utf-8")
    assert [i["id"] for i in share.items()] == ["b", "a"]
    assert share.get(["a"]) is None and share.get("") is None
    assert share.path_of({"kind": "file", "name": "bad\u0000name"}) is None


# ------------------------------------------------------------------ Sanad Remote's socket
PASSWORD = "Correct-Horse-42"


@pytest.fixture
def remote(monkeypatch):
    remote_view.KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    remote_view.KEY_FILE.write_text(PASSWORD, encoding="ascii")
    fake = SimpleNamespace(settings={"remote": {"enabled": True}}, save_settings=lambda s: None,
                           ui=SimpleNamespace(event=AsyncMock()), pc_audio=pcaudio.PCAudio())
    monkeypatch.setattr(routes_remote, "S", fake)
    monkeypatch.setattr(routes_remote.tailnet, "self_ip", lambda: "100.1.2.3")
    app = FastAPI()
    app.include_router(routes_remote.router)
    c = TestClient(app, client=("testclient", 50000))
    assert c.post("/api/remote/login", json={"password": PASSWORD},
                  headers={"user-agent": "Mozilla/5.0 (Linux; Android 16) Chrome/150 Mobile"}).status_code == 200
    return c


def test_remote_session_ignores_junk_and_keeps_going(remote, no_real_pc):
    with remote.websocket_connect("/ws/remote") as ws:
        assert json.loads(ws.receive_text())["t"] == "hello"
        ws.send_bytes(b"\x00\x01binary")
        ws.send_text("not json")
        ws.send_text("[1, 2, 3]")
        ws.send_text(json.dumps({"t": "cfg", "mon": "second"}))        # int("second")
        ws.send_text(json.dumps({"t": "d", "b": ["left"], "x": 0.5, "y": 0.5}))
        ws.send_text(json.dumps({"t": "k", "vk": {"x": 1}}))
        ws.send_text(json.dumps({"t": ["?"]}))
        ws.send_text(json.dumps({"t": "cfg", "mon": 0}))                 # a good one: still answered
        while True:
            m = ws.receive()
            if m.get("text") and json.loads(m["text"])["t"] == "mon":
                break
            if m.get("bytes"):
                ws.send_text(json.dumps({"t": "ack"}))
        ws.send_text(json.dumps({"t": "bye"}))
    assert not remote_view.sessions                                     # the viewer slot was freed


def test_remote_login_with_a_list_password_is_just_wrong(remote):
    r = remote.post("/api/remote/login", json={"password": [PASSWORD]})
    assert 400 <= r.status_code < 500 and not r.json()["ok"]
    r = remote.post("/api/remote/login", content="{", headers=J)
    assert 400 <= r.status_code < 500 and not r.json()["ok"]
