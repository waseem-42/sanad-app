"""One chat list for the PC and the phone (2026-12-08, user: "make the chat like Claude, the same from the phone, so I can
see the old chats from my phone and PC"): /admin → Jarvis shows Sanad Pocket's chat (/pocket?embed=pc), "Hey Jarvis"
talks are kept there as one chat per day, and the old /admin conversation is copied in once. conftest points
pocket_chat's files at a temp folder."""
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

import server  # noqa: I001  (before routes_chat: they import each other)
from jarvis import pocket_chat
from routes import routes_chat
from jarvis.brain import Brain

WEB = Path(__file__).resolve().parents[2] / "web"
BRAIN = NS(local_name=lambda: "Qwen")


def test_voice_turns_go_into_one_chat_per_day():
    chat = pocket_chat.Chat(BRAIN)
    a = chat.voice_turn("open chrome", "Opened Chrome.", "quick", 0.0)
    b = chat.voice_turn("what is a pixel", "A dot on the screen.", "gemma", 3.24)
    assert a == b and len(chat.index) == 1
    c = chat.index[0]
    assert c["voice"] == time.strftime("%Y-%m-%d") and c["title"].startswith("Hey Jarvis · ") and c["count"] == 4
    msgs = chat.messages(a)
    assert [m["role"] for m in msgs] == ["user", "jarvis", "user", "jarvis"] and all(m["voice"] for m in msgs)
    assert (msgs[1]["model"], msgs[3]["model"], msgs[3]["secs"]) == ("Quick", "Qwen", 3.2)
    view = chat.view(a)
    assert view["voice"] is True and view["messages"][2]["text"] == "what is a pixel"
    # another day = another chat; it's a normal chat afterwards (renaming works)
    chat.voice_turn("hello", "Hi.", "groq", 1.0, at=time.time() - 86400 * 2)
    assert len(chat.index) == 2 and chat.rename(a, "Morning talk")["ok"]


def test_old_admin_conversation_is_copied_in_once():
    t0 = time.time() - 3 * 86400
    items = [
        {"ts": t0, "type": "heard", "text": "open chrome  📱"}, {"ts": t0 + 0.2, "type": "reply", "text": "Opened Chrome.", "route": "quick"},
        {"ts": t0 + 50, "type": "event", "text": "Qwen loaded"},
        {"ts": t0 + 60, "type": "heard", "text": "Madre."}, {"ts": t0 + 61, "type": "toast", "text": "Sorry, I didn't catch that."},
        {"ts": t0 + 90, "type": "heard", "text": "type"}, {"ts": t0 + 90.1, "type": "toast", "text": "Typing mode on", "secs": 0.0},
        {"ts": t0 + 200, "type": "heard", "text": "a question nobody answered"},
        {"ts": t0 + 900, "type": "reply", "text": "too late to be its answer"},
        {"ts": t0 + 86400, "type": "heard", "text": "what time is it"}, {"ts": t0 + 86401.5, "type": "reply", "text": "5 PM.", "route": "gemma"},
    ]
    chat = pocket_chat.Chat(BRAIN)
    assert chat.import_voice(items) == 3
    assert [c["title"].startswith("Hey Jarvis") for c in chat.index] == [True, True]
    first = chat.messages(chat.index[1]["id"])
    assert [m["text"] for m in first] == ["open chrome", "Opened Chrome.", "type", "Typing mode on"]
    assert chat.messages(chat.index[0]["id"])[1]["secs"] == 1.5
    assert chat.import_voice(items) == 0
    again = pocket_chat.Chat(BRAIN)                          # remembered on disk
    assert again.voice_imported and again.import_voice(items) == 0 and len(again.index) == 2
    assert json.loads(pocket_chat.FILE.read_text(encoding="utf-8"))["voice_imported"] is True


