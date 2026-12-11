"""Phone notifications when an AI asks the user something (aialerts.py, 2026-12-05)."""
import asyncio

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from aitools import aialerts
from routes import routes_share


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(aialerts, "_alerts", aialerts.deque(maxlen=aialerts.KEEP))
    monkeypatch.setattr(aialerts, "_open", {})
    monkeypatch.setattr(aialerts, "_seq", 0)
    monkeypatch.setattr(aialerts, "_event", None)
    monkeypatch.setattr(aialerts, "_last_poll", 0.0)   # else an earlier poll makes "no phone" wait the full 30 s
    monkeypatch.setattr(aialerts, "_get_settings", lambda: {"approvals": {}})


def ev(event, sid="s1", **kw):
    return dict({"hook_event_name": event, "session_id": sid, "cwd": "C:/Projects/Safi"}, **kw)


def test_permission_question_waiting_and_clear():
    a = aialerts.on_hook("work", ev("PermissionRequest", tool_name="Bash",
                                      tool_input={"command": "npm run build\nnpm test", "description": "x"}))
    assert a["kind"] == "permission" and "Safi" in a["title"] and a["text"] == "npm run build"
    # Claude Code's own permission_prompt for the same request: one notification, not two
    assert aialerts.on_hook("work", ev("Notification", notification_type="permission_prompt",
                                         message="Claude needs your permission to use Bash")) is None
    q = aialerts.on_hook("work", ev("PermissionRequest", "s2", tool_name="AskUserQuestion",
                                      tool_input={"questions": [{"question": "Which database should we use?"}]}))
    assert q["kind"] == "question" and q["text"] == "Which database should we use?" and q["title"].startswith("Claude asks you")
    # "waiting for your input" = it just finished: not a question, no notification (user's choice, 2026-12-05)
    assert aialerts.on_hook("codex", ev("Notification", "s3", notification_type="idle_prompt",
                                        message="Codex is waiting for your input")) is None
    c = aialerts.on_hook("work", ev("PostToolUse"))                  # answered on the PC: the phone drops it
    assert c["kind"] == "clear" and c["key"] == "work:s1"
    assert aialerts.on_hook("work", ev("PostToolUse")) is None      # nothing open any more
    assert aialerts.on_hook("work", ev("Notification", notification_type="auth_success")) is None
    assert aialerts.on_hook("work", dict(ev("PermissionRequest", tool_name="Bash"), cwd="C:/x/.jarvis")) is None
    assert [x["id"] for x in aialerts.since(1)] == [2, 3]   # the question and the clear (no "waiting" one)
    assert len(aialerts.since(4, "another-boot")) == 3                 # the hub restarted: everything is new again


def test_off_by_setting_and_file_contents_never_sent(monkeypatch):
    big = "SECRET LINE\n" * 50
    a = aialerts.on_hook("work", ev("PermissionRequest", tool_name="Write",
                                      tool_input={"file_path": "D:/p/notes.txt", "content": big}))
    assert a["text"] == "notes.txt" and "SECRET" not in str(a)
    monkeypatch.setattr(aialerts, "_get_settings", lambda: {"approvals": {"phone_alerts": False}})
    assert aialerts.on_hook("work", ev("PermissionRequest", "s9", tool_name="Bash", tool_input={"command": "ls"})) is None


def test_long_poll_endpoint():
    app = FastAPI()
    app.include_router(routes_share.router)
    client = TestClient(app)
    first = client.get("/api/pocket/alerts").json()
    assert first["ok"] and first["alerts"] == [] and first["last"] == 0 and first["on"]
    aialerts.on_hook("work", ev("PermissionRequest", tool_name="Bash", tool_input={"command": "git push"}))
    got = client.get(f"/api/pocket/alerts?after=0&boot={first['boot']}&wait=5").json()
    assert [a["text"] for a in got["alerts"]] == ["git push"] and got["last"] == 1
    empty = client.get(f"/api/pocket/alerts?after=1&boot={first['boot']}&wait=0.2").json()
    assert empty["alerts"] == []


async def test_wait_wakes_up_when_an_alert_comes():
    async def later():
        await asyncio.sleep(0.1)
        aialerts.on_hook("work", ev("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"}))
    t = asyncio.create_task(later())
    got = await aialerts.wait(0, aialerts.BOOT, 5)
    await t
    assert got and got[0]["kind"] == "permission"


