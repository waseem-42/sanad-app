"""Reminders at a clock time (hub/reminders.py) and how Jarvis routes them. Never touches sanad/reminders.json."""
import sys
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis import reminders
from conftest import ask

BASE = datetime(2026, 11, 22, 14, 10)          # Sunday 2:10 PM


@pytest.fixture(autouse=True)
def temp_file(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    monkeypatch.setattr(reminders, "now", lambda: BASE)


# (said, time, day, label, daily)
PARSE = [
    ("Remind me at 5 to call my dad.", "17:00", "2026-11-22", "call your dad", False),
    ("remind me to call my dad at 5", "17:00", "2026-11-22", "call your dad", False),
    ("Remind me at 5:30 p.m. to take out the trash", "17:30", "2026-11-22", "take out the trash", False),
    ("remind me tomorrow at 9 to send the report", "09:00", "2026-11-23", "send the report", False),
    ("Wake me up at 6.", "06:00", "2026-11-23", "wake up", False),
    ("Set an alarm for 6 am", "06:00", "2026-11-23", "", False),
    ("remind me at noon to eat", "12:00", "2026-11-23", "eat", False),
    ("remind me every day at 9 pm to take my medicine", "21:00", "2026-11-22", "take your medicine", True),
    ("remind me on friday at 8 about the meeting", "08:00", "2026-11-27", "the meeting", False),
    ("remind me at five thirty to pray", "17:30", "2026-11-22", "pray", False),
    ("remind me at half past seven to call mom", "19:30", "2026-11-22", "call mom", False),
    ("remind me tonight at 10 to lock the door", "22:00", "2026-11-22", "lock the door", False),
    ("Jarvis, remind me at 17:00 that I have a meeting", "17:00", "2026-11-22", "you have a meeting", False),
    ("remind me at 3pm", "15:00", "2026-11-22", "", False),
    ("remind me tomorrow morning at 8 to go to the gym", "08:00", "2026-11-23", "go to the gym", False),
    ("remind me at 9 in the morning to call the bank", "09:00", "2026-11-23", "call the bank", False),
    ("set a reminder for 4 pm to pick up the kids", "16:00", "2026-11-22", "pick up the kids", False),
    ("Hey Jarvis remind me at 11 to sleep", "23:00", "2026-11-22", "sleep", False),
    ("remind me at 2 to check the oven", "02:00", "2026-11-23", "check the oven", False),   # 2 PM has passed
]


@pytest.mark.parametrize("said,tm,day,label,daily", PARSE)
def test_parse(said, tm, day, label, daily):
    assert reminders.parse(said, BASE) == {"time": tm, "day": day, "label": label, "daily": daily}


@pytest.mark.parametrize("said", [
    "remind me in 20 minutes to check the oven",      # a timer
    "Give me a reminder after ten minutes.",
    "remind me to buy 2 eggs",                        # no time
    "remind me to buy eggs for 2 people",
    "what time is it",
])
def test_not_a_clock_reminder(said):
    assert reminders.parse(said, BASE) is None


def test_store_due_and_daily():
    one = reminders.add(datetime(2026, 11, 22, 17, 0), "call your dad")
    daily = reminders.add(datetime(2026, 11, 22, 21, 0), "take your medicine", daily=True)
    assert [r["id"] for r in reminders.upcoming()] == [one["id"], daily["id"]]
    assert reminders.pop_due(datetime(2026, 11, 22, 16, 59).timestamp()) == []
    assert [r["label"] for r in reminders.pop_due(datetime(2026, 11, 22, 21, 0, 5).timestamp())] == \
        ["call your dad", "take your medicine"]
    left = reminders.upcoming()
    assert len(left) == 1 and datetime.fromtimestamp(left[0]["at"]) == datetime(2026, 11, 23, 21, 0)


def test_words():
    r = reminders.add(datetime(2026, 11, 22, 17, 30), "call your dad")
    assert reminders.set_text(r) == "Okay, I'll remind you at 5:30 PM: call your dad."
    assert reminders.when(datetime(2026, 11, 23, 9, 0).timestamp()) == "tomorrow at 9 AM"
    assert reminders.when(datetime(2026, 11, 27, 20, 0).timestamp()) == "on Friday at 8 PM"
    assert reminders.due_text(r, r["at"] + 3) == "Reminder: call your dad."
    assert reminders.due_text(r, r["at"] + 3600).startswith("Missed reminder from 5:30 PM")
    assert reminders.remove(words="my dad") and reminders.upcoming() == []


# Jarvis's quick path sends these to the reminder tool, not the timer or the AI
ROUTES = [
    ("Remind me at 5 to call my dad.", {"do": "add", "time": "17:00", "label": "call your dad"}),
    ("Set an alarm for 6 am", {"do": "add", "time": "06:00"}),
    ("what are my reminders", {"do": "list"}),
    ("list my reminders", {"do": "list"}),
    ("cancel all reminders", {"do": "cancel", "words": ""}),
    ("cancel the reminder to call my dad", {"do": "cancel", "words": "call my dad"}),
    ("cancel the reminder", {"do": "cancel", "one": True}),
    ("Tell me what reminder I have.", {"do": "list"}),
    # hub.log 2026-11-24: the AI cancelled + re-added, and once only claimed "Reminder renamed"
    ("Rename the reminder to English learning.", {"do": "change", "words": "", "label": "English learning"}),
    ("rename the reminder about the gym to swimming", {"do": "change", "words": "the gym", "label": "Swimming"}),
]


@pytest.mark.parametrize("said,args", ROUTES)
async def test_route(jarvis, said, args):
    reply, tools, _ = await ask(jarvis, said)
    assert tools == ["reminder"], f"{said!r} -> {reply!r} {tools}"
    got = jarvis.tools[0][1]
    for k, v in args.items():
        assert got.get(k) == v, f"{said!r}: {k}={got.get(k)!r}, want {v!r}"


async def test_timers_stay_timers(jarvis):
    _, tools, _ = await ask(jarvis, "remind me in 20 minutes to check the oven")
    assert tools == ["timer"]
    _, tools, _ = await ask(jarvis, "cancel the timer")
    assert tools == ["timer"]


def test_admin_cancel_timers_calls_timer_handler_directly(monkeypatch):
    ui = SimpleNamespace(cancel_timers=AsyncMock(return_value="2 timers cancelled."))
    hub = SimpleNamespace(ui=ui)
    monkeypatch.setitem(sys.modules, "server", hub)
    from routes import routes_admin

    monkeypatch.setattr(routes_admin, "S", hub)
    app = FastAPI()
    app.include_router(routes_admin.router)
    with TestClient(app) as client:
        response = client.post("/api/admin/timers/cancel")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "text": "2 timers cancelled."}
    ui.cancel_timers.assert_awaited_once_with()