@pytest.mark.parametrize("spoken, route, reply, kept", [
    (True, "quick", "Opened Chrome.", True),
    (True, "gemma", "A dot on the screen.", True),
    (False, "gemma", "A dot on the screen.", False),          # typed (/api/ask, Home's Ask bar): not a voice talk
    (True, "ignored", "Sorry, I didn't catch that.", False),  # dropped noise (brain._drop_noise)
    (True, "gemma", "Sorry, I didn't catch that.", False),
])
async def test_the_hub_keeps_only_answered_spoken_turns(monkeypatch, spoken, route, reply, kept):
    hub = server.UIHub()
    hub.clients.add(AsyncMock())
    monkeypatch.setattr(hub, "_save_history_soon", lambda: None)
    monkeypatch.setattr(hub, "speak", AsyncMock())
    monkeypatch.setattr(server.approvals, "snapshot", lambda: [])
    monkeypatch.setattr(server, "button_for_phrase", lambda text: None)
    fake = Brain(hub)

    async def answer(text, on_sentence):
        fake.route, fake.streamed = route, False
        return reply
    monkeypatch.setattr(fake, "handle", answer)
    monkeypatch.setattr(server, "brain", fake)
    chat = pocket_chat.Chat(BRAIN)
    monkeypatch.setattr(routes_chat, "_chat", chat)
    hub._voice_turn = spoken
    await hub._heard("what is a pixel", False)
    assert bool(chat.index) is kept
    if kept:
        assert chat.messages(chat.index[0]["id"])[-1]["text"] == reply


def test_admin_shows_the_pocket_chat_and_pocket_has_the_embed_mode():
    admin = (WEB / "admin.html").read_text(encoding="utf-8")
    assert re.search(r'<iframe id="jv-frame" src="/pocket\?embed=pc#jarvis"', admin)
    assert 'id="chat"' not in admin and 'id="v-ask"' not in admin          # the old /admin chat is gone
    js = (WEB / "pocket.js").read_text(encoding="utf-8")
    assert "embed=pc" in js and 'classList.add("embed")' in js
    css = (WEB / "pocket.css").read_text(encoding="utf-8")
    assert "html.embed .cd-wrap" in css and "html.embed .tabs" in css
    chat_js = (WEB / "pocket-chat.js").read_text(encoding="utf-8")
    assert "function pinned()" in chat_js and "c.voice" in chat_js


def test_old_chats_delete_themselves_after_the_set_days(monkeypatch):
    """2026-12-09, user: "in the settings, an option to delete the rooms after a period of time" (chats.delete_after_days)."""
    chat = pocket_chat.Chat(BRAIN)
    now = time.time()
    old = chat.voice_turn("old question", "Old answer.", "quick", 0.0, at=now - 10 * 86400)
    new = chat.voice_turn("new question", "New answer.", "quick", 0.0)
    chat.index[[c["id"] for c in chat.index].index(old)]["updated"] = now - 10 * 86400
    assert chat.prune(0) == 0 and chat.prune(30) == 0 and len(chat.index) == 2       # 0 = keep them all
    assert chat.prune(7) == 1 and [c["id"] for c in chat.index] == [new]
    assert not pocket_chat._chat_path(old).exists() and pocket_chat._chat_path(new).exists()
    assert [c["id"] for c in pocket_chat.Chat(BRAIN).index] == [new]                 # saved on disk
    # the hub side: the setting, Jarvis's tool and /admin's check
    monkeypatch.setattr(routes_chat, "_chat", chat)
    monkeypatch.setitem(server.settings, "chats", {"delete_after_days": 0})
    monkeypatch.setattr(server, "save_settings", lambda s: None)
    hub = server.UIHub.__new__(server.UIHub)
    hub.push_settings = AsyncMock()
    import asyncio
    assert asyncio.run(hub.old_chats(None)) == "Chats are kept forever."
    assert asyncio.run(hub.old_chats(7)).startswith("Chats not used for 7 days will be deleted")
    assert server.settings["chats"]["delete_after_days"] == 7
    assert asyncio.run(hub.old_chats("soon")) == "Say a number of days, or never."
    from routes import routes_admin
    assert routes_admin._bad_settings({"chats": {"delete_after_days": -1}})
    assert routes_admin._bad_settings({"chats": {"delete_after_days": 30}}) is None
    assert 'id="v-chatdays"' in (WEB / "admin.html").read_text(encoding="utf-8")
