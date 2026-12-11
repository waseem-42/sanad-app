"""Facts Jarvis learns by himself (learn.py) and "Always allow" rules for Claude Code prompts (approvals.py)."""
import asyncio

import pytest

from aitools import approvals
from jarvis import learn
from jarvis import me
from conftest import ask
from jarvis.phrases import ALLOW, ALWAYS


# ------------------------------------------------------------------ approval rules
@pytest.mark.parametrize("cmd,prefix", [
    ("git status", "git status"),
    ("git status -s", "git status"),
    ("git diff --stat HEAD~1", "git diff"),
    ("git push --force origin main", "git push --force origin main"),     # risky: only this exact command
    ("git reset --hard", "git reset --hard"),
    ("ls -la src", "ls"),
    ("Get-ChildItem -Recurse", "Get-ChildItem"),
    ("npm test", "npm test"),
    ("npm run build -- --prod", "npm run build"),
    ("uv run pytest -q", "uv run pytest"),
    ("uv run python evil.py", "uv run python evil.py"),                 # an interpreter: never wide
    ("python -m pytest tests", "python -m pytest"),
    ("python -m pip install x", "python -m pip install x"),
    ("python script.py", "python script.py"),
    ("adb shell rm -rf /sdcard", "adb shell rm -rf /sdcard"),
    ("adb devices", "adb devices"),
    ("gh pr view 12", "gh pr view"),
    ("gh api -X DELETE /repos/x", "gh api -X DELETE /repos/x"),
    ("rm -rf build", "rm -rf build"),
    ("git status && rm -rf /", "git status && rm -rf /"),
    ("foo -m bar", "foo -m bar"),
    # 2026-12-10 review: options / forms that run a program never get a wide rule
    ("rg --pre=evil.bat foo", "rg --pre=evil.bat foo"),
    ("rg foo src", "rg foo src"),
    ("sort --compress-program=evil.bat x", "sort --compress-program=evil.bat x"),
    ("git fetch --upload-pack=evil.bat origin", "git fetch --upload-pack=evil.bat origin"),
    ("git grep foo", "git grep foo"),
    ("git reflog expire --expire=now --all", "git reflog expire --expire=now --all"),
    ("git log --output=C:/x.bat", "git log --output=C:/x.bat"),
    ("Get-Content (Start-Process calc)", "Get-Content (Start-Process calc)"),
    ("echo {calc}", "echo {calc}"),
])
def test_command_prefix(cmd, prefix):
    assert approvals.command_prefix(cmd) == prefix


def rule(kind, value, project="Sanad"):
    return {"kind": kind, "value": value, "project": project}


CWD = r"C:\Projects\Sanad"


