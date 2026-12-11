"""Load / unload a local model by hand (2026-12-08, user: "a switch so I can load and unload the local model on my PC
from my phone, inside where I choose the model"): brain.set_loaded (the switch in Pocket's model picker, POST
/api/pocket/chat/models/load, and Jarvis's local_model tool). Bionic (LM Studio) is faked: nothing loads for real."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis import brain
from jarvis import pocket_chat
import server  # noqa: F401  (first: routes_chat imports it)
from routes import routes_chat


class Bionic:
    """A fake LM Studio: /api/v1/models, /load, /unload."""
    def __init__(self, fail_load=""):
        self.models = [
            {"type": "llm", "key": "qwen_qwen3.5-4b", "display_name": "Qwen Qwen3.5 4B", "size_bytes": 2.6e9,
             "loaded_instances": [{"id": "qwen-1", "config": {"context_length": brain.JARVIS_CTX}}]},
            {"type": "llm", "key": "rvn", "display_name": "RVN", "size_bytes": 16.2e9, "loaded_instances": []},
            {"type": "embedding", "key": "nomic", "loaded_instances": []}]
        self.calls, self.fail_load = [], fail_load

    def __call__(self, request):
        path = request.url.path
        if path == "/api/v1/models":
            return httpx.Response(200, json={"models": self.models})
        body = json.loads(request.content)
        self.calls.append((path.rsplit("/", 1)[-1], body))
        if path.endswith("/load"):
            if self.fail_load:
                return httpx.Response(500, json={"error": {"message": self.fail_load}})
            m = next(m for m in self.models if m["key"] == body["model"])
            m["loaded_instances"] = [{"id": body["model"] + "-1", "config": {"context_length": body["context_length"]}}]
            return httpx.Response(200, json={"instance_id": body["model"] + "-1"})
        for m in self.models:
            m["loaded_instances"] = [i for i in m["loaded_instances"] if i["id"] != body["instance_id"]]
        return httpx.Response(200, json={})


@pytest.fixture
def bionic(jarvis, monkeypatch):
    fake = Bionic()
    real = httpx.AsyncClient
    monkeypatch.setattr(brain.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(fake)))

    async def up():
        return True
    monkeypatch.setattr(jarvis, "lm_up", up)
    return fake


async def test_load_by_name_with_jarvis_context(jarvis, bionic):
    got = await jarvis.set_loaded("rvn", True)
    assert got["ok"] and got["loaded"] is True and got["key"] == "rvn" and "RVN is loaded" in got["text"]
    assert bionic.calls == [("load", {"model": "rvn", "context_length": brain.JARVIS_CTX, "flash_attention": True,
                                      "parallel": 1})]
    assert (await jarvis.set_loaded("RVN", True))["text"] == "RVN is already loaded."
    assert jarvis.loading == set()


async def test_unload_one_and_all(jarvis, bionic):
    got = await jarvis.set_loaded("qwen", False)          # a part of the name is enough
    assert got["ok"] and got["loaded"] is False and "Qwen Qwen3.5 4B is unloaded" in got["text"]
    assert bionic.calls == [("unload", {"instance_id": "qwen-1"})]
    assert (await jarvis.set_loaded("qwen", False))["text"] == "Qwen Qwen3.5 4B isn't loaded."
    await jarvis.set_loaded("rvn", True)
    bionic.calls.clear()
    got = await jarvis.set_loaded("all", False)
    assert got["text"] == "Unloaded RVN: the GPU memory is free." and bionic.calls == [("unload", {"instance_id": "rvn-1"})]


async def test_unknown_model_and_a_failed_load_say_why(jarvis, bionic):
    got = await jarvis.set_loaded("llama", True)
    assert not got["ok"] and "no model called llama" in got["text"] and "RVN" in got["text"]
    assert "nomic" not in got["text"]                     # only chat models
    bionic.fail_load = "not enough GPU memory"
    got = await jarvis.set_loaded("rvn", True)
    assert not got["ok"] and got["text"] == "Bionic couldn't load RVN: not enough GPU memory"


async def test_the_tool_and_bionic_closed(jarvis, bionic, monkeypatch):
    assert "RVN is loaded" in await brain.Brain.call_tool(jarvis, "local_model", {"do": "load", "model": "rvn"})
    out = await brain.Brain.call_tool(jarvis, "local_model", {"do": "list"})
    assert out.startswith("Loaded now: Qwen Qwen3.5 4B, RVN.") and "RVN (16.2 GB)" in out
    out = await brain.Brain.call_tool(jarvis, "local_model", {"do": "unload"})       # "free the GPU"
    assert out == "Unloaded Qwen Qwen3.5 4B, RVN: the GPU memory is free."

    async def down():
        return False
    monkeypatch.setattr(jarvis, "lm_up", down)
    assert (await jarvis.set_loaded("", False))["text"] == "Bionic is closed, so no local model is loaded."


# ------------------------------------------------------------------ the phone's switch

@pytest.fixture
def client(monkeypatch):
    seen = []

    async def set_loaded(key, on):
        seen.append((key, on))
        return {"ok": key != "bad", "text": "done" if key != "bad" else "Bionic couldn't load bad: no", "key": key,
                "name": key, "loaded": on}
    fake = SimpleNamespace(set_loaded=set_loaded, local_model="qwen", loading=set())
    chat = pocket_chat.Chat(fake)
    monkeypatch.setattr(routes_chat, "_chat", chat)
    monkeypatch.setattr(routes_chat, "S", SimpleNamespace(brain=fake, settings={"brain": {"idle_unload_minutes": 10}}))
    app = FastAPI()
    app.include_router(routes_chat.router)
    c = TestClient(app)
    c.seen, c.chat = seen, chat
    return c


def test_switch_endpoint(client):
    r = client.post("/api/pocket/chat/models/load", json={"key": "rvn", "on": True})
    assert r.json()["ok"] and client.seen == [("rvn", True)]
    assert client.post("/api/pocket/chat/models/load", json={"key": "bad", "on": True}).status_code == 400
    for body in ({"key": "rvn"}, {"key": "", "on": True}, {"key": 3, "on": True}, {"key": "rvn", "on": "yes"}):
        assert client.post("/api/pocket/chat/models/load", json=body).status_code == 400, body
    r = client.post("/api/pocket/chat/models/load", json={"key": "rvn", "on": False},
                    headers={"Origin": "http://evil.example"})
    assert r.status_code == 400 and len(client.seen) == 2          # other websites can't unload anything


def test_no_unload_under_an_answer(client):
    class Running:
        def done(self):
            return False
    client.chat.task, client.chat.live_model = Running(), "local:rvn"
    r = client.post("/api/pocket/chat/models/load", json={"key": "rvn", "on": False})
    assert r.status_code == 409 and "Stop" in r.json()["text"]
    assert client.post("/api/pocket/chat/models/load", json={"key": "qwen", "on": False}).json()["ok"]
    client.chat.task = None
