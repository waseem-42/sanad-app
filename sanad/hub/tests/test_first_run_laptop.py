"""A brand-new user with no desk phone: a laptop controls the PC, at home and through Tailscale (2026-12-11, user:
"a laptop paired with my PC, with remote access from outside my home ... I don't want to need a phone at all").

Home -> Setup asks how Sanad is used (setup_guide.mode); "remote" makes the First steps Password, Allow (Windows
Firewall: net/firewall.py) and Laptop. The end-to-end test goes through the real app with its guards (LanOnly,
SameOriginOnly) like a laptop's browser would. Nothing real: conftest fakes the firewall, the screen and the
password file; the tailnet answers are faked here."""
import asyncio

import pytest
from starlette.testclient import TestClient

import server
import setup_guide
from net import firewall, tailnet
from pc import remote_view

PC_TS, LAPTOP_TS = "100.70.0.1", "100.70.0.2"          # made-up tailnet addresses
PASSWORD = "Laptop-Remote-77"
REMOTE = {"setup": {"mode": "remote"}}


def by_id(items):
    return {s["id"]: s for s in items}


# ------------------------------------------------------------------ the checklist without a desk phone
def test_no_phone_mode_needs_no_phone():
    items = setup_guide.steps({"adb": False, "lan_ip": "192.168.1.5", "tailscale_ip": PC_TS}, REMOTE)
    assert [s["id"] for s in items if s["required"]] == ["remote", "firewall", "laptop"]
    assert [s["short"] for s in items if s["required"]] == ["Password", "Allow", "Laptop"]
    steps = by_id(items)
    assert not any(steps[i]["required"] for i in ("phone", "panel", "try_button"))   # still there, as extras
    assert steps["phone"]["group"] == setup_guide.EXTRAS_GROUP
    urls = [link["url"] for link in steps["laptop"]["links"]]
    assert urls == ["http://192.168.1.5:8765/remote", f"http://{PC_TS}:8765/remote"]
    text = (steps["laptop"]["text"] + " ".join(steps["laptop"]["how"])).lower()
    assert "nothing installed" in text and "no phone" in text and "tailscale" in text
    assert setup_guide.describe(items).startswith("Next: Remote control password")


def test_no_phone_mode_is_complete_with_password_firewall_and_a_signed_in_laptop():
    facts = {"remote_password": True, "firewall": "ok", "remote_devices": 1}
    state = setup_guide.summary(setup_guide.steps(facts, REMOTE))
    assert state["complete"] and state["mode"] == "remote"
    assert state["next"]["id"] == "tailscale"                  # then: reach it from outside the home
    assert setup_guide.describe(setup_guide.steps(facts, REMOTE)).startswith("Remote control is ready")
    done = setup_guide.summary(setup_guide.steps({**facts, "tailscale": True}, REMOTE))
    assert done["next"] is None or done["next"]["group"] != setup_guide.VOICE_GROUP


def test_with_a_desk_phone_nothing_changes_and_remote_steps_are_extras():
    items = setup_guide.steps({}, {})
    assert setup_guide.mode({}) == "panel"
    assert [s["short"] for s in items if s["required"]] == ["Connect", "Open", "Try"]
    steps = by_id(items)
    assert {"remote", "firewall", "laptop", "tailscale"} <= set(steps)
    assert not any(steps[i]["required"] for i in ("remote", "firewall", "laptop", "tailscale"))


@pytest.mark.parametrize(("fw", "action"), [("ok", False), ("blocked", True), ("missing", True), ("unknown", True)])
def test_firewall_step(fw, action):
    s = by_id(setup_guide.steps({"firewall": fw}, REMOTE))["firewall"]
    assert s["done"] is (fw == "ok") and bool(s["action"]) is action
    if fw == "blocked":
        assert "Cancel" in s["text"]


def test_public_home_network_gets_a_warning():
    s = by_id(setup_guide.steps({"firewall": "ok", "public_lan": ["Ethernet"]}, REMOTE))["firewall"]
    assert "Ethernet" in s["warn"] and "Private" in s["warn"]


def test_mode_and_firewall_actions():
    settings, saved = {}, []
    assert "laptop" in asyncio.run(setup_guide.act("mode", {"id": "remote"}, settings, saved.append))
    assert settings["setup"]["mode"] == "remote" and len(saved) == 1
    with pytest.raises(ValueError):
        asyncio.run(setup_guide.act("mode", {"id": "tablet"}, settings, saved.append))
    assert "Private" in asyncio.run(setup_guide.act("firewall", {}, settings, saved.append))   # _ps is faked


def test_firewall_allow_says_when_windows_said_no(monkeypatch):
    monkeypatch.setattr(firewall, "_ps", lambda script, **k: (5, ""))
    with pytest.raises(ValueError, match="Yes"):
        firewall.allow()


def test_firewall_allow_never_opens_public_networks(monkeypatch):
    seen = []
    monkeypatch.setattr(firewall, "_ps", lambda script, **k: (seen.append(script), (0, ""))[1])
    firewall.allow()
    import base64
    import re
    inner = base64.b64decode(re.search(r"'-EncodedCommand','([^']+)'", seen[0]).group(1)).decode("utf-16-le")
    assert "-Verb RunAs" in seen[0]                                       # one UAC prompt, on the PC
    assert inner.count("-Profile Private,Domain") == 2 and "Public" not in inner
    assert "Action -eq 'Block'" in inner                                   # a Cancel's Block rules go