@pytest.mark.parametrize("r,tool,ti,cwd,ok", [
    (rule("command", "git status"), "Bash", {"command": "git status -s"}, CWD, True),
    (rule("command", "git status"), "Bash", {"command": "git  status"}, CWD, True),
    (rule("command", "git status"), "Bash", {"command": "git status; rm -rf /"}, CWD, False),
    (rule("command", "git status"), "Bash", {"command": "git status | tee x"}, CWD, False),
    (rule("command", "git status"), "Bash", {"command": "git status > out.txt"}, CWD, False),
    (rule("command", "git status"), "Bash", {"command": "git status $(rm x)"}, CWD, False),
    (rule("command", "git status"), "Bash", {"command": "git statusx"}, CWD, False),
    (rule("command", "git status"), "Bash", {"command": "git status"}, r"D:\Other\Project", False),
    (rule("command", "git status", ""), "Bash", {"command": "git status"}, r"D:\Other\Project", True),
    (rule("command", "git status"), "Read", {"command": "git status"}, CWD, False),
    (rule("command", "a && b"), "Bash", {"command": "a && b"}, CWD, True),             # exact chained rule
    (rule("command", "a && b"), "Bash", {"command": "a && b && c"}, CWD, False),
    (rule("edit", CWD), "Edit", {"file_path": CWD + r"\sanad\hub\brain.py"}, CWD, True),
    (rule("edit", CWD), "Write", {"file_path": CWD + r"\notes.txt"}, CWD, True),
    (rule("edit", CWD), "Edit", {"file_path": CWD + r"\..\Other\x.py"}, CWD, False),
    (rule("edit", CWD), "Edit", {"file_path": r"C:\Projects\Sanad2\x.py"}, CWD, False),
    (rule("edit", CWD), "Edit", {"file_path": CWD + r"\.claude\settings.json"}, CWD, False),
    (rule("edit", CWD), "Edit", {"file_path": CWD + r"\.git\config"}, CWD, False),
    (rule("edit", CWD), "Write", {"file_path": CWD + r"\.env"}, CWD, False),
    (rule("edit", CWD), "Read", {"file_path": CWD + r"\x.py"}, CWD, False),
    (rule("read", CWD), "Read", {"file_path": CWD + r"\x.py"}, CWD, True),
    (rule("fetch", "python.org", ""), "WebFetch", {"url": "https://docs.python.org/3/"}, CWD, True),
    (rule("fetch", "python.org", ""), "WebFetch", {"url": "https://evilpython.org/"}, CWD, False),
    (rule("tool", "WebSearch"), "WebSearch", {"query": "x"}, CWD, True),
    (rule("tool", "ExitPlanMode"), "ExitPlanMode", {"plan": "x"}, CWD, False),
    # 2026-12-10 review: rules that used to auto-approve running a program
    (rule("command", "Get-Content"), "PowerShell", {"command": "Get-Content (Start-Process calc)"}, CWD, False),
    (rule("command", "echo"), "PowerShell", {"command": "echo (Invoke-WebRequest http://x)"}, CWD, False),
    (rule("command", "Get-ChildItem"), "PowerShell", {"command": "Get-ChildItem -Recurse"}, CWD, False),   # exact only
    (rule("command", "Get-ChildItem -Recurse"), "PowerShell", {"command": "Get-ChildItem -Recurse"}, CWD, True),
    (rule("command", "ls"), "PowerShell", {"command": "ls (calc)"}, CWD, False),
    (rule("command", "ls"), "Bash", {"command": "ls (calc)"}, CWD, False),
    (rule("command", "rg"), "Bash", {"command": "rg --pre=evil.bat foo"}, CWD, False),
    (rule("command", "sort"), "Bash", {"command": "sort --compress-program=evil.bat x"}, CWD, False),
    (rule("command", "git fetch"), "Bash", {"command": "git fetch --upload-pack=evil.bat origin"}, CWD, False),
    (rule("command", "git log"), "Bash", {"command": "git log --output=x.bat"}, CWD, False),
    (rule("command", "git log"), "Bash", {"command": "git log --oneline -5"}, CWD, True),
    (rule("tool", "Monitor"), "Monitor", {"command": "calc"}, CWD, False),        # a tool that runs a command
])
def test_rule_matches(r, tool, ti, cwd, ok):
    assert approvals.rule_matches(r, tool, ti, cwd) is ok


def test_suggest_rule():
    r = approvals.suggest_rule("Bash", {"command": "git log --oneline -5"}, CWD)
    assert r["kind"] == "command" and r["value"] == "git log" and r["project"] == "Sanad"
    assert "git log" in r["label"] and "Sanad" in r["label"]
    r = approvals.suggest_rule("Edit", {"file_path": CWD + r"\a.py"}, CWD)
    assert r == {"kind": "edit", "value": CWD, "project": "Sanad", "label": "Edit files in Sanad"}
    assert approvals.suggest_rule("Edit", {"file_path": r"C:\Windows\x.ini"}, CWD) is None      # outside the project
    assert approvals.suggest_rule("ExitPlanMode", {"plan": "x"}, CWD) is None
    assert approvals.suggest_rule("WebFetch", {"url": "https://www.github.com/a"}, CWD)["value"] == "github.com"
    r = approvals.suggest_rule("PowerShell", {"command": "Get-ChildItem -Recurse src"}, CWD)
    assert r["value"] == "Get-ChildItem -Recurse src" and "commands" not in r["label"]       # PowerShell: exact only
    assert approvals.suggest_rule("Monitor", {"command": "tail -f x.log"}, CWD) is None


