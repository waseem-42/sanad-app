"""AI Usage + AI Sessions follow one account list (aisync.py, 2026-12-11). Everything runs in a temp home with a fake
hook editor: never the real Claude / Codex settings files."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aitools import agent_registry, agents as agents_mod, aidetect, aisync, quota

INSTALL_HOOKS = Path(__file__).resolve().parents[2] / "install_hooks.py"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(aidetect.Path, "home", classmethod(lambda cls: tmp_path))
    for var in ("LOCALAPPDATA", "APPDATA", "PROGRAMFILES"):
        monkeypatch.setenv(var, str(tmp_path / var))
    for var in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))                 # "~" in aidetect paths (the real ~/.codex)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setitem(aidetect._cache, "rows", [])
    monkeypatch.setattr(aisync, "_failed", {})
    return tmp_path


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def settings_file(home, src):
    return home / ".codex/hooks.json" if src == "codex" else home / (".claude" if src == "default" else f".claude-{src}") / "settings.json"


@pytest.fixture
def hooks(home, monkeypatch):
    """Fake install_hooks --only: writes / clears Sanad's mark in the temp settings file; `broken` ones fail."""
    calls, broken = [], set()

    def fake(src, on):
        calls.append((src, on))
        if src in broken:
            raise ValueError("Could not merge this configuration.")
        put(settings_file(home, src), {"hooks": {"Stop": "curl /api/agent-event"}} if on else {})
    monkeypatch.setattr(agent_registry, "hook_account", fake)
    return calls, broken


def signed_in(home, *profiles, codex=False):
    for p in profiles:
        put(home / f".claude-{p}/.credentials.json", {"claudeAiOauth": {"accessToken": "t"}})
    if codex:
        put(home / ".codex/auth.json", {"tokens": {"access_token": "x"}})


def connected(rid):
    return {r["id"]: r for r in aidetect.scan(0)}[rid]["connected"]


def test_account_ids_join_sessions_and_usage():
    for src, acct in (("work", "claude:work"), ("default", "claude:default"), ("", "claude:default"),
                      ("codex", "codex"), ("antigravity", "antigravity")):
        assert aisync.account_of(src) == acct
    assert aisync.src_of("claude:work") == "work" and aisync.src_of("codex") == "codex"


def test_new_signed_in_account_joins_ai_sessions_by_itself(home, hooks):
    """The bug (arabdesert, 2026-12-11): a new account was in Usage but not in AI Sessions."""
    signed_in(home, "work", "new", codex=True)
    put(settings_file(home, "work"), {"hooks": {"Stop": "curl /api/agent-event"}})          # already hooked
    conf = {"auto": True, "enabled": True}
    assert aisync.reconcile(conf, force=True) == {"claude:new": "added", "codex": "added"}
    assert sorted(hooks[0]) == [("codex", True), ("new", True)]
    for rid in ("claude:work", "claude:new", "codex"):
        assert connected(rid) and aidetect.in_usage({r["id"]: r for r in aidetect.scan()}[rid], conf)
    assert aisync.reconcile(conf) == {}                                                     # in sync: nothing to do


def test_removed_account_loses_its_hooks_signed_out_and_other_ais_are_left_alone(home, hooks):
    signed_in(home, "work")
    put(settings_file(home, "work"), {"hooks": {"Stop": "curl /api/agent-event"}})
    put(settings_file(home, "gone"), {"hooks": {"Stop": "curl /api/agent-event"}})          # signed out, hooked
    (home / "LOCALAPPDATA/Programs/Antigravity").mkdir(parents=True)                        # sessions, no usage
    assert aisync.reconcile({"auto": True, "removed": ["claude:work"]}, force=True) == {"claude:work": "removed"}
    assert not connected("claude:work") and connected("claude:gone")
    assert hooks[0] == [("work", False)]
    assert not any(r["linked"] for r in aisync.report({}) if r["id"] == "antigravity")


def test_track_changes_both_and_a_failed_edit_changes_neither(home, hooks):
    calls, broken = hooks
    signed_in(home, "a", "b")
    rows = [r for r in aidetect.scan(0) if r["id"] in ("claude:a", "claude:b")]
    broken.add("b")
    conf, done, failed = aisync.track({"auto": False}, rows, True)
    assert [r["id"] for r in done] == ["claude:a"] and [r["id"] for r, _ in failed] == ["claude:b"]
    assert conf["added"] == ["claude:a"] and conf["enabled"]                     # b: not in Usage either
    assert connected("claude:a") and not connected("claude:b")
    assert {r["id"]: r["sync_error"] for r in aisync.report(conf)}["claude:b"]  # shown in Check for AI
    broken.clear()                                                               # the user fixed the file
    assert aisync.reconcile(conf, force=True) == {}                              # b isn't followed: still in sync
    conf, done, failed = aisync.track(conf, [r for r in aidetect.scan(0) if r["id"] == "claude:a"], False)
    assert conf["removed"] == ["claude:a"] and conf["added"] == [] and not failed and not connected("claude:a")


def test_failed_hook_edit_waits_before_retrying_unless_check_for_ai(home, hooks):
    calls, broken = hooks
    signed_in(home, "x")
    broken.add("x")
    conf = {"auto": True}
    assert "merge" in aisync.reconcile(conf, force=True)["claude:x"]
    assert aisync.reconcile(conf) == {} and len(calls) == 1                     # not every minute
    broken.clear()
    assert aisync.reconcile(conf, force=True) == {"claude:x": "added"}          # Check for AI retries now
    assert not aisync.report(conf)[0]["sync_error"]


