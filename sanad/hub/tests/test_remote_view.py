"""Sanad Remote (remote_view.py + routes_remote.py, 2026-12-04): see and control the PC from Sanad itself.
conftest.no_real_pc fakes every real effect: a blank 2560x1440 fake screen (no real screenshot), the pointer at
(500, 400), actions._pointer / _keybd / _send_input record instead of moving the mouse or pressing keys, and the
password + signed-in devices files live in a temp folder."""
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from conftest import HUB_CODE, hub_file
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from phone import pcaudio
from pc import remote_view
import server  # noqa: F401  (first: routes_remote imports it)
from routes import routes_remote
from jarvis import skills

PASSWORD = "Correct-Horse-42"
WEB = Path(__file__).resolve().parents[2] / "web"


@pytest.fixture
def hub(monkeypatch):
    remote_view.KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    remote_view.KEY_FILE.write_text(PASSWORD, encoding="ascii")
    fake = SimpleNamespace(settings={"remote": {"enabled": True}}, save_settings=lambda s: None,
                           ui=SimpleNamespace(event=AsyncMock()), pc_audio=pcaudio.PCAudio())
    monkeypatch.setattr(routes_remote, "S", fake)
    monkeypatch.setattr(routes_remote.tailnet, "self_ip", lambda: "100.1.2.3")
    return fake


def make_client(host="testclient"):
    app = FastAPI()
    app.include_router(routes_remote.router)
    return TestClient(app, client=(host, 50000))


@pytest.fixture
def client(hub):
    return make_client()


def sign_in(client, pw=PASSWORD):
    return client.post("/api/remote/login", json={"password": pw}, headers={"user-agent": "Mozilla/5.0 (Linux; "
                       "Android 16; SM-S901B) AppleWebKit/537.36 Chrome/150 Mobile Safari/537.36 SanadPocket/1.2"})


# ------------------------------------------------------------------ password + devices
def test_right_password_signs_the_device_in_and_keeps_only_a_hash(client):
    r = sign_in(client)
    assert r.status_code == 200 and r.json()["ok"]
    token = client.cookies.get(remote_view.COOKIE)
    assert token and len(token) >= 40
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    saved = remote_view.DEVICES_FILE.read_text(encoding="utf-8")
    assert token not in saved and PASSWORD not in saved
    assert json.loads(saved)[0]["name"] == "Sanad Pocket (Android)"
    me = client.get("/api/remote/me").json()
    assert me["signed_in"] and me["device"] == "Sanad Pocket (Android)"
    assert PASSWORD not in json.dumps(me)


def test_wrong_passwords_lock_for_a_while(client):
    for _ in range(remote_view.MAX_TRIES):
        r = sign_in(client, "nope-nope-nope")
        assert r.status_code == 401
    r = sign_in(client)                               # even the right one, while locked
    assert r.status_code == 401 and "Try again" in r.json()["text"]
    assert remote_view.locked_for() > 0
    assert not client.cookies.get(remote_view.COOKIE)


def test_no_password_yet_means_nobody_gets_in(client):
    remote_view.KEY_FILE.unlink()
    r = sign_in(client, "")
    assert r.status_code == 401 and "No remote password" in r.json()["text"]


def test_an_old_or_forgotten_device_must_sign_in_again(client):
    sign_in(client)
    token = client.cookies.get(remote_view.COOKIE)
    dev = remote_view.device_for(token)
    assert dev and "hash" not in dev
    devs = json.loads(remote_view.DEVICES_FILE.read_text(encoding="utf-8"))
    devs[0]["seen"] -= (remote_view.TOKEN_DAYS + 1) * 86400
    remote_view.DEVICES_FILE.write_text(json.dumps(devs), encoding="utf-8")
    assert remote_view.device_for(token) is None
    sign_in(client)
    new = client.cookies.get(remote_view.COOKIE)
    assert remote_view.forget(remote_view.device_for(new)["id"])
    assert remote_view.device_for(new) is None
    assert remote_view.device_for("made-up") is None and remote_view.device_for(None) is None


def test_logout_forgets_this_device(client):
    sign_in(client)
    token = client.cookies.get(remote_view.COOKIE)
    assert client.post("/api/remote/logout", json={}).json()["ok"]
    assert remote_view.device_for(token) is None


def test_off_means_no_sign_in_and_no_session(client, hub):
    sign_in(client)
    hub.settings["remote"]["enabled"] = False
    assert client.post("/api/remote/login", json={"password": PASSWORD}).status_code == 403
    with client.websocket_connect("/ws/remote") as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 4003