def test_one_off_scripts_get_no_always_and_labels_stay_short():
    """2026-12-07: a heredoc python script's whole text was the "Always" label: the J6's card pushed Allow off the
    screen and the hint filled it. A script gets no Always; a long exact command a clipped label."""
    script = "cd /d/x && python - <<'EOF'\nimport io\nprint(1)\nEOF"
    assert approvals.suggest_rule("Bash", {"command": script}, CWD) is None
    assert approvals.suggest_rule("PowerShell", {"command": "Get-Thing " + "-x " * 80}, CWD) is None
    r = approvals.suggest_rule("Bash", {"command": "curl -s http://127.0.0.1:8765/api/admin/some/long/path?x=1"}, CWD)
    assert r["value"].startswith("curl -s http") and len(r["value"]) > 50     # the rule itself is still exact
    assert len(r["label"]) <= approvals.LABEL_CMD + len("“” in Sanad") and "…" in r["label"]


def test_always_saves_a_rule_and_next_request_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(approvals, "RULES_FILE", tmp_path / "rules.json")

    async def flow():
        sent = []

        async def notify(items, new):
            sent.append(items)
        ap = approvals.Approvals(notify)
        payload = {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": CWD}
        info = ap.build("default", payload, 30)
        assert info["always"]

        async def gone():
            return False
        task = asyncio.create_task(ap.ask(info, gone, approvals.suggest_rule("Bash", payload["tool_input"], CWD)))
        await asyncio.sleep(0.05)
        assert ap.decide(info["id"], "always")
        return await task
    assert asyncio.run(flow()) == "allow"
    r = approvals.match_rule("Bash", {"command": "git status --short"}, CWD)
    assert r and r["uses"] == 1
    assert approvals.match_rule("Bash", {"command": "git push"}, CWD) is None
    assert approvals.load_rules()[0]["uses"] == 1


def test_always_needs_a_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(approvals, "RULES_FILE", tmp_path / "rules.json")

    async def flow():
        async def notify(items, new):
            pass
        ap = approvals.Approvals(notify)
        info = ap.build("default", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "x"}, "cwd": CWD}, 30)
        assert info["always"] == ""

        async def gone():
            return False
        task = asyncio.create_task(ap.ask(info, gone, None))
        await asyncio.sleep(0.05)
        assert not ap.decide(info["id"], "always")       # plans: never a rule
        assert ap.decide(info["id"], "deny")
        return await task
    assert asyncio.run(flow()) == "deny"
    assert approvals.load_rules() == []


@pytest.mark.parametrize("said,always", [
    ("always allow", True), ("Always.", True), ("allow always", True), ("Jarvis, always allow it", True),
    ("yes always", True), ("allow it from now on", True), ("don't ask again", True), ("دايم", True),
    ("allow", False), ("yes", False), ("always open chrome", False),
])
def test_always_phrase(said, always):
    assert bool(ALWAYS.match(said)) is always
    if not always and said in ("allow", "yes"):
        assert ALLOW.match(said)


# ------------------------------------------------------------------ learning facts
@pytest.fixture
def learning(tmp_path, monkeypatch):
    monkeypatch.setattr(learn, "FILE", tmp_path / "learn.json")
    settings = {"memory": {"learn": "ask"}}
    saved = []
    changed = []
    learn.configure(lambda: settings, lambda s: saved.append(dict(s["memory"])), lambda: changed.append(1))
    learn._queue.clear()
    yield settings, saved, changed
    learn.configure(None, None, None)
    learn._queue.clear()


@pytest.mark.parametrize("out,facts", [
    ('["The user plays Deadlock on weekends."]', ["The user plays Deadlock on weekends."]),
    ('Here you go:\n```json\n["The user\'s brother is called Omar", "The user works night shifts."]\n```',
     ["The user's brother is called Omar.", "The user works night shifts."]),
    ("[]", []),
    ("", []),
    ("<think>hmm</think>[]", []),
    ('["Jarvis opened Chrome.", "The user likes dark themes."]', ["The user likes dark themes."]),
    ("- The user lives in Riyadh.\n- The user has a cat.", ["The user lives in Riyadh.", "The user has a cat."]),
    ("Nothing worth remembering.", []),
    ('["The user likes tea.", "the user likes tea."]', ["The user likes tea."]),
])
def test_parse(out, facts):
    assert learn.parse(out) == facts