async def test_tool_end_to_end(jarvis):
    """The real tool (what the LLM calls too): add, list, cancel one of two, cancel all."""
    say = await jarvis._reminder({"do": "add", "time": "17:00", "label": "call your dad"})
    assert say == "Okay, I'll remind you at 5 PM: call your dad."
    await jarvis._reminder({"do": "add", "time": "09:00", "day": "tomorrow", "label": "send the report"})
    assert "2 reminders" in await jarvis._reminder({"do": "list"})
    assert "Say cancel" in await jarvis._reminder({"do": "cancel", "one": True})
    assert await jarvis._reminder({"do": "cancel", "words": "the report"}) == "Cancelled the reminder to send the report."
    assert await jarvis._reminder({"do": "cancel"}) == "Cancelled the reminder to call your dad."
    assert await jarvis._reminder({"do": "list"}) == "You have no reminders."
    assert "need a time" in await jarvis._reminder({"do": "add", "time": "soon"})
    assert any(c[0] == "reminders_changed" for c in jarvis.fake_hub.calls)


async def test_change_keeps_the_reminder(jarvis):
    """Rename / move one reminder in place (same id, still daily)."""
    await jarvis._reminder({"do": "add", "time": "14:04", "label": "Sitter reminder", "daily": True})
    rid = reminders.upcoming()[0]["id"]
    say = await jarvis._reminder({"do": "change", "label": "Half"})
    assert say == "Changed. I'll remind you every day at 2:04 PM: Half."
    say = await jarvis._reminder({"do": "change", "words": "half", "time": "14:00"})
    assert say == "Changed. I'll remind you every day at 2 PM: Half."
    # misheard words with only one reminder: still that one
    assert "English learning" in await jarvis._reminder({"do": "change", "words": "sitter", "label": "English learning"})
    items = reminders.upcoming()
    assert len(items) == 1 and items[0]["id"] == rid and items[0]["daily"]
    await jarvis._reminder({"do": "add", "time": "09:00", "label": "call mum"})
    assert "Say which one" in await jarvis._reminder({"do": "change", "label": "x"})
    assert "couldn't find" in await jarvis._reminder({"do": "change", "words": "dentist", "label": "x"})
    assert "new name or the new time" in await jarvis._reminder({"do": "change", "words": "mum"})
    assert "need a time" in await jarvis._reminder({"do": "change", "words": "mum", "time": "soon"})