def test_device_names():
    assert remote_view.device_name("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/150 Edg/150") == "Edge on Windows"
    assert remote_view.device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/150 Safari/537.36") == "Chrome on Windows"
    assert remote_view.device_name("") == "A browser"


# ------------------------------------------------------------------ who may change the password
def test_a_stranger_on_the_wifi_cant_set_the_password(client):
    r = client.post("/api/admin/remote/password", json={"password": "Mine-Now-123"})
    assert r.status_code == 403
    assert remote_view.KEY_FILE.read_text(encoding="ascii") == PASSWORD


def test_a_signed_in_device_or_the_pc_can_and_everyone_signs_in_again(client, hub):
    sign_in(client)
    token = client.cookies.get(remote_view.COOKIE)
    r = client.post("/api/admin/remote/password", json={"password": "New-Password-77"})
    assert r.status_code == 200 and "sign in again" in r.json()["text"]
    assert remote_view.KEY_FILE.read_text(encoding="ascii") == "New-Password-77"
    assert remote_view.device_for(token) is None                       # signed out
    pc = make_client("127.0.0.1")
    r = pc.post("/api/admin/remote/password", json={"password": "short"})
    assert r.status_code == 200 and remote_view.KEY_FILE.read_text(encoding="ascii") == "New-Password-77"
    assert "New-Password" not in json.dumps(pc.get("/api/admin/remote").json())


# ------------------------------------------------------------------ the live session
def test_session_needs_a_sign_in(client):
    with client.websocket_connect("/ws/remote") as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 4001


def test_session_sends_the_screen_and_takes_mouse_and_keys(client, no_real_pc):
    sign_in(client)
    with client.websocket_connect("/ws/remote") as ws:
        hello = json.loads(ws.receive_text())
        assert hello["t"] == "hello" and hello["monitors"] == [{"w": 2560, "h": 1440}]
        got_ptr, frame = None, None
        while frame is None or got_ptr is None:
            m = ws.receive()
            if m.get("bytes"):
                frame = m["bytes"]
            elif m.get("text"):
                j = json.loads(m["text"])
                if j["t"] == "c":
                    got_ptr = j["p"]
        assert frame[:2] == b"\xff\xd8"                                  # a JPEG
        assert got_ptr == [round(500 / 2560, 4), round(400 / 1440, 4)]
        ws.send_text(json.dumps({"t": "ack"}))
        ws.send_text(json.dumps({"t": "m", "x": 0.5, "y": 0.5}))
        ws.send_text(json.dumps({"t": "d", "b": "left", "x": 1.7, "y": -3}))   # clamped to the screen
        ws.send_text(json.dumps({"t": "k", "vk": 0x11}))                   # Ctrl down... and the page vanishes
        ws.send_text(json.dumps({"t": "w", "dy": -240, "x": 0.1, "y": 0.1}))
        ws.send_text(json.dumps({"t": "t", "s": "hello"}))
        ws.send_text(json.dumps({"t": "cfg"}))      # its "mon" reply = everything above was handled (a slow CI
        while json.loads(ws.receive().get("text") or '{"t": ""}')["t"] != "mon":   # dropped the text otherwise)
            pass
        ws.send_text(json.dumps({"t": "bye"}))
    assert ("pointer", "move", 1280, 720, 0) in no_real_pc
    assert ("pointer", "left_down", 2559, 0, 0) in no_real_pc
    assert ("pointer", "wheel", 256, 144, -240) in no_real_pc
    assert (0x11, 0) in no_real_pc and ("text", 10) in no_real_pc
    # nothing stays pressed on the PC when a session ends
    assert (0x11, 2) in no_real_pc and ("pointer", "left_up", None, None, 0) in no_real_pc
    assert remote_view.sessions == {}


def test_pc_sound_only_when_asked_and_never_after_the_session(client, hub, no_real_pc):
    sign_in(client)
    with client.websocket_connect("/ws/remote") as ws:
        json.loads(ws.receive_text())
        assert ("audio", "open") not in no_real_pc                       # no capture until the viewer asks
        ws.send_text(json.dumps({"t": "sound", "on": True}))
        while True:
            m = ws.receive()
            if m.get("bytes"):
                ws.send_text(json.dumps({"t": "ack"}))
            elif json.loads(m["text"])["t"] == "sound":
                reply = json.loads(m["text"])
                break
        assert reply["on"] and reply["rate"] == 24000
        assert ("audio", "open") in no_real_pc and len(hub.pc_audio.remote) == 1
        pcm = bytes([0x10, 0, 0x30, 0]) * 480                              # 960 samples of 20 ms at 48 kHz
        hub.pc_audio._loop.call_soon_threadsafe(hub.pc_audio._fan_out, pcm)
        while True:
            m = ws.receive()
            if m.get("bytes") and m["bytes"][:1] == b"A":
                sound = m["bytes"]
                break
            if m.get("bytes"):
                ws.send_text(json.dumps({"t": "ack"}))
        assert len(sound) == 1 + 480 * 2 and sound[1:3] == (0x20).to_bytes(2, "little")   # half rate, averaged
        ws.send_text(json.dumps({"t": "bye"}))
    assert hub.pc_audio.remote == {} and ("audio", "close") in no_real_pc
    assert not any(x[0] == "mute" for x in no_real_pc if isinstance(x, tuple))   # the PC's speakers are left alone