def test_note_filters(learning):
    assert not learn.note("open chrome", "Opened Chrome.")                       # short command
    assert not learn.note("what is the capital of France", "Paris.")             # not about the user
    assert learn.note("I play Deadlock with my friends every weekend", "Nice.")
    assert learn.note("أنا أشتغل في الدوام الليلي هذا الشهر", "Okay.")
    learning[0]["memory"]["learn"] = "off"
    assert not learn.note("I play Valorant with my brother", "Nice.")


def test_ready_waits_for_idle(learning, monkeypatch):
    learn.note("I play Deadlock with my friends every weekend", "Nice.")
    assert not learn.ready()
    import time
    assert learn.ready(time.time() + learn.IDLE_S + 1)
    batch = learn.take_batch()
    assert len(batch) == 1 and not learn.ready(time.time() + 999)
    learn.put_back(batch)
    system, user = learn.build_prompt(learn.take_batch())
    assert "JSON array" in system and user.startswith("User: I play Deadlock")


def test_offer_ask_then_keep_and_skip(learning):
    _, _, changed = learning
    new = learn.offer(["The user plays Deadlock on weekends.", "The user's brother is called Omar."])
    assert len(new) == 2 and me.load() == [] and len(learn.pending()) == 2 and changed
    assert learn.decide(new[0]["id"], True) == 1
    assert [f["text"] for f in me.load()] == ["The user plays Deadlock on weekends."]
    assert learn.decide(new[1]["id"], False) == 1
    assert learn.pending() == []
    # known and skipped facts are not offered again (also near-duplicates)
    assert learn.offer(["The user plays Deadlock on the weekends.", "The user's brother is called Omar."]) == []
    assert "Deadlock" in me.for_prompt()


def test_offer_auto(learning):
    learning[0]["memory"]["learn"] = "auto"
    new = learn.offer(["The user has a cat named Luna."])
    assert new and learn.pending() == [] and me.load()[0]["text"] == "The user has a cat named Luna."


def test_decide_all(learning):
    learn.offer(["The user has a cat.", "The user likes tea.", "The user lives in Riyadh."])
    assert learn.decide("all", True) == 3 and len(me.load()) == 3 and learn.pending() == []
    assert learn.decide("all", True) == 0


@pytest.mark.parametrize("said,mode", [
    ("learn on your own", "auto"), ("you can save things without asking me", "auto"),
    ("remember things by yourself", "auto"), ("don't ask me before saving", "auto"),
    ("ask me first", "ask"), ("ask me before you remember anything", "ask"),
    ("stop learning", "off"), ("don't learn anything about me", "off"),
])
def test_voice_mode(learning, said, mode):
    settings, saved, _ = learning
    assert learn.quick(said) is not None
    assert settings["memory"]["learn"] == mode and saved[-1]["learn"] == mode


def test_voice_list_keep_skip(learning):
    assert learn.quick("what did you learn") == "Nothing new is waiting."
    learn.offer(["The user's car is a Camry.", "The user is a nurse."])
    said = learn.quick("what have you learned about me")
    assert "Your car is a Camry." in said and "You are a nurse." in said
    assert learn.quick("keep what you learned") == "Kept 2 things."
    assert learn.quick("skip everything you learned") == "Nothing is waiting."


def test_brain_quick_routes_learning_before_remember(jarvis, learning):
    """"remember things by yourself" is a setting, not a fact to save."""
    reply, tools, _ = asyncio.run(ask(jarvis, "Hey Jarvis, remember things by yourself."))
    assert reply and "without asking" in reply
    assert me.load() == []
    reply, _, _ = asyncio.run(ask(jarvis, "Remember that my car is a Camry."))
    assert "remember" in reply.lower() and me.load()