def test_switching_auto_off_keeps_what_is_followed(home, hooks):
    signed_in(home, "a", codex=True)
    before = {"auto": True, "enabled": True, "added": [], "removed": ["codex"]}
    aisync.reconcile(before, force=True)
    after = aisync.keep_followed(before, {**before, "auto": False})
    assert after["added"] == ["claude:a"] and after["removed"] == ["codex"]
    assert aisync.reconcile(after, force=True) == {}                             # nothing unhooked
    assert aisync.keep_followed(after, {**after, "added": []})["added"] == []    # only on the auto on → off switch


def test_sessions_carry_their_account_and_go_when_it_is_removed():
    async def run():
        pushed, turns = [], []

        async def notify():
            pushed.append(1)
        a = agents_mod.Agents(notify)
        a.on_turn = turns.append
        for src, sid in (("work", "s1"), ("home", "s2"), ("codex", "s3")):
            await a.hook_event(src, {"hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": "D:/p"})
        assert {s["account"] for s in a.snapshot()["sessions"]} == {"claude:work", "claude:home", "codex"}
        await a.hook_event("codex", {"hook_event_name": "Stop", "session_id": "s3"})
        assert turns == ["codex"]
        n = len(pushed)
        assert await a.forget({"claude:work"}) and len(pushed) == n + 1
        assert {s["account"] for s in a.snapshot()["sessions"]} == {"claude:home", "codex"}
        assert not await a.forget({"claude:nobody"}) and len(pushed) == n + 1
    asyncio.run(run())


def test_a_finished_codex_turn_reads_codex_usage_now_claude_keeps_its_pace():
    q = quota.Quota(notify=None)
    q.data = {"codex": {"ai": "codex"}, "claude:work": {"ai": "claude"}}
    q._next = {"codex": 9e12, "claude:work": 9e12}
    q.nudge("codex")
    q.nudge("claude:work")
    q.nudge("claude:unknown")
    assert q._next == {"codex": 0, "claude:work": 9e12}


def test_install_hooks_only_edits_one_account(tmp_path):
    """The real install_hooks.py, in a temp home: --only adds / removes one profile, and "default" is ~/.claude even
    when it runs inside another profile's session (CLAUDE_CONFIG_DIR, fixed 2026-12-11)."""
    for p in (".claude", ".claude-a", ".claude-b"):
        put(tmp_path / p / "settings.json", {"theme": "dark"})
    env = {**os.environ, "USERPROFILE": str(tmp_path), "HOME": str(tmp_path),
           "CLAUDE_CONFIG_DIR": str(tmp_path / ".claude-a")}
    env.pop("CODEX_HOME", None)

    def run(*args):
        return subprocess.run([sys.executable, str(INSTALL_HOOKS), *args], env=env, capture_output=True, text=True,
                              timeout=60)

    def has(p):
        return "src=" in (tmp_path / p / "settings.json").read_text(encoding="utf-8")
    assert run("--only", "a").returncode == 0
    assert has(".claude-a") and not has(".claude-b") and not has(".claude")
    assert json.loads((tmp_path / ".claude-a/settings.json").read_text(encoding="utf-8"))["theme"] == "dark"
    assert run("--only", "default").returncode == 0
    assert "src=default" in (tmp_path / ".claude/settings.json").read_text(encoding="utf-8") and not has(".claude-b")
    assert run("--only", "a", "--remove").returncode == 0 and not has(".claude-a") and has(".claude")
    assert run("--only", "nobody").returncode == 1


def test_claude_and_codex_hooks_only_go_through_the_one_list():
    with pytest.raises(ValueError):
        agent_registry.connect("claude", "hooks")


def test_remove_in_the_hub_changes_settings_hooks_and_open_sessions_together(home, hooks, monkeypatch):
    """ui.ai_usage (the /admin button and Jarvis): Remove takes the account out of Usage, its hooks and its live
    sessions in one go; a failed hook edit leaves all three as they were."""
    import server as S
    monkeypatch.setitem(S.settings, "quota", {"enabled": True, "auto": True, "added": [], "removed": []})
    monkeypatch.setattr(S, "save_settings", lambda s: None)
    monkeypatch.setattr(S.agents, "sessions", {})
    calls, broken = hooks
    signed_in(home, "work", "home")
    for p in ("work", "home"):
        put(settings_file(home, p), {"hooks": {"Stop": "curl /api/agent-event"}})

    async def run():
        for src in ("work", "home"):
            await S.agents.hook_event(src, {"hook_event_name": "UserPromptSubmit", "session_id": src, "cwd": "D:/p"})
        broken.add("home")
        bad = await S.ui.ai_usage("home", False)
        assert "stays as it was" in bad and S.settings["quota"]["removed"] == []
        assert connected("claude:home") and "home:home" in S.agents.sessions
        text = await S.ui.ai_usage("work", False)
        assert "removed from Usage and AI Sessions" in text
        assert S.settings["quota"]["removed"] == ["claude:work"] and not connected("claude:work")
        assert set(S.agents.sessions) == {"home:home"}
    asyncio.run(run())
