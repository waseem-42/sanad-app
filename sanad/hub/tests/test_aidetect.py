"""Check for AI (aidetect.py) + AI usage readers (quota.py), 2026-12-10. Everything runs in a temp home: never the
real Claude / Codex folders, never the network."""
import asyncio
import json
import shutil
import time

import pytest

from aitools import aidetect
from aitools import quota


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(aidetect.Path, "home", classmethod(lambda cls: tmp_path))
    for var in ("LOCALAPPDATA", "APPDATA", "PROGRAMFILES"):
        monkeypatch.setenv(var, str(tmp_path / var))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setitem(aidetect._cache, "rows", [])
    return tmp_path


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_catalog_is_one_entry_per_ai():
    ids = [a.id for a in aidetect.CATALOG]
    assert len(ids) == len(set(ids))
    assert all(a.usage in quota.READERS for a in aidetect.CATALOG if a.usage)


def test_claude_app_profile_is_signed_in_not_signed_out(home):
    """The bug: ~/.claude/.credentials.json held only plugin MCP tokens (the Claude app keeps the login itself), so
    the phone said "default · not signed in" while ~/.claude.json named the signed-in account."""
    put(home / ".claude/.credentials.json", {"mcpOAuth": {"plugin:x": {"accessToken": "mcp"}}})
    put(home / ".claude.json", {"oauthAccount": {"accountUuid": "u1", "displayName": "Me"}})
    assert aidetect.claude_login(home / ".claude") == {"state": "app", "plan": "", "account": "Me"}
    put(home / ".claude-work/.credentials.json", {"claudeAiOauth": {"accessToken": "t", "subscriptionType": "max"}})
    assert aidetect.claude_login(home / ".claude-work")["state"] == "token"
    assert aidetect.claude_login(home / ".claude-work")["plan"] == "Max"
    (home / ".claude-empty").mkdir()
    put(home / ".claude-empty/settings.json", {})
    assert aidetect.claude_login(home / ".claude-empty")["state"] == "none"


def test_scan_finds_ais_and_their_sign_in(home):
    put(home / ".claude/.credentials.json", {"mcpOAuth": {}})
    put(home / ".claude.json", {"oauthAccount": {"accountUuid": "u1"}})
    put(home / ".claude-home/.credentials.json", {"claudeAiOauth": {"accessToken": "t"}})
    put(home / ".claude-off/settings.json", {})
    put(home / ".codex/auth.json", {"tokens": {"access_token": "x"}})
    (home / "LOCALAPPDATA/Packages/Claude_abc").mkdir(parents=True)
    (home / ".ollama").mkdir()
    rows = {r["id"]: r for r in aidetect.scan(0)}
    assert rows["claude:default"]["how"] == "signed in through the Claude app" and rows["claude:default"]["signed_in"]
    assert rows["claude:home"]["how"] == "signed in"
    assert rows["claude:off"]["how"] == "not signed in" and not rows["claude:off"]["signed_in"]
    assert rows["codex"]["signed_in"] is True and rows["codex"]["usage"] == "codex"
    assert rows["ollama"]["how"] == "installed" and rows["ollama"]["signed_in"] is None
    assert "cursor" not in rows and "gemini" not in rows            # not on this (temp) PC
    conf = {"auto": True}
    assert {r["id"] for r in aidetect.usage_accounts(conf, 0)} == {"claude:default", "claude:home", "codex"}


def test_usage_auto_add_remove(home):
    rows = [{"id": "codex", "usage": "codex", "signed_in": True}, {"id": "x", "usage": "", "signed_in": True},
            {"id": "claude:off", "usage": "claude", "signed_in": False}]
    assert [r["id"] for r in rows if aidetect.in_usage(r, {})] == ["codex"]                # auto is the default
    off = aidetect.set_usage({"auto": True, "enabled": True}, "codex", False)
    assert not aidetect.in_usage(rows[0], off) and off["removed"] == ["codex"]
    back = aidetect.set_usage(off, "codex", True)
    assert aidetect.in_usage(rows[0], back) and back["removed"] == [] and back["enabled"]
    assert aidetect.in_usage(rows[0], {"auto": False, "added": ["codex"]})
    assert not aidetect.in_usage(rows[0], {"auto": False})


