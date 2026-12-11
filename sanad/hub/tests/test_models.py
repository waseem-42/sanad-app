"""The AI models page (models.py, routes_models.py, brain._chain_answer; 2026-12-08, after Mila's AI Models page):
one ordered chain of brains, today's use per model, Add an API, and who answers when #1 can't. Nothing here talks
to a real model: conftest points providers and the usage file at temp folders."""
import httpx
import pytest

from jarvis import brain
from jarvis import claude_live
from jarvis import groq
from jarvis import models
from jarvis import providers


def test_chain_default_is_the_old_behaviour():
    assert models.chain({"engine": "groq"}) == ["groq", "gemma", "claude"]
    assert models.chain({"engine": "gemma"}) == ["gemma", "claude"]
    assert models.chain({}) == ["gemma", "claude"]


def test_chain_drops_unknown_and_duplicates_and_engine_is_first():
    b = {"engine": "gemma", "chain": []}
    assert models.set_chain(b, ["claude", "claude", "provider:" + "0" * 32, "nonsense", "gemma"]) == ["claude", "gemma"]
    assert b["engine"] == "claude"
    assert models.put_first(b, "groq") == ["groq", "claude", "gemma"] and b["engine"] == "groq"
    assert models.drop(b, "claude") == ["groq", "gemma"]
    assert models.add(b, "claude") == ["groq", "gemma", "claude"]
    with pytest.raises(ValueError):
        models.set_chain(b, ["nonsense"])
    with pytest.raises(ValueError):
        models.drop({"chain": ["gemma"]}, "gemma")        # never an empty list


def test_today_counts_and_status():
    models.note("groq")
    models.note("groq", "limited")
    assert models.today()["groq"]["requests"] == 2 and models.today()["groq"]["limited"] == 1
    assert models.status("groq") == "Rate limited"
    models.note("groq")                                   # it answered again: Ready again
    assert models.status("groq") == "Ready"
    models.note("claude", "error")
    assert models.status("claude") == "Failing" and models.status("gemma") == "Ready"
    assert models.USAGE_FILE.exists() and "groq" in models.USAGE_FILE.read_text(encoding="utf-8")


@pytest.mark.parametrize("raw, url", [
    ("192.168.1.40:11434", "http://192.168.1.40:11434/v1"),
    ("http://localhost:1234", "http://127.0.0.1:1234/v1"),
    ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1"),
    ("https://api.example.com/v1", "https://api.example.com/v1"),
])
def test_normalise(raw, url):
    assert models.normalise(raw) == url


def test_add_an_api_saves_a_provider_once_and_never_returns_the_key():
    p = models.save_api("openrouter", "", "sk-or-test-not-real", "meta/llama-4")
    assert p["name"] == "OpenRouter llama-4" and p["url"] == "https://openrouter.ai/api/v1" and "key" not in p
    again = models.save_api("openrouter", "", "", "meta/llama-4")      # same address + model: the same record
    assert again["id"] == p["id"] and len(providers.listed()) == 1
    assert providers.read(p["id"])["key"] == "sk-or-test-not-real"      # an empty key keeps the saved one
    with pytest.raises(ValueError):
        models.save_api("openai", "", "", "gpt-x")                       # a cloud service needs its key
    local = models.save_api("ollama", "", "", "qwen3:8b")                # a local app doesn't
    assert local["url"] == "http://127.0.0.1:11434/v1"
    b = {"engine": "gemma"}
    assert models.add(b, "provider:" + local["id"])[-1] == "provider:" + local["id"]


@pytest.fixture
def chain(jarvis, monkeypatch, tmp_path):
    """jarvis with scripted brains: each answers, raises, or is closed, and every try is recorded."""
    tried, plan = [], {}

    async def lm_up():
        return plan.get("bionic_open", False)

    async def ask_lm(text, on_sentence=None, cloud=False, use=""):
        eng = use if cloud else "gemma"
        tried.append(eng)
        step = plan.get(eng, "ok")
        if isinstance(step, Exception):
            raise step
        return f"{eng} answered"

    async def claude_live_ask(text):
        tried.append("claude")
        step = plan.get("claude", "ok")
        if isinstance(step, Exception):
            raise step
        return "claude answered"

    async def haiku(text):
        tried.append("haiku")
        return "haiku answered"
    key = tmp_path / "groq.key"
    key.write_text("gsk_test_not_a_real_key")
    monkeypatch.setattr(groq, "KEY_FILE", key)
    monkeypatch.setattr(jarvis, "lm_up", lm_up)
    monkeypatch.setattr(jarvis, "_ask_lmstudio", ask_lm)
    monkeypatch.setattr(jarvis, "_ask_claude_live", claude_live_ask)
    monkeypatch.setattr(jarvis, "_ask_claude", haiku)
    jarvis.tried, jarvis.plan = tried, plan
    return jarvis