def test_half_rate():
    import numpy as np
    out = np.frombuffer(pcaudio.half_rate(np.array([100, 300, -50, -150, 7], np.int16).tobytes()), np.int16)
    assert list(out) == [200, -100]


def test_ending_from_the_pc_closes_the_page(client):
    sign_in(client)
    with client.websocket_connect("/ws/remote") as ws:
        json.loads(ws.receive_text())
        assert remote_view.end_sessions(None, "Ended at the PC.") == 1
        bye = None
        with pytest.raises(WebSocketDisconnect) as e:
            while True:
                m = ws.receive()
                if m.get("type") == "websocket.close":
                    raise WebSocketDisconnect(m.get("code", 1000))
                if m.get("text") and json.loads(m["text"])["t"] == "bye":
                    bye = json.loads(m["text"])["text"]
                elif m.get("bytes"):
                    ws.send_text(json.dumps({"t": "ack"}))
        assert e.value.code == 4002 and bye == "Ended at the PC."


def test_bad_events_do_nothing(no_real_pc):
    s = remote_view.Session({"id": "x", "name": "t"}, "1.2.3.4")
    for msg in ({"t": "k", "vk": 1}, {"t": "k", "vk": "x"}, {"t": "k", "vk": 0x41, "up": True},   # mouse vk / junk / up w/o down
                {"t": "u", "b": "left", "x": 0, "y": 0}, {"t": "m", "x": float("nan"), "y": 0}, {"t": "m"},
                {"t": "zz"}, {"t": "t", "s": ""}):
        s.handle(msg)
    assert no_real_pc == []


def test_an_unchanged_screen_isnt_sent_again():
    s = remote_view.Session({"id": "x", "name": "t"}, "")
    first = s.frame()
    assert first and first[:2] == b"\xff\xd8"
    assert s.frame() is None
    s.configure({"preset": "fast"})
    assert s.frame() is not None                     # a new size / quality: a fresh picture


def test_quality_presets():
    assert remote_view.pick_preset("auto", 800) == remote_view.PRESETS["fast"]
    assert remote_view.pick_preset("auto", 1200) == remote_view.PRESETS["balanced"]
    assert remote_view.pick_preset("auto", 2400) == remote_view.PRESETS["sharp"]
    # a phone (S22 landscape: 2340 real px, ~780 CSS px) gets the lighter 1280 px picture, not "sharp"
    assert remote_view.pick_preset("auto", 2340, 780) == remote_view.PRESETS["balanced"]
    assert remote_view.pick_preset("auto", 2400, 1600) == remote_view.PRESETS["sharp"]   # a laptop
    assert remote_view.pick_preset("full") == (0, 82)
    from PIL import Image
    jpg, _ = remote_view.encode(Image.new("RGB", (2560, 1440)), 1280, 60)
    assert Image.open(__import__("io").BytesIO(jpg)).size == (1280, 720)


def test_no_capture_without_a_session(client, monkeypatch):
    """The screen rule: nothing captures the screen unless someone has the remote page open."""
    calls = []
    monkeypatch.setattr(remote_view, "_grab", lambda box: calls.append(box))
    client.get("/api/remote/me")
    client.get("/api/admin/remote")
    sign_in(client)
    remote_view.describe(True)
    assert calls == []


# ------------------------------------------------------------------ Jarvis + pages
async def test_jarvis_end_and_status(monkeypatch):
    from net import tailnet
    monkeypatch.setattr(tailnet, "self_ip", lambda: "100.1.2.3")
    monkeypatch.setattr(server.ui, "event", AsyncMock())
    assert await server.ui.remote_desktop("end") == "Nobody is connected right now."
    remote_view.open_session({"id": "a", "name": "Sanad Pocket (Android)"}, "192.168.1.5")
    assert "ended 1 remote session" in await server.ui.remote_desktop("end")
    text = await server.ui.remote_desktop("status")
    assert "Sanad Pocket" in text and "100.1.2.3:8765/remote" in text
    assert remote_view.KEY_FILE.exists() is False or remote_view.KEY_FILE.read_text(encoding="ascii") not in text
    assert "RustDesk" not in text