async def test_jarvis_turns_it_on_and_off(jarvis_real):
    out = await jarvis_real.call_tool("phone_alerts", {})
    assert "tell your phone" in out
    await jarvis_real.call_tool("phone_alerts", {"on": False})
    assert ("set_phone_alerts", (False,), {}) in jarvis_real.hub.calls


@pytest.fixture
def jarvis_real(tmp_path, monkeypatch):
    from jarvis import brain
    from conftest import FakeHub
    return brain.Brain(FakeHub())


# ---------------------------------------------------------------- answering from the phone (blocking hook)
class _UI:
    clients: set = set()

    def __init__(self):
        self.events = []

    async def send_all(self, msg):
        pass

    async def event(self, kind, text):
        self.events.append((kind, text))

    async def send_admins(self, msg):
        pass


class _Req:
    def __init__(self, payload):
        self._b = __import__("json").dumps(payload).encode()

    async def body(self):
        return self._b

    async def is_disconnected(self):
        return False


@pytest.fixture
def hook(monkeypatch, tmp_path):
    import sys
    import types
    from aitools import approvals
    stub = sys.modules.get("server")
    if stub is None or not getattr(stub, "IS_TEST_STUB", False):
        stub = types.ModuleType("server")
        stub.IS_TEST_STUB = True
        monkeypatch.setitem(sys.modules, "server", stub)
    from routes import routes_phone
    monkeypatch.setattr(routes_phone, "S", stub)
    stub.settings = {"approvals": {"enabled": True, "rules": False, "timeout_seconds": 30}}
    stub.ui = _UI()
    stub.night = types.SimpleNamespace(active=False)

    async def notify(items, new):
        pass
    stub.approvals = approvals.Approvals(notify)
    monkeypatch.setattr(approvals, "RULES_FILE", tmp_path / "rules.json")
    return routes_phone, stub


def _answer_when_asked(stub, fn):
    async def go():
        while not stub.approvals._pending:
            await asyncio.sleep(0.01)
        aid = next(iter(stub.approvals._pending))
        return fn(aid)
    return go()


def test_no_phone_listening_means_no_wait(hook):
    routes_phone, stub = hook
    r = asyncio.run(routes_phone.hook_permission(_Req(ev("PermissionRequest", tool_name="Bash",
                                                          tool_input={"command": "ls"})), "work"))
    assert r.status_code == 204                        # nobody to answer on: Claude Code just asks on the PC


def test_allow_from_the_phone_notification(hook):
    routes_phone, stub = hook
    aialerts.polled()                                  # Sanad Pocket is listening

    async def run():
        task = asyncio.create_task(routes_phone.hook_permission(
            _Req(ev("PermissionRequest", tool_name="Bash", tool_input={"command": "npm run build"})), "work"))
        aid = await _answer_when_asked(stub, lambda a: a)
        a = [x for x in aialerts.since(0) if x.get("aid")][-1]
        assert a["aid"] == aid and a["kind"] == "permission" and a["text"] == "npm run build"
        assert stub.approvals.decide(aid, "allow")
        return await task
    out = asyncio.run(run())
    assert out["hookSpecificOutput"]["decision"] == {"behavior": "allow"}
    assert aialerts.since(0)[-1]["kind"] == "clear"    # the notification goes away


def test_answer_claudes_question_from_the_phone(hook):
    routes_phone, stub = hook
    aialerts.polled()
    ti = {"questions": [{"question": "Which database?", "header": "DB", "multiSelect": False,
                         "options": [{"label": "SQLite", "description": "x"}, {"label": "Postgres", "description": "y"}]}]}

    async def run():
        task = asyncio.create_task(routes_phone.hook_permission(
            _Req(ev("PermissionRequest", tool_name="AskUserQuestion", tool_input=ti)), "work"))
        aid = await _answer_when_asked(stub, lambda a: a)
        a = [x for x in aialerts.since(0) if x.get("aid")][-1]
        assert a["kind"] == "question" and a["questions"][0]["options"] == ["SQLite", "Postgres"]
        assert stub.approvals.snapshot() == []         # the desk phone's Allow / Deny card never shows a question
        assert not stub.approvals.decide(aid, "allow")  # a bare Allow can't answer a question
        assert stub.approvals.answer(aid, {"Which database?": "SQLite"})
        return await task
    out = asyncio.run(run())
    d = out["hookSpecificOutput"]["decision"]
    assert d["behavior"] == "allow" and d["updatedInput"]["answers"] == {"Which database?": "SQLite"}
    assert d["updatedInput"]["questions"] == ti["questions"]


