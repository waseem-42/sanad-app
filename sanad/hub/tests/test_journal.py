"""Jarvis's diary of conversations (journal.py, 2026-12-05). conftest points journal.FILE at a temp file."""
import json
import time
from datetime import datetime, timedelta

import brain
import journal
import memory
from conftest import FakeHub


def _put(said, reply, ts):
    with journal.FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": ts, "said": said, "reply": reply, "route": "gemma"}) + "\n")


def _yesterday_at(h):
    d = datetime.now().replace(hour=h, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return d.timestamp()


def test_add_search_and_spans():
    journal.add("How do I reset my router?", "Hold the reset button for 10 seconds.", "gemma")
    _put("What's the capital of Japan?", "Tokyo.", _yesterday_at(15))
    _put("Remind me about the dentist", "Okay.", time.time() - 90 * 86400)       # older than kept: still in file
    today = journal.search("", "today")
    assert "router" in today and "Japan" not in today
    assert "Japan" in journal.search("", "yesterday") and "router" not in journal.search("", "yesterday")
    assert "router" in journal.search("routers")                        # a topic searches everything kept (stems)
    assert "nothing about" in journal.search("spaceship")
    assert "Japan" in journal.search("yesterday")                       # a time word alone is the span


def test_old_lines_are_pruned():
    _put("ancient", "x", time.time() - 90 * 86400)
    _put("recent", "y", time.time())
    with journal._lock:
        journal._prune()
    said = [json.loads(ln)["said"] for ln in journal.FILE.read_text(encoding="utf-8").splitlines()]
    assert said == ["recent"]


def test_off_by_setting(monkeypatch):
    monkeypatch.setattr(journal, "_get_settings", lambda: {"memory": {"journal": False}})
    journal.add("hello", "hi")
    assert not journal.FILE.exists()


def test_quick_voice():
    _put("Open Discord", "Opened Discord.", time.time() - 60)
    _put("What's the weather?", "Sunny, 25 degrees.", time.time() - 30)
    out = journal.quick("what did we talk about today")
    assert out.startswith("2 things today") and "Open Discord" in out
    assert journal.quick("what did i ask you yesterday") == "We didn't talk yesterday."
    assert journal.quick("clear our conversation history").startswith("Cleared our conversation history (2")
    assert journal.quick("open discord") is None


def test_topic_questions():
    _put("How do I reset my router?", "Hold the reset button for 10 seconds.", _yesterday_at(21))
    out = journal.quick("when did i ask you about the router")
    assert "reset my router" in out and "Hold the reset" in out
    assert journal.quick("did we talk about deadlock last week") == "I don't find deadlock in our conversations in the last week."
    assert journal.quick("did we talk about routers").startswith("Yes.")


async def test_jarvis_keeps_the_diary_and_answers_from_it(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    jarvis = brain.Brain(FakeHub())
    await jarvis.handle("what time is it")                             # quick answers go in the diary too
    reply = await jarvis.handle("what did we talk about today")
    assert "what time is it" in reply.lower()
    out = await jarvis.call_tool("memory", {"do": "history", "fact": "time"})
    assert "what time is it" in out.lower()
    assert "Sorry" not in " ".join(r["reply"] for r in journal._rows())    # "didn't catch that" is never kept


async def test_admin_diary():
    import server  # noqa: F401  (first: routes_admin is imported by server)
    import routes_admin
    _put("How do I reset my router?", "Hold reset for 10 s.", time.time() - 5)
    _put("What's 2+2?", "4.", time.time())
    r = await routes_admin.admin_brain_journal("")
    assert r["total"] == 2 and r["rows"][0]["said"] == "What's 2+2?" and r["on"] is True
    assert [x["said"] for x in (await routes_admin.admin_brain_journal("routers"))["rows"]] == ["How do I reset my router?"]
    events = []

    async def event(kind, text):
        events.append(text)
    routes_admin.S.ui.event, old = event, routes_admin.S.ui.event
    try:
        assert (await routes_admin.admin_brain_journal_clear())["total"] == 0 and journal.count() == 0
    finally:
        routes_admin.S.ui.event = old