def test_jarvis_knows_it():
    s = skills.BY_NAME["remote_desktop"]
    assert set(s.params["do"]["enum"]) == {"status", "on", "off", "end"}       # no password by voice, no RustDesk
    assert skills.lookup("can I see my pc screen from my phone").startswith("remote desktop")


def test_pages():
    html = (WEB / "remote.html").read_text(encoding="utf-8")
    js = re.sub(r"/\*.*?\*/", "", (WEB / "remote.js").read_text(encoding="utf-8"), flags=re.S)   # code, not comments
    assert 'src="/remote.js"' in html and 'href="/remote.css"' in html
    assert not re.search(r"\?\.|\?\?|\balert\(|\bconfirm\(|\bprompt\(", js)
    assert "/ws/remote" in js and "/api/remote/login" in js
    assert 'href="/remote"' in (WEB / "pocket.html").read_text(encoding="utf-8")
    assert 'id="sr-open"' in (WEB / "admin.html").read_text(encoding="utf-8")


def test_password_and_devices_files_are_gitignored():
    gi = (Path(__file__).resolve().parents[3] / ".gitignore").read_text(encoding="utf-8")
    for line in ("sanad/remote.key", "sanad/remote_devices.json"):
        assert re.search(rf"(?m)^{re.escape(line)}$", gi), line


def test_new_password_is_strong_and_bad_ones_are_refused(hub):
    assert "saved" in remote_view.new_password()
    pw = remote_view.KEY_FILE.read_text(encoding="ascii")
    assert len(pw) == 18 and set(pw) <= set(remote_view.ALPHABET)
    for bad in ("short", "has space in it", "quote\"inside1", "x" * 65):
        assert "Use 8 to 64" in remote_view.set_password(bad)
    assert remote_view.KEY_FILE.read_text(encoding="ascii") == pw


def test_rustdesk_is_gone():
    """The user (2026-12-04): "it should be only my Sanad"."""
    hub_dir = Path(__file__).resolve().parents[1]
    assert not (hub_dir / "remote.py").exists() and not (hub_dir.parent / "remote").exists()
    code = ["routes_remote.py", "remote_view.py", "server.py", "loops.py"] + [p.name for p in HUB_CODE if p.name.startswith("ui_")]
    for f in code:         # code (skills.py's search words may say it)
        assert "rustdesk" not in re.sub(r"(?s)\"\"\".*?\"\"\"|#.*", "", hub_file(f).read_text(encoding="utf-8")).lower(), f
    for f in ("remote.html", "remote.js", "admin.html", "admin/19-remote.js"):
        assert "rustdesk" not in (WEB / f).read_text(encoding="utf-8").lower(), f


# ------------------------------------------------------------------ the PC itself (2026-12-04)
@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1", "192.168.100.3"])
def test_the_pc_itself_gets_no_stream_no_endless_mirror(hub, monkeypatch, host):
    """User: "I can open remote in the same PC and get a loop": the PC's own browser / Sanad window (loopback or one of
    its own addresses) is told why and never gets its screen streamed into itself."""
    monkeypatch.setattr(routes_remote, "_own", {"ips": frozenset({"192.168.100.3", "100.1.2.3"}), "at": 1e18})
    pc = make_client(host)
    sign_in(pc)
    assert pc.get("/api/remote/me").json()["same_pc"] is True
    assert pc.get("/api/admin/remote").json()["same_pc"] is True
    with pc.websocket_connect("/ws/remote") as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 4010
    assert not remote_view.live()


def test_another_device_still_gets_the_screen(client, monkeypatch, no_real_pc):
    monkeypatch.setattr(routes_remote, "_own", {"ips": frozenset({"192.168.100.3"}), "at": 1e18})
    sign_in(client)
    assert client.get("/api/remote/me").json()["same_pc"] is False
    with client.websocket_connect("/ws/remote") as ws:
        assert json.loads(ws.receive_text())["t"] == "hello"


def test_the_remote_page_explains_the_same_pc():
    js = (WEB / "remote.js").read_text(encoding="utf-8")
    assert "me.same_pc" in js and "e.code === 4010" in js
    assert "s.same_pc" in (WEB / "admin" / "19-remote.js").read_text(encoding="utf-8")