ASK = "tell me something interesting about owls"


async def test_first_in_the_chain_answers(chain):
    chain.engine, chain.chain = "claude", ["claude", "groq", "gemma"]
    assert await chain._handle(ASK) == "claude answered" and chain.tried == ["claude"]
    assert models.today()["claude"]["requests"] == 1


async def test_limited_or_failing_hands_over_in_order(chain):
    chain.engine, chain.chain = "groq", ["groq", "claude", "gemma"]
    chain.plan.update(groq=groq.Busy("all busy"), claude=RuntimeError("down"), bionic_open=True)
    assert await chain._handle(ASK) == "gemma answered" and chain.tried == ["groq", "claude", "gemma"]
    assert models.status("groq") == "Rate limited" and models.status("claude") == "Failing"


async def test_a_429_from_an_api_counts_as_rate_limited(chain):
    req = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    err = httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))
    chain.engine, chain.chain = "provider:x", ["provider:x", "claude"]
    chain.plan["provider:x"] = err
    assert await chain._handle(ASK) == "claude answered" and models.status("provider:x") == "Rate limited"


async def test_closed_bionic_is_skipped_further_down(chain):
    chain.engine, chain.chain = "groq", ["groq", "gemma", "claude"]
    chain.plan["groq"] = RuntimeError("down")
    assert await chain._handle(ASK) == "claude answered" and chain.tried == ["groq", "claude"]


async def test_no_groq_key_is_skipped_not_failed(chain, monkeypatch, tmp_path):
    monkeypatch.setattr(groq, "KEY_FILE", tmp_path / "missing.key")
    chain.engine, chain.chain = "groq", ["groq", "claude"]
    assert await chain._handle(ASK) == "claude answered" and "groq" not in chain.tried
    assert "groq" not in models.today()


async def test_haiku_is_the_last_resort_and_a_used_up_limit_is_said(chain):
    chain.engine, chain.chain = "groq", ["groq"]
    chain.plan["groq"] = RuntimeError("down")
    assert await chain._handle(ASK) == "haiku answered"
    chain.tried.clear()
    chain.engine, chain.chain = "claude", ["claude"]
    chain.plan["claude"] = claude_live.LimitReached("limit", 0)
    reply = await chain._handle(ASK)
    assert "limit is used up" in reply and "haiku" not in chain.tried     # Haiku is the same Claude account


async def test_engine_set_alone_still_answers_first(chain):
    """Old code (and tests) set brain.engine directly: it goes first, the chain keeps the rest."""
    chain.chain = ["gemma", "claude"]
    chain.engine = "groq"
    await chain._handle(ASK)
    assert chain.tried[0] == "groq"


async def test_ai_models_tool(jarvis):
    await brain.Brain.call_tool(jarvis, "ai_models", {"do": "list"})
    assert jarvis.fake_hub.calls[-1][:2] == ("ai_models", ("list", ""))
    await brain.Brain.call_tool(jarvis, "ai_models", {"do": "remove", "model": "Claude"})
    assert jarvis.fake_hub.calls[-1][:2] == ("ai_models", ("remove", "claude"))
    said = await brain.Brain.call_tool(jarvis, "ai_models", {"do": "add", "model": "something unknown"})
    assert "Which model" in str(said)


def test_speak_never_hides_the_listener():
    """2026-12-08: a `voice` parameter on UIHub.speak hid server.voice (the listener): every answer crashed."""
    import inspect
    import server
    assert not set(inspect.signature(server.UIHub.speak).parameters) & set(vars(server))


@pytest.mark.parametrize("said, tool", [
    ("what are your backup models", "ai_models"),
    ("Which models do you fall back to?", "ai_models"),
    ("tell me your AI model list", "ai_models"),
    ("what models are in your backups", "ai_models"),
    ("add Groq as a backup model", None),            # an action: the model picks ai_models add
    ("remove Claude from your backups", None),
    ("what model are you using", None),               # MODEL_ASK answers that one itself
])
async def test_model_list_question_is_instant(jarvis, said, tool):
    from conftest import ask
    reply, tools, _hub = await ask(jarvis, said)
    assert (tools == [tool]) if tool else ("ai_models" not in tools), (said, reply, tools)