def test_answer_needs_a_real_question(hook):
    routes_phone, stub = hook
    assert not stub.approvals.answer("nope", {"q": "a"})


def test_pocket_control_lists_what_waits(hook):
    routes_phone, stub = hook
    import types
    stub.agents = types.SimpleNamespace(snapshot=lambda: {"sessions": [
        {"key": "work:s1", "kind": "claude", "profile": "work", "project": "Safi", "state": "working", "ts": 1.0}]})
    aialerts.polled()
    ti = {"questions": [{"question": "Ship it?", "options": [{"label": "Yes"}, {"label": "No"}]}]}

    async def run():
        task = asyncio.create_task(routes_phone.hook_permission(
            _Req(ev("PermissionRequest", tool_name="AskUserQuestion", tool_input=ti)), "work"))
        aid = await _answer_when_asked(stub, lambda a: a)
        d = await routes_phone.pocket_ai()
        assert d["asks"][0]["id"] == aid and d["asks"][0]["questions"][0]["options"] == ["Yes", "No"]
        assert d["sessions"][0]["project"] == "Safi"
        stub.approvals.answer(aid, {"Ship it?": "Yes"})
        return await task
    asyncio.run(run())


def _pending_bash(routes_phone, cmd="npm run build", **kw):
    return asyncio.create_task(routes_phone.hook_permission(
        _Req(ev("PermissionRequest", tool_name="Bash", tool_input={"command": cmd, "description": "x"}, **kw)),
        "work"))


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


def test_allowed_elsewhere_drops_the_desk_card(hook):
    """2026-12-07: approved with Claude on the S22, the J6 kept "Run a command" until the timeout, because Claude
    Code left the blocking hook's curl open (_Req never disconnects). The PostToolUse of that same command now
    ends it at once."""
    import types
    routes_phone, stub = hook
    aialerts.polled()

    async def hook_event(src, payload):
        pass
    stub.agents = types.SimpleNamespace(hook_event=hook_event)

    async def run():
        task = _pending_bash(routes_phone)
        await _answer_when_asked(stub, lambda a: a)
        # a parallel tool of the same session, the same command in another session, the prompt's own
        # Notification: still waiting
        stub.approvals.agent_event("work", ev("PostToolUse", tool_name="Read", tool_input={"file_path": "D:/a.py"}))
        stub.approvals.agent_event("work", ev("PostToolUse", "s9", tool_name="Bash",
                                                tool_input={"command": "npm run build"}))
        stub.approvals.agent_event("work", ev("Notification", notification_type="permission_prompt"))
        await _settle()
        assert len(stub.approvals.snapshot()) == 1 and not task.done()
        # the command ran (allowed on the PC / S22); the event comes through /api/agent-event
        await routes_phone.agent_event(_Req(ev("PostToolUse", tool_name="Bash",
                                                tool_input={"command": "npm  run build", "description": "x"})),
                                       "work")
        return await asyncio.wait_for(task, 2)
    r = asyncio.run(run())
    assert r.status_code == 204                        # no decision from Sanad: Claude Code already has its answer
    assert stub.approvals.snapshot() == []


@pytest.mark.parametrize("event", ["UserPromptSubmit", "Stop", "SessionEnd"])
def test_turn_moved_on_drops_the_desk_card(hook, event):
    routes_phone, stub = hook
    aialerts.polled()

    async def run():
        task = _pending_bash(routes_phone)
        await _answer_when_asked(stub, lambda a: a)
        assert stub.approvals.agent_event("work", ev(event)) == 1     # denied / Esc on the PC
        return await asyncio.wait_for(task, 2)
    assert asyncio.run(run()).status_code == 204


def test_background_subagent_card_survives_the_main_turn_ending(hook):
    routes_phone, stub = hook
    aialerts.polled()

    async def run():
        task = _pending_bash(routes_phone, agent_id="sub1")
        await _answer_when_asked(stub, lambda a: a)
        assert stub.approvals.agent_event("work", ev("Stop")) == 0               # the main turn, not the subagent
        assert stub.approvals.agent_event("work", ev("Stop", agent_id="sub2")) == 0
        await _settle()
        assert len(stub.approvals.snapshot()) == 1
        assert stub.approvals.decide(stub.approvals.snapshot()[0]["id"], "deny")
        return await asyncio.wait_for(task, 2)
    out = asyncio.run(run())
    assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"