def test_find_by_ai_profile_or_name():
    rows = [{"id": "claude:home", "ai": "claude", "label": "home", "name": "Claude Code · home"},
            {"id": "claude:work", "ai": "claude", "label": "work", "name": "Claude Code · work"},
            {"id": "copilot", "ai": "copilot", "label": "GitHub Copilot (VS Code)", "name": "GitHub Copilot (VS Code)"}]
    assert [r["id"] for r in aidetect.find(rows, "Work")] == ["claude:work"]
    assert len(aidetect.find(rows, "claude")) == 2
    assert [r["id"] for r in aidetect.find(rows, "copilot")] == ["copilot"]
    assert aidetect.find(rows, "") == [] and aidetect.find(rows, "cursor") == []


def _rollout(home, rl):
    f = home / ".codex/sessions/2026/12/09/rollout-2026-12-09T17-06-04-a.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join([json.dumps({"type": "session_meta"}),
                            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": rl}}),
                            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": None}})]),
                 encoding="utf-8")


def test_codex_limits_from_its_own_logs(home):
    now = time.time()
    _rollout(home, {"primary": {"used_percent": 70.0, "window_minutes": 300, "resets_at": now + 3600},
                    "secondary": {"used_percent": 35.0, "window_minutes": 10080, "resets_at": now - 5}})
    limits, when = quota.codex_limits(str(home / ".codex"), now)
    assert [(l["label"], l["pct"]) for l in limits] == [("5h", 70.0), ("Week", 0.0)]   # the week already reset
    assert limits[0]["resets"] == int((now + 3600) * 1000) and when > 0
    assert quota.codex_limits(str(home / "nowhere")) == ([], 0.0)


def test_usage_rows_app_note_and_codex(home, monkeypatch):
    now = time.time()
    _rollout(home, {"primary": {"used_percent": 12, "window_minutes": 300, "resets_at": now + 60}})
    accounts = [{"id": "claude:default", "ai": "claude", "label": "default", "usage": "claude", "login": "app",
                 "how": "signed in through the Claude app", "home": str(home / ".claude")},
                {"id": "codex", "ai": "codex", "label": "Codex", "usage": "codex", "login": "token",
                 "how": "signed in", "home": str(home / ".codex")}]
    monkeypatch.setattr(aidetect, "usage_accounts", lambda conf, max_age=0: accounts)
    q = quota.Quota(notify=None, conf=lambda: {})
    q.enabled = True

    class NoNet:
        async def get(self, *a, **k):
            raise AssertionError("no network in tests")
    assert asyncio.run(q.tick(NoNet()))
    snap = {p["id"]: p for p in q.snapshot()}
    assert snap["claude:default"]["profile"] == "default" and not snap["claude:default"]["error"]
    assert "Claude app" in snap["claude:default"]["note"]
    assert snap["codex"]["limits"][0]["pct"] == 12 and snap["codex"]["profile"] == "Codex"
    assert "Codex: five hour 12%" in q.summary()
    accounts.pop()                                                   # removed from Usage → gone from the phone
    asyncio.run(q.tick(NoNet()))
    assert [p["id"] for p in q.snapshot()] == ["claude:default"]


def test_new_account_shows_while_the_usage_server_is_busy(home, monkeypatch):
    """A just-signed-in profile the usage server answers 429 for used to be hidden from the card until it answered."""
    import httpx
    creds = home / ".claude-new" / ".credentials.json"
    creds.parent.mkdir(parents=True)
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "t", "subscriptionType": "pro",
                                                   "expiresAt": (time.time() + 3600) * 1000}}), encoding="utf-8")
    accounts = [{"id": "claude:new", "ai": "claude", "label": "new", "usage": "claude", "login": "token",
                 "how": "signed in", "home": str(creds.parent)}]
    monkeypatch.setattr(aidetect, "usage_accounts", lambda conf, max_age=0: accounts)
    q = quota.Quota(notify=None, conf=lambda: {})

    class Busy:
        async def get(self, url, **k):
            return httpx.Response(429, headers={"retry-after": "600"}, request=httpx.Request("GET", url))
    assert asyncio.run(q.tick(Busy()))
    snap = q.snapshot()
    assert [p["profile"] for p in snap] == ["new"]
    assert snap[0]["plan"] == "Pro" and "usage server busy" in snap[0]["note"] and not snap[0]["error"]


def test_describe_speaks_plainly():
    assert aidetect.describe([]) == "I didn't find any AI tools on this PC."
    text = aidetect.describe([{"ai": "claude", "label": "home", "name": "Claude Code · home", "how": "signed in",
                               "in_usage": True, "connected": False},
                              {"ai": "ollama", "label": "Ollama", "name": "Ollama", "how": "installed",
                               "in_usage": False, "connected": False}])
    assert text == "Found 2: Claude home (signed in), in Usage; Ollama."
