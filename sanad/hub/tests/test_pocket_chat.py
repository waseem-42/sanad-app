"""Sanad Pocket → Jarvis (pocket_chat.py + routes_chat.py, 2026-12-08): type to Jarvis from the S22 with any model.

A fake brain stands in for the models (scripted `_stream_round` rounds) and records every tool call, and a fake
ClaudeLive stands in for Claude, so nothing here reaches Bionic, Groq, a provider, Claude or the real PC. conftest puts
the thread and photos in a temp folder."""
import asyncio
import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from jarvis import groq
from jarvis import pocket_chat
import server  # noqa: F401  (first: routes_chat imports it)
from routes import routes_chat
from jarvis import skills

WEB = Path(__file__).resolve().parents[2] / "web"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


class FakeBrain:
    """Scripted model rounds: each item is (text pieces, tool calls)."""
    def __init__(self, rounds=None):
        self.rounds = list(rounds or [])
        self.payloads, self.tools_run = [], []
        self.last_used = 0
        self._said = ""
        self.unsure = False
        self.hold = None                         # an asyncio.Event: the round waits for it (Stop tests)

    def state_line(self):
        return "nothing playing"

    def system(self, as_claude=False, cloud=False):
        return "VOICE SYSTEM"

    async def lm_up(self):
        return True

    async def _lm_model(self, client, announce=""):
        return "qwen-instance"

    async def _stream_round(self, client, payload, on_text, url="", headers=None):
        self.payloads.append({"payload": payload, "url": url})
        pieces, calls = self.rounds.pop(0) if self.rounds else (["(no more rounds)"], [])
        for p in pieces:
            await on_text(p)
            if self.hold is not None:
                await self.hold.wait()
        return "".join(pieces), calls

    async def call_tool(self, name, args=None):
        self.tools_run.append((name, args, self._said))
        return f"{name} done"