# ------------------------------------------------------------------ Windows Firewall facts
@pytest.mark.parametrize(("raw", "state", "public"), [
    (None, "unknown", []),
    ({"on_private": True, "allow": 2, "block": 0, "nets": []}, "ok", []),
    ({"on_private": True, "allow": 7, "block": 2, "nets": []}, "blocked", []),
    ({"on_private": True, "allow": 0, "block": 0, "nets": []}, "missing", []),
    ({"on_private": False, "allow": 0, "block": 0, "nets": []}, "ok", []),                      # firewall off
    ({"on_private": True, "on_public": True, "allow": 3, "block": 0,
      "nets": [{"name": "Ethernet", "cat": "Public"}, {"name": "Tailscale", "cat": "Private"}]}, "ok", ["Ethernet"]),
    ({"on_private": True, "on_public": True, "allow": 7, "block": 0,
      "nets": {"name": "Wi-Fi", "cat": "Public"}}, "ok", []),                                   # Public allowed too
])
def test_firewall_judge(raw, state, public):
    assert firewall.judge(raw) == {"state": state, "public_lan": public}


# ------------------------------------------------------------------ end to end: the laptop's browser
@pytest.fixture
def pc(monkeypatch):
    """The PC's hub as a new user has it: no remote password, no devices, mode not chosen."""
    remote_view.KEY_FILE.unlink(missing_ok=True)
    remote_view.forget_all()
    monkeypatch.setitem(server.settings, "setup", {"done": False, "skipped": [], "confirmed": [], "mode": ""})
    monkeypatch.setitem(server.settings, "remote", {**server.settings.get("remote", {}), "enabled": True})
    monkeypatch.setattr(tailnet, "is_member", lambda ip: ip in (PC_TS, LAPTOP_TS))
    monkeypatch.setattr(tailnet, "_self_name", "mypc.tail1234.ts.net")
    monkeypatch.setattr(tailnet, "_read_at", 10 ** 9)             # never asks the real `tailscale status`
    monkeypatch.setattr(tailnet, "self_ip", lambda: PC_TS)
    from routes import routes_share
    monkeypatch.setattr(routes_share, "tailscale_ip", lambda: PC_TS)
    monkeypatch.setattr(firewall, "_cache", {"at": 10 ** 9, "value": {"state": "ok", "public_lan": []}})
    return TestClient(server.app, client=("127.0.0.1", 50000))


def laptop(host=f"{PC_TS}:8765"):
    c = TestClient(server.app, client=(LAPTOP_TS, 50000), base_url=f"http://{host}")
    return c


def page_headers(host):
    return {"host": host, "origin": f"http://{host}", "sec-fetch-site": "same-origin",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/150 Safari/537.36 Edg/150"}


def test_new_user_sets_up_a_laptop_with_no_phone(pc):
    home = {"host": "localhost:8765", "origin": "http://localhost:8765", "sec-fetch-site": "same-origin"}
    first = pc.get("/api/admin/setup", headers=home).json()
    assert first["mode_chosen"] is False and first["mode"] == "panel"        # asked first, desk phone until then
    assert pc.post("/api/admin/setup/mode", json={"id": "remote"}, headers=home).json()["ok"]

    state = pc.get("/api/admin/setup", headers=home).json()
    assert state["mode_chosen"] and state["mode"] == "remote" and not state["complete"]
    assert [s["id"] for s in state["steps"] if s["required"]] == ["remote", "firewall", "laptop"]
    assert state["next"]["id"] == "remote"

    # 1. a password, set at the PC
    r = pc.post("/api/admin/remote/password", json={"password": PASSWORD}, headers=home)
    assert r.status_code == 200 and r.json()["ok"], r.text
    # 2. the firewall is faked as allowed (pc fixture); 3. the laptop, away from home, through Tailscale
    lap = laptop()
    h = page_headers(f"{PC_TS}:8765")
    assert lap.get("/remote", headers=h).status_code == 200
    assert lap.post("/api/remote/login", json={"password": "wrong-password"}, headers=h).status_code == 401
    r = lap.post("/api/remote/login", json={"password": PASSWORD}, headers=h)
    assert r.status_code == 200 and r.json()["ok"], r.text
    me = lap.get("/api/remote/me", headers=h).json()
    assert me["signed_in"] and not me["same_pc"]

    done = pc.get("/api/admin/setup", headers=home).json()
    assert done["complete"] and by_id(done["steps"])["laptop"]["done"]
    assert done["next"] is None                     # Tailscale is on too: nothing left that this use needs
    assert f"http://{PC_TS}:8765/remote" in [link["url"] for link in by_id(done["steps"])["laptop"]["links"]]


def test_laptop_by_tailscale_name_and_strangers(pc):
    remote_view.set_password(PASSWORD)
    name = "mypc.tail1234.ts.net:8765"
    lap = laptop(name)
    assert lap.get("/remote", headers=page_headers(name)).status_code == 200          # this PC's MagicDNS name
    other = "someone-else.tail9999.ts.net:8765"
    assert laptop(other).get("/remote", headers=page_headers(other)).status_code == 403   # not this PC
    stranger = TestClient(server.app, client=("100.99.0.9", 50000))                   # CGNAT, not in the tailnet
    assert stranger.get("/remote", headers=page_headers(f"{PC_TS}:8765")).status_code == 403
    internet = TestClient(server.app, client=("8.8.8.8", 50000))
    assert internet.get("/remote", headers=page_headers(f"{PC_TS}:8765")).status_code == 403
