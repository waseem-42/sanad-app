"""2026-12-05: router address, custom AI providers, other coding agents, DVD screensaver (no network, no real PC)."""
import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

from aitools import agent_registry
from net import lan
from jarvis import providers
from net import router as router_mod

WEB = Path(__file__).resolve().parents[2] / "web"


# ---- router address
@pytest.mark.parametrize("given, want", [("192.168.1.1", "http://192.168.1.1"),
                                         ("http://10.0.0.138:8080/", "http://10.0.0.138:8080"),
                                         ("HTTPS://Router.Local", "https://router.local"), ("", "")])
def test_router_address_is_normalised(given, want):
    assert lan.router_address(given) == want


@pytest.mark.parametrize("bad", ["ftp://1.2.3.4", "http://user:pw@1.2.3.4", "1.2.3.4/admin", "http://x?y=1",
                                 "a b"])
def test_router_address_refuses_paths_and_credentials(bad):
    with pytest.raises(ValueError):
        lan.router_address(bad)


def test_router_configure_drops_the_old_session():
    r = router_mod.Router()
    r.logged_in, r.cookies = True, {"Cookie": "x"}
    r.configure("10.0.0.1")
    assert r.address == "http://10.0.0.1" and not r.logged_in and not r.cookies


@pytest.mark.parametrize("raw", ["a1b2c3d4e5f6", '"a1b2c3d4e5f6"', '{"token": "a1b2c3d4e5f6"}',
                                 "var randcount = 'a1b2c3d4e5f6';",
                                 '<input type="hidden" id="hwonttoken" value="a1b2c3d4e5f6">'])
def test_login_token_variants(raw):
    assert router_mod.parse_login_token(raw) == "a1b2c3d4e5f6"


def test_unknown_router_gets_a_friendly_message():
    with pytest.raises(router_mod.RouterError) as e:
        router_mod.parse_login_token("<html>Welcome to a different router</html>")
    text = router_mod.error_text(e.value)
    assert "Huawei" in text and "Open ports" in text and "token" not in text


# ---- custom AI providers
def test_provider_key_is_never_listed_in_full():
    row = providers.save({"name": "Box", "url": "http://10.0.0.5:11434/v1/", "model": "qwen", "key": "sk-secret-1234"})
    assert row["suffix"] == "1234" and row["has_key"] and "key" not in row and row["url"].endswith("/v1")
    assert all("sk-secret" not in json.dumps(r) for r in providers.listed())
    # editing without a key keeps it; a new address needs it again (a key never follows to another server)
    providers.save({"id": row["id"], "name": "Box", "url": "http://10.0.0.5:11434/v1", "model": "qwen2"})
    assert providers.read(row["id"])["key"] == "sk-secret-1234"
    with pytest.raises(ValueError):
        providers.save({"id": row["id"], "name": "Box", "url": "http://evil.example/v1", "model": "q"})
    providers.remove(row["id"])
    assert providers.listed() == []


@pytest.mark.parametrize("url", ["ftp://x/v1", "http://u:p@x/v1", "http://x/v1?k=1", "nope"])
def test_provider_url_must_be_plain_http(url):
    with pytest.raises(ValueError):
        providers.save({"name": "x", "url": url, "model": "m"})


def test_provider_test_uses_a_fake_server():
    row = providers.save({"name": "Fake", "url": "https://api.example.com/v1", "model": "m", "key": "k-abcd"})

    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v1/chat/completions" and req.headers["authorization"] == "Bearer k-abcd"
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    async def go(handler):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await providers.test(row["id"], c)
    assert asyncio.run(go(reply)).startswith("OK")
    with pytest.raises(ValueError, match="refused the key"):
        asyncio.run(go(lambda req: httpx.Response(401)))


def test_provider_files_never_leave_the_pc():
    import github_sync
    assert github_sync.FORBIDDEN.search("sanad/providers/0123.key")
    assert "/sanad/providers/" in (Path(__file__).resolve().parents[3] / ".gitignore").read_text()


# ---- other coding agents
def test_agents_registry_lists_every_agent_without_crashing():
    rows = agent_registry.discover()
    assert {r["id"] for r in rows} == {"claude", "codex", "antigravity", "copilot"}
    assert all(isinstance(r["installed"], bool) and r["support"] for r in rows)
    assert agent_registry.label("antigravity") == "Google Antigravity" and agent_registry.label("??") == "Claude"


def test_copilot_hooks_call_the_bridge():
    cfg = agent_registry.hook_config("copilot")
    assert cfg["version"] == 1 and all("agent_bridge.py" in h[0]["powershell"] for h in cfg["hooks"].values())


def test_bridge_mcp_is_read_only():
    import agent_bridge
    tools = agent_bridge.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert [t["name"] for t in tools] == ["sanad_status", "sanad_profile", "sanad_brain_search", "sanad_skills", "sanad_skill"]
    assert "error" in agent_bridge.rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                        "params": {"name": "shell"}})


# ---- DVD screensaver (plain ES2017 on the phone; test_source.py checks the syntax)
def test_dvd_bounce_is_wired():
    js, html, css = ((WEB / f).read_text(encoding="utf-8") for f in ("app.js", "index.html", "style.css"))
    assert "function startBounce" in js and 'saverCfg.motion === "bounce"' in js
    assert 'id="saver-burst"' in html and "#saver-burst.on" in css
    admin = (WEB / "admin.html").read_text(encoding="utf-8")
    assert re.search(r'id="s-motion".*data-v="bounce"', admin)


def test_pc_app_has_the_drifting_clouds():
    admin = (WEB / "admin.html").read_text(encoding="utf-8")
    css = (WEB / "admin" / "mila.css").read_text(encoding="utf-8")
    js = (WEB / "admin" / "17-look.js").read_text(encoding="utf-8")
    assert 'id="sky-track"' in admin and 'id="sky-blob"' in admin and "function skyPattern" in js
    assert "@keyframes sky-slide" in css and "prefers-reduced-motion" in css


def test_phone_panel_has_the_same_sky():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'id="sky-track"' in html and 'id="sky-blob"' in html and "function skyPattern" in js
    assert "@keyframes sky-slide" in css and "body.rest .sky-track" in css
    assert "url(\"brand/cloud-pattern.svg\")" not in css   # the old tiled pattern is gone


def test_pocket_has_the_same_sky():
    html = (WEB / "pocket.html").read_text(encoding="utf-8")
    css = (WEB / "pocket.css").read_text(encoding="utf-8")
    js = (WEB / "pocket.js").read_text(encoding="utf-8")
    assert 'id="sky-track"' in html and 'id="sky-blob"' in html and 'id="sky-happy"' in html
    assert "function skyPattern" in js and "@keyframes sky-slide" in css
    assert "html.paused .sky-track" in css and "prefers-reduced-motion" in css