def call(name, args, cid="c1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


async def answer(chat, *a, chat_id=None, **k):
    _, c = await chat.send(chat_id, *a, **k)
    await chat.task
    return chat.messages(c["id"])[-1]


def last_chat(chat):
    return chat.messages(chat.index[0]["id"])


@pytest.fixture
def groq_ready(monkeypatch):
    monkeypatch.setattr(groq, "ready", lambda: True)
    monkeypatch.setattr(groq, "headers", lambda: {"Authorization": "Bearer test"})


# ------------------------------------------------------------------ the engine

def test_streamed_answer_is_saved_with_model_and_time(groq_ready):
    async def go():
        chat = pocket_chat.Chat(FakeBrain([(["Hello", " there."], [])]))
        events = []
        sent, c = await chat.send(None, "hi", "groq:openai/gpt-oss-120b", False)

        async def watch():
            async for ev in chat.follow(after=sent["id"], chat_id=c["id"]):
                events.append(ev)
        await asyncio.gather(watch(), chat.task)
        return chat, events
    chat, events = asyncio.run(go())
    me, him = last_chat(chat)
    assert me["role"] == "user" and me["text"] == "hi"
    assert him["role"] == "jarvis" and him["text"] == "Hello there." and him["model"] == "GPT-OSS 120B (Groq)"
    assert isinstance(him["secs"], float) and not him.get("error")
    assert [e["type"] for e in events][-1] == "done" and events[-1]["message"]["text"] == "Hello there."
    p = chat.brain.payloads[0]
    assert p["url"] == groq.URL and p["payload"]["model"] == "openai/gpt-oss-120b"
    # saved on the PC: a new Chat reads the same chat and remembers the pick
    again = pocket_chat.Chat(FakeBrain())
    assert [m["text"] for m in last_chat(again)] == ["hi", "Hello there."]
    assert again.index[0]["title"] == "Hi" and again.index[0]["count"] == 2
    assert again.prefs_state == {"model": "groq:openai/gpt-oss-120b", "actions": False}


def test_actions_off_offers_only_lookups_and_refuses_pc_tools(groq_ready):
    brain = FakeBrain([([], [call("open_app", {"name": "Chrome"})]), (["I can't do that here."], [])])
    chat = pocket_chat.Chat(brain)
    him = asyncio.run(answer(chat, "open chrome", "groq:openai/gpt-oss-120b", False))
    assert brain.tools_run == []                             # never reached the PC
    offered = {t["function"]["name"] for t in brain.payloads[0]["payload"]["tools"]}
    assert offered == set(pocket_chat.CHAT_TOOLS) == set(pocket_chat.READ_ONLY) | {"local_model"}
    assert all(not skills.BY_NAME[n].local_only or True for n in offered)
    tool_msg = [m for m in brain.payloads[1]["payload"]["messages"] if m["role"] == "tool"][0]
    assert tool_msg["content"] == pocket_chat.ACTIONS_OFF
    system = brain.payloads[0]["payload"]["messages"][0]["content"]
    assert "PC ACTIONS ARE OFF" in system and "VOICE SYSTEM" not in system
    assert him["text"] == "I can't do that here."


def test_the_chat_knows_which_model_and_account_answers(groq_ready, monkeypatch):
    """2026-12-08 (the user's chat): Claude Haiku picked, "which account are you using?" -> "I think with Qwen,
    locally". The chat's own model and Claude account are in the prompt, and jarvis_status's brain line is labelled as
    voice Jarvis's."""
    chat = pocket_chat.Chat(FakeBrain())
    chat.claude = SimpleNamespace(profile="work")
    who = chat.identity("claude:haiku")
    assert "you are Claude Haiku" in who and 'Claude account (Claude Code profile) "work"' in who
    assert "Bionic" in chat.identity("local:qwen_qwen3.5-4b") and "Groq" in chat.identity("groq:openai/gpt-oss-120b")
    assert who in chat._system("claude:haiku", False, claude=True)
    assert who in chat._system("claude:haiku", True, claude=True)

    async def status(name, args):
        return "I think with Qwen, running locally in Bionic."
    brain = FakeBrain([([], [call("jarvis_status", {"topic": "brain"})]), (["Groq."], [])])
    monkeypatch.setattr(brain, "call_tool", status, raising=False)
    chat = pocket_chat.Chat(brain)
    asyncio.run(answer(chat, "which model are you", "groq:openai/gpt-oss-120b", False))
    tool_msg = [m for m in brain.payloads[1]["payload"]["messages"] if m["role"] == "tool"][0]["content"]
    assert tool_msg.startswith("[This phone chat answers with GPT-OSS 120B (Groq). The brain line below is voice")


def test_read_only_tools_change_nothing_on_the_pc():
    # every tool allowed with PC actions off only looks things up (pc_health can end apps, power shuts down...)
    assert "pc_health" not in pocket_chat.READ_ONLY and "power" not in pocket_chat.READ_ONLY
    assert set(pocket_chat.READ_ONLY) <= set(skills.BY_NAME)


def test_actions_on_runs_tools_through_jarvis(groq_ready):
    brain = FakeBrain([(["Opening it."], [call("open_app", {"name": "Chrome"})]), (["Opened Chrome."], [])])
    chat = pocket_chat.Chat(brain)
    him = asyncio.run(answer(chat, "open chrome", "groq:openai/gpt-oss-120b", True))
    assert brain.tools_run == [("open_app", {"name": "Chrome"}, "open chrome")]   # named_by_user sees the words
    assert him["tools"] == [{"name": "open_app", "result": "open_app done"}]
    assert him["text"] == "Opening it.\n\nOpened Chrome."
    system = brain.payloads[0]["payload"]["messages"][0]["content"]
    assert system.startswith("VOICE SYSTEM") and "TYPED CHAT" in system and "never spoken" in system


def test_history_photo_and_file_go_to_the_model(groq_ready, tmp_path):
    brain = FakeBrain([(["One."], []), (["Two."], [])])
    chat = pocket_chat.Chat(brain)

    async def go():
        await answer(chat, "first", "local:", False)
        return await answer(chat, "what's this?", "local:", False, image=JPEG, chat_id=chat.index[0]["id"],
                            file={"name": "notes.txt", "text": "line one"})
    asyncio.run(go())
    msgs = brain.payloads[1]["payload"]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[1]["content"] == "first" and msgs[2]["content"] == "One."
    parts = msgs[3]["content"]
    assert "notes.txt" in parts[0]["text"] and "line one" in parts[0]["text"] and "[Now:" in parts[0]["text"]
    assert parts[1]["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    assert len(chat.index) == 1                      # the second message went into the same chat
    me = last_chat(chat)[2]
    assert pocket_chat.img_path(me["image"]).read_bytes() == JPEG
    assert me["file"]["name"] == "notes.txt"
    page = chat.view(chat.index[0]["id"])["messages"][2]
    assert page["file"] == {"name": "notes.txt", "chars": 8}       # the file's text stays on the PC


def test_stop_keeps_what_was_written():
    brain = FakeBrain([(["Part one", " part two"], [])])
    chat = pocket_chat.Chat(brain)
    chat.claude = SimpleNamespace(abort=lambda: None, fresh=lambda: None)

    async def go():
        brain.hold = asyncio.Event()
        await chat.send(None, "tell me a story", "local:", False)
        for _ in range(50):
            await asyncio.sleep(0)
            if chat.live and chat.live["text"]:
                break
        assert chat.busy
        assert await chat.stop() is True
        return last_chat(chat)[-1]
    him = asyncio.run(go())
    assert him["stopped"] is True and him["text"] == "Part one" and not chat.busy


def test_one_answer_at_a_time(groq_ready):
    async def go():
        brain = FakeBrain([(["slow"], [])])
        brain.hold = asyncio.Event()
        chat = pocket_chat.Chat(brain)
        chat.claude = SimpleNamespace(abort=lambda: None, fresh=lambda: None)
        await chat.send(None, "a", "local:", False)
        with pytest.raises(pocket_chat.Busy):
            await chat.send(None, "b", "local:", False)
        await chat.stop()
    asyncio.run(go())


def test_chats_are_kept_listed_searched_renamed_and_deleted():
    chat = pocket_chat.Chat(FakeBrain([(["Paris."], []), (["Rice: rinse, boil."], []), (["ok"], [])]))

    async def go():
        await answer(chat, "Capital of France?", "local:", False)
        await answer(chat, "jarvis, how do I cook rice so it isn't sticky at all please", "local:", False)
        await answer(chat, "look", "local:", False, image=JPEG)
    asyncio.run(go())
    titles = [c["title"] for c in chat.listing()]
    assert titles == ["Look", "How do I cook rice so it isn't sticky at all…", "Capital of France?"]
    assert [c["title"] for c in chat.listing("boil")] == ["How do I cook rice so it isn't sticky at all…"]
    first = chat.index[-1]["id"]
    assert chat.rename(first, "  France  ")["title"] == "France"
    with pytest.raises(ValueError):
        chat.rename(first, "   ")
    photo = chat.index[0]["id"]
    assert list((pocket_chat.DIR / "img").glob("*.jpg"))
    asyncio.run(chat.delete(photo))
    assert not list((pocket_chat.DIR / "img").glob("*.jpg")) and chat.entry(photo) is None
    again = pocket_chat.Chat(FakeBrain())               # what's on disk
    assert [c["title"] for c in again.listing()] == ["How do I cook rice so it isn't sticky at all…", "France"]


def test_retry_writes_the_last_answer_again(groq_ready):
    brain = FakeBrain([(["First try."], []), (["Second try."], [])])
    chat = pocket_chat.Chat(brain)
    asyncio.run(answer(chat, "a joke please", "local:", False))
    cid = chat.index[0]["id"]

    async def go():
        await chat.retry(cid, "groq:openai/gpt-oss-120b", False)
        await chat.task
    asyncio.run(go())
    msgs = chat.messages(cid)
    assert [m["text"] for m in msgs] == ["a joke please", "Second try."] and msgs[1]["model"] == "GPT-OSS 120B (Groq)"
    assert "a joke please" in str(brain.payloads[1]["payload"]["messages"][-1]["content"])
    with pytest.raises(ValueError):
        asyncio.run(chat.retry("0" * 12, "local:", False))


def test_the_old_single_thread_becomes_the_first_chat():
    pocket_chat.DIR.mkdir(parents=True, exist_ok=True)
    (pocket_chat.DIR / "abcdefabcdef.jpg").write_bytes(JPEG)
    pocket_chat.FILE.write_text(json.dumps({"model": "claude:opus", "actions": True, "messages": [
        {"id": "abcdefabcdef", "role": "user", "text": "what is in this photo", "ts": 1, "image": "abcdefabcdef"},
        {"id": "111111111111", "role": "jarvis", "text": "A cat.", "ts": 2}]}), encoding="utf-8")
    chat = pocket_chat.Chat(FakeBrain())
    assert [c["title"] for c in chat.listing()] == ["What is in this photo"]
    assert [m["text"] for m in last_chat(chat)] == ["what is in this photo", "A cat."]
    assert pocket_chat.img_path("abcdefabcdef").read_bytes() == JPEG
    assert chat.prefs_state == {"model": "claude:opus", "actions": True}
    assert "messages" not in json.loads(pocket_chat.FILE.read_text(encoding="utf-8"))   # moved once


def test_a_failing_model_says_why_and_is_not_sent_again(groq_ready):
    import httpx

    class Broken(FakeBrain):
        async def _stream_round(self, *a, **k):
            raise httpx.HTTPStatusError("x", request=httpx.Request("POST", "http://x"),
                                        response=httpx.Response(429, request=httpx.Request("POST", "http://x")))
    brain = Broken()
    chat = pocket_chat.Chat(brain)
    him = asyncio.run(answer(chat, "hi", "groq:openai/gpt-oss-120b", False))
    assert him["error"] is True and "Groq" in him["text"]
    chat.brain = FakeBrain([(["fine"], [])])
    asyncio.run(answer(chat, "again", "local:", False, chat_id=chat.index[0]["id"]))
    sent = [m["content"] for m in chat.brain.payloads[0]["payload"]["messages"][1:-1]]
    assert sent == ["hi"]
    assert him["text"] not in sent                       # an error reply isn't history for the next answer


class FakeClaude:
    def __init__(self, replies):
        self.replies, self.sent, self.on_text, self.model = list(replies), [], None, ""

    def configure(self, system, model=None):
        self.system, self.model = system, model

    def send(self, content):
        self.sent.append(content)
        out = self.replies.pop(0)
        if self.on_text:
            for i in range(0, len(out), 5):              # the reader thread's partial messages
                self.on_text(out[i:i + 5])
        return out

    def abort(self):
        pass

    def fresh(self):
        pass


def test_claude_runs_actions_and_never_shows_the_actions_line():
    brain = FakeBrain()
    chat = pocket_chat.Chat(brain)
    chat.claude = FakeClaude(['ACTIONS: [{"tool": "weather", "args": {}}]', "It's **sunny** today."])
    events = []

    async def go():
        sent, c = await chat.send(None, "weather?", "claude:sonnet", False)

        async def watch():
            async for ev in chat.follow(after=sent["id"], chat_id=c["id"]):
                events.append(ev)
        await asyncio.gather(watch(), chat.task)
    asyncio.run(go())
    him = last_chat(chat)[-1]
    assert him["text"] == "It's **sunny** today." and him["model"] == "Claude Sonnet"
    assert "ACTIONS" not in "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert brain.tools_run == [("weather", {}, "weather?")]
    assert chat.claude.model == "sonnet" and "PC ACTIONS ARE OFF" in chat.claude.system
    assert chat.claude.sent[1].startswith("Tool results:\n- weather: weather done")


def test_claude_refuses_pc_tools_when_actions_are_off():
    brain = FakeBrain()
    chat = pocket_chat.Chat(brain)
    chat.claude = FakeClaude(['ACTIONS: [{"tool": "lock_pc", "args": {}}]', "Turn on Allow PC actions first."])
    asyncio.run(answer(chat, "lock my pc", "claude:haiku", False))
    assert brain.tools_run == [] and pocket_chat.ACTIONS_OFF in chat.claude.sent[1]


def test_models_list_every_kind(monkeypatch, groq_ready):
    from jarvis import providers

    class Resp:
        def json(self):
            return {"models": [{"type": "llm", "key": "qwen/qwen3.5-4b", "display_name": "Qwen3.5 4B",
                                "loaded_instances": [{"id": "x"}], "capabilities": {"vision": True}},
                               {"type": "embedding", "key": "nomic"}]}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return Resp()
    monkeypatch.setattr(pocket_chat.httpx, "AsyncClient", Client)
    monkeypatch.setattr(providers, "listed", lambda: [{"id": "a" * 32, "name": "OpenRouter", "model": "x/y"}])
    got = asyncio.run(pocket_chat.Chat(FakeBrain()).models())
    ids = [m["id"] for m in got]
    assert ids[0] == "local:qwen/qwen3.5-4b" and got[0]["vision"] is True and got[0]["note"] == "loaded"
    assert {"claude:haiku", "claude:sonnet", "claude:opus"} <= set(ids)
    assert "groq:openai/gpt-oss-120b" in ids and "provider:" + "a" * 32 in ids
    assert "local:nomic" not in ids


# ------------------------------------------------------------------ the API

@pytest.fixture
def client(monkeypatch):
    brain = FakeBrain([(["Hi!"], [])])
    chat = pocket_chat.Chat(brain)
    chat.claude = SimpleNamespace(abort=lambda: None, fresh=lambda: None)
    monkeypatch.setattr(routes_chat, "_chat", chat)
    monkeypatch.setattr(routes_chat, "S", SimpleNamespace(brain=SimpleNamespace(engine_label=lambda: "Qwen (local)"),
                                                          voice=None))
    app = FastAPI()
    app.include_router(routes_chat.router)
    return TestClient(app)


def test_send_streams_ndjson(client):
    r = client.post("/api/pocket/chat", json={"text": "hello", "model": "local:", "actions": False})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in r.text.splitlines()]
    assert events[0]["type"] == "sent" and events[0]["message"]["text"] == "hello"
    assert events[-1]["type"] == "done" and events[-1]["message"]["text"] == "Hi!"
    cid = events[0]["chat"]["id"]
    assert events[0]["chat"]["title"] == "Hello"
    got = client.get(f"/api/pocket/chat?id={cid}").json()
    assert [m["text"] for m in got["messages"]] == ["hello", "Hi!"] and got["busy"] is False
    listed = client.get("/api/pocket/chats").json()
    assert [c["id"] for c in listed["chats"]] == [cid] and listed["busy"] is None
    # the next message in the same chat
    r = client.post("/api/pocket/chat", json={"chat": cid, "text": "again", "model": "local:", "actions": False})
    assert json.loads(r.text.splitlines()[0])["chat"]["id"] == cid


def test_send_checks_what_it_gets(client):
    bad = [{"text": "x" * 9000, "model": "local:"}, {"text": "hi"}, {"text": "hi", "model": "nope:x"},
           {"text": "hi", "model": "local:", "actions": "yes"}, {"text": "", "model": "local:"},
           {"text": "hi", "model": "local:", "image": "data:image/png;base64,AAAA"},
           {"text": "hi", "model": "local:", "image": "data:image/jpeg;base64," + base64.b64encode(b"GIF89a").decode()},
           {"text": "hi", "model": "local:", "file": {"name": "a.txt", "text": "x" * 70000}}]
    for body in bad:
        r = client.post("/api/pocket/chat", json=body)
        assert r.status_code == 400 and r.json()["ok"] is False, body


def test_other_websites_cannot_post(client):
    r = client.post("/api/pocket/chat", json={"text": "lock the pc", "model": "local:", "actions": True},
                    headers={"Origin": "http://evil.example"})
    assert r.status_code == 400
    assert client.post("/api/pocket/chats/abcdefabcdef/delete",
                       headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/pocket/chats/abcdefabcdef/rename", json={"title": "x"},
                       headers={"Origin": "http://evil.example"}).status_code == 400
    assert client.post("/api/pocket/chat/prefs", json={"actions": True},
                       headers={"Origin": "http://evil.example"}).status_code == 400


def test_prefs_stop_follow_rename_delete(client):
    assert client.post("/api/pocket/chat/prefs", json={"model": "claude:opus", "actions": True}).json() == {
        "ok": True, "model": "claude:opus", "actions": True}
    assert client.get("/api/pocket/chats").json()["actions"] is True
    assert client.get("/api/pocket/chat").json()["messages"] == []          # no id = a new, empty chat
    assert client.post("/api/pocket/chat/stop").json() == {"ok": True, "stopped": False}
    assert [json.loads(x) for x in client.get("/api/pocket/chat/follow").text.splitlines()] == [{"type": "idle"}]
    r = client.post("/api/pocket/chat", json={"text": "name me", "model": "local:", "actions": False})
    cid = json.loads(r.text.splitlines()[0])["chat"]["id"]
    assert client.post(f"/api/pocket/chats/{cid}/rename", json={"title": "Names"}).json() == {
        "ok": True, "title": "Names"}
    assert client.get("/api/pocket/chats?q=names").json()["chats"][0]["title"] == "Names"
    r = client.post("/api/pocket/chat/retry", json={"chat": cid, "model": "local:", "actions": False})
    assert json.loads(r.text.splitlines()[-1])["type"] == "done"
    assert client.post(f"/api/pocket/chats/{cid}/delete").json() == {"ok": True}
    assert client.post(f"/api/pocket/chats/{cid}/delete").status_code == 404


def test_photo_is_served_only_by_its_id(client):
    r = client.post("/api/pocket/chat", json={"text": "", "model": "local:", "actions": False,
                                              "image": "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()})
    iid = json.loads(r.text.splitlines()[0])["message"]["image"]
    got = client.get(f"/api/pocket/chat/img/{iid}")
    assert got.status_code == 200 and got.content == JPEG and "sandbox" in got.headers["content-security-policy"]
    assert client.get("/api/pocket/chat/img/..%2Fsettings").status_code == 404


def test_hear_needs_whisper_and_raw_audio(client):
    assert client.post("/api/pocket/chat/hear", content=b"\0" * 32000,
                       headers={"Content-Type": "application/json"}).status_code == 415
    r = client.post("/api/pocket/chat/hear", content=b"\0" * 32000, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 503 and "speech recognition" in r.json()["text"]


def test_hear_uses_the_pcs_whisper(monkeypatch, client):
    class W:
        def detect_language(self, audio):
            return "en", 1.0, [("en", 0.9), ("ar", 0.1)]

        def transcribe(self, audio, **k):
            assert k["language"] == "en"
            return [SimpleNamespace(text=" open youtube")], None
    routes_chat.S.voice = SimpleNamespace(whisper=W())
    r = client.post("/api/pocket/chat/hear", content=b"\1\0" * 16000, headers={"Content-Type": "application/octet-stream"})
    assert r.json() == {"ok": True, "text": "open youtube"}


# ------------------------------------------------------------------ the page

def test_page_has_the_jarvis_tab_and_claude_codex_as_a_panel():
    html = (WEB / "pocket.html").read_text(encoding="utf-8")
    assert 'data-tab="jarvis"' in html and 'id="tab-jarvis"' in html
    assert ">AI</button>" not in html and 'id="tab-control"' not in html          # no AI tab any more (2026-12-08)
    # ...but the app's notification tap clicks .tabs button[data-tab="control"]: it must stay, and open the panel
    nav = html[html.index('<nav class="tabs"'):html.index("</nav>")]
    assert re.search(r'<button type="button" data-tab="control" hidden', nav)
    assert 'id="aip"' in html and 'id="ai-asks"' in html and 'id="ai-open"' in html and 'id="ai-wait"' in html
    assert 'id="ask-text"' not in html and "data-media" not in html and 'id="deck"' not in html
    assert html.index('src="/pocket.js"') < html.index('src="/pocket-chat.js"')
    for el in ("chat-actions", "chat-drawer", "cd-q", "cd-list", "cm-sheet", "cm-list", "ca-sheet", "co-sheet", "chat-model",
               "chat-title", "chat-new", "chat-photo", "chat-file"):
        assert f'id="{el}"' in html, el
    assert 'href="sanad-pocket:mic?start"' in html


def test_keyboard_and_swipe_need_no_focus_tricks():
    """2026-12-08 (user: "when I tap the box it hides the stuff at the bottom and it's glitchy"; "when I swipe from
    left to right I can see my old chats"): the keyboard state comes from the window's height, never from focus alone;
    the app shrinks the page for the keyboard and keeps the left edge for the swipe while the Jarvis tab shows."""
    js = (WEB / "pocket-chat.js").read_text(encoding="utf-8")
    css = (WEB / "pocket.css").read_text(encoding="utf-8")
    html = (WEB / "pocket.html").read_text(encoding="utf-8")
    assert "chat-typing" not in js + css                                    # the old focus/blur toggle is gone
    assert "interactive-widget=resizes-content" in html
    assert 'classList.toggle("kb-up", up)' in js and "html.kb-up .tabs { display: none; }" in css
    assert ".chat-tab.on { position: fixed;" in css and "overflow-y: auto" in css.split(".chat-log {")[1].split("}")[0]
    assert 'tab.addEventListener("touchmove", swMove, act)' in js and "act = { passive: false }" in js
    assert '"sanad-pocket:edge?"' in js
    android = WEB.parent / "android"
    assert 'android:windowSoftInputMode="adjustResize"' in (android / "AndroidManifest.xml").read_text(encoding="utf-8")
    java = (android / "PocketActivity.java").read_text(encoding="utf-8")
    assert 'what.startsWith("edge?")' in java and "setSystemGestureExclusionRects" in java


def test_pocket_chat_js_is_plain_es2017():
    js = (WEB / "pocket-chat.js").read_text(encoding="utf-8")
    code = re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", js, flags=re.S)
    assert not re.search(r"\?\.(?!\d)", code) and "??" not in code
    assert not re.search(r"^\s*(import|export)\s", code, re.M)
    assert not re.search(r"\b(alert|confirm|prompt)\s*\(", code)
    assert "innerHTML = text" not in js                      # the Markdown is escaped first (md() -> esc / linkify)


def test_hub_serves_pocket_chat_js_with_a_version():
    from starlette.testclient import TestClient as TC
    r = TC(server.app, client=("127.0.0.1", 5000)).get("/pocket", headers={"host": "localhost"})
    assert re.search(r'src="/pocket-chat\.js\?v=\d+"', r.text)


MD_HARNESS = r"""
const fs = require("fs"), vm = require("vm");
function el() { return { hidden: false, style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
  setAttribute() {}, removeAttribute() {}, getAttribute() { return ""; }, addEventListener() {}, querySelectorAll() { return []; },
  querySelector() { return el(); }, offsetHeight: 0,
  insertAdjacentHTML() {}, appendChild() {}, textContent: "", value: "" }; }
const els = {};
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ctx = { navigator: { userAgent: process.argv[3] }, document: { getElementById: id => els[id] || (els[id] = el()),
  documentElement: el(), addEventListener() {}, querySelector() { return el(); }, activeElement: null },
  window: { addEventListener() {}, innerHeight: 800, innerWidth: 400, scrollY: 0 }, setTimeout, clearTimeout, Promise };
ctx.window.SanadPocket = { esc, linkify: s => esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, u => '<a href="' + u + '">' + u + "</a>"),
  svg: () => "", api: () => Promise.resolve({}), toast() {}, ask() {}, mood() {}, copy() {}, visible: () => false };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
process.stdout.write(JSON.stringify({ mic: els["chat-mic"].hidden === false, html: ctx.window.SanadChat.md(
  "**Bold** `x<y>` <img src=x onerror=alert(1)>\n\n- one\n- two\n\n```py\nprint('<b>')\n```") }));
"""


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="Node.js isn't installed")
@pytest.mark.parametrize("agent,mic", [("Chrome SanadPocket/1.9.261208", True), ("Chrome SanadPocket/1.8.261207", False),
                                       ("Chrome", False)])
def test_markdown_is_escaped_and_the_mic_needs_pocket_1_9(tmp_path, agent, mic):
    import shutil
    import subprocess
    h = tmp_path / "md.js"
    h.write_text(MD_HARNESS, encoding="utf-8")
    p = subprocess.run([shutil.which("node"), str(h), str(WEB / "pocket-chat.js"), agent], capture_output=True, text=True,
                       timeout=30)
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    assert r["mic"] is mic
    assert "<img" not in r["html"] and "&lt;img src=x" in r["html"]
    assert "<b>Bold</b>" in r["html"] and "<code>x&lt;y&gt;</code>" in r["html"] and "<ul><li>one</li>" in r["html"]
    assert "<pre><code>print(&#39;&lt;b&gt;&#39;)</code></pre>" in r["html"]


# ------------------------------------------------------------------ "shut down the PC" -> "yes" typed (2026-12-08)

class PowerHub:
    """The hub's confirm: request_power leaves a pending question; resolve_confirm answers it (nothing real)."""
    def __init__(self):
        self.pending, self.power_until, self.resolved, self.aborted = {}, 0.0, [], 0

    async def request_power(self, kind):
        self.pending = {"7": {"kind": "power", "power": kind}}
        return ("Restart" if kind == "restart" else "Shut down") + " the PC? Say yes to confirm."

    async def resolve_confirm(self, cid, ok):
        self.pending.pop(cid, None)
        self.resolved.append(ok)
        return "Shutting down the PC in 10 seconds. Say cancel to stop it." if ok else "Okay, the PC stays on."

    async def abort_power(self):
        self.aborted += 1
        return "Cancelled. The PC stays on."


class PowerBrain(FakeBrain):
    def __init__(self, rounds, hub):
        super().__init__(rounds)
        self.hub = hub

    async def call_tool(self, name, args=None):
        self.tools_run.append((name, args, self._said))
        if name == "power":
            return await self.hub.request_power((args or {}).get("do", "shutdown"))
        return f"{name} done"


def test_typed_yes_answers_the_shutdown_question_not_the_model(groq_ready):
    hub = PowerHub()
    # what Qwen did: power twice, then a real Enter to "confirm" it, then "PC is now shutting down."
    brain = PowerBrain([([], [call("power", {"do": "shutdown"}, "a"), call("power", {"do": "shutdown"}, "b"),
                              call("press_keys", {"keys": "enter"}, "c")]),
                        (["Say yes to shut it down."], [])], hub)
    chat = pocket_chat.Chat(brain)
    model = "groq:openai/gpt-oss-120b"
    him = asyncio.run(answer(chat, "shut down the pc", model, True))
    assert [t[0] for t in brain.tools_run] == ["power"]          # no second question, no key pressed
    assert him["tools"] == [{"name": "power", "result": "Shut down the PC? Say yes to confirm."}]
    tool_msgs = [m["content"] for m in brain.payloads[1]["payload"]["messages"] if m.get("role") == "tool"]
    assert "nothing has happened yet" in tool_msgs[0] and tool_msgs[1] == tool_msgs[2] == pocket_chat.WAIT_FOR_YES

    cid = chat.index[0]["id"]
    rounds = len(brain.payloads)
    him = asyncio.run(answer(chat, "yes", model, True, chat_id=cid))
    assert hub.resolved == [True] and len(brain.payloads) == rounds   # the hub got the yes; the model wasn't asked
    assert him["text"].startswith("Shutting down the PC in 10 seconds") and him["model"] == "Jarvis"

    hub.power_until = 9e12                                           # counting down: "cancel" stops it
    him = asyncio.run(answer(chat, "cancel", model, True, chat_id=cid))
    assert hub.aborted == 1 and him["text"] == "Cancelled. The PC stays on."


@pytest.mark.parametrize("word, ok", [("ايه", True), ("نعم", True), ("Yes please", True), ("ok!", True),
                                      ("لا", False), ("no", False)])
def test_yes_and_no_in_both_languages(groq_ready, word, ok):
    hub = PowerHub()
    brain = PowerBrain([([], [call("power", {"do": "shutdown"})]), (["Say yes."], [])], hub)
    chat = pocket_chat.Chat(brain)
    asyncio.run(answer(chat, "طفي الكمبيوتر", "groq:x", True))
    asyncio.run(answer(chat, word, "groq:x", True, chat_id=chat.index[0]["id"]))
    assert hub.resolved == [ok]


def test_a_yes_needs_the_question_in_this_chat_and_actions_on(groq_ready):
    hub = PowerHub()
    hub.pending = {"7": {"kind": "power", "power": "shutdown"}}       # asked by voice, not in this chat
    brain = PowerBrain([(["Yes to what?"], []), (["Hi."], [])], hub)
    chat = pocket_chat.Chat(brain)
    asyncio.run(answer(chat, "yes", "groq:x", True))
    assert hub.resolved == [] and len(brain.payloads) == 1           # the model answers a plain "yes"
    asyncio.run(answer(chat, "yes shut down everything and delete files", "groq:x", True,
                       chat_id=chat.index[0]["id"]))
    assert hub.resolved == []                                        # only a bare yes / no counts


def test_a_late_yes_says_the_question_ran_out(groq_ready):
    hub = PowerHub()
    brain = PowerBrain([([], [call("power", {"do": "shutdown"})]), (["Say yes."], [])], hub)
    chat = pocket_chat.Chat(brain)
    asyncio.run(answer(chat, "shut down the pc", "groq:x", True))
    hub.pending = {}                                                 # 30 s went by (server._expire_confirm)
    him = asyncio.run(answer(chat, "yes", "groq:x", True, chat_id=chat.index[0]["id"]))
    assert hub.resolved == [] and "ran out" in him["text"]
