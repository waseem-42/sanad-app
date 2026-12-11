"""Groq as Jarvis's brain (2026-12-03): switching by voice, the per-model rate limit, and falling back without
doing anything twice. Groq is faked here: conftest points groq.KEY_FILE at an empty temp folder."""

import httpx
import pytest

from jarvis import brain
from jarvis import groq
from conftest import HUB_CODE, FakeHub, ask, hub_file


def _with_key(monkeypatch, tmp_path):
    f = tmp_path / "groq.key"
    f.write_text("gsk_test_not_a_real_key")
    monkeypatch.setattr(groq, "KEY_FILE", f)


def _limited(model: str, secs: str = "7") -> httpx.HTTPStatusError:
    req = httpx.Request("POST", groq.URL)
    resp = httpx.Response(429, headers={"retry-after": secs}, request=req,
                          text=f"Rate limit reached for model `{model}` on tokens per minute (TPM). Please try again in {secs}s.")
    return httpx.HTTPStatusError("429", request=req, response=resp)


@pytest.fixture
def cloud(jarvis, monkeypatch, tmp_path):
    """jarvis with engine=groq, a key, Bionic closed, and a scripted Groq: `rounds` is a list per call of
    either ("text", [tool calls]) or "429"."""
    _with_key(monkeypatch, tmp_path)
    jarvis.engine = "groq"
    jarvis.sent, jarvis.rounds, jarvis.fell_back = [], [], []

    async def lm_up():
        return False

    async def fake_round(client, payload, on_text, url="", headers=None):
        assert url == groq.URL and headers["Authorization"].startswith("Bearer gsk_")
        jarvis.sent.append(payload["model"])
        step = jarvis.rounds.pop(0)
        if step == "429":
            raise _limited(payload["model"])
        return step

    async def claude_fallback(text):
        jarvis.fell_back.append(text)
        return "(test) Claude answered"
    monkeypatch.setattr(jarvis, "lm_up", lm_up)
    monkeypatch.setattr(jarvis, "_stream_round", fake_round)
    monkeypatch.setattr(jarvis, "_ask_claude_live", claude_fallback)    # the chain: groq, local (closed), claude
    return jarvis


ASK = "tell me something interesting about owls"


@pytest.mark.parametrize("said", ["switch to Groq", "Switch to Grok.", "change the brain to groq",
                                  "change your model to groq"])
async def test_switch_to_groq_by_voice(jarvis, said):
    reply, tools, hub = await ask(jarvis, said)
    assert hub == ["set_engine"] and jarvis.fake_hub.calls[0][1] == ("groq",), (said, reply, hub)


async def test_set_brain_tool_picks_groq(jarvis):
    await brain.Brain.call_tool(jarvis, "set_brain", {"engine": "groq"})
    assert jarvis.fake_hub.calls[-1][:2] == ("set_engine", ("groq",))


async def test_groq_answers(cloud):
    cloud.rounds = [("Owls can turn their heads about 270 degrees.", [])]
    reply = await cloud._handle(ASK)
    assert "270" in reply and cloud.route == "groq" and cloud.sent == [groq.DEFAULT] and not cloud.fell_back


async def test_rate_limited_model_hands_over_to_the_next(cloud):
    cloud.rounds = ["429", ("Owls are mostly active at night.", [])]
    reply = await cloud._handle(ASK)
    assert "night" in reply and cloud.sent[0] == groq.DEFAULT and cloud.sent[1] != groq.DEFAULT
    assert groq.busy_for(groq.DEFAULT) > 0
    cloud.rounds = [("Next.", [])]          # the resting model is skipped on the next question
    await cloud._handle(ASK)
    assert cloud.sent[-1] != groq.DEFAULT


async def test_all_groq_models_busy_falls_back(cloud):
    cloud.rounds = ["429"] * len(groq.MODELS)
    reply = await cloud._handle(ASK)
    assert reply == "(test) Claude answered" and cloud.fell_back == [ASK]


async def test_no_key_falls_back(cloud, monkeypatch, tmp_path):
    monkeypatch.setattr(groq, "KEY_FILE", tmp_path / "missing.key")
    reply = await cloud._handle(ASK)
    assert reply == "(test) Claude answered" and cloud.sent == []


async def test_limit_after_a_tool_ran_never_does_it_twice(cloud):
    call = {"id": "fc_1", "type": "function", "function": {"name": "open_app", "arguments": '{"name": "Spotify"}'}}
    cloud.rounds = [("", [call])] + ["429"] * len(groq.MODELS)
    reply = await cloud._handle("could you start spotify for me so I can listen")
    assert cloud.tools == [("open_app", {"name": "Spotify"})], cloud.tools
    assert not cloud.fell_back and "Spotify" in reply


async def test_model_question_names_groq(cloud):
    reply, _, _ = await ask(cloud, "What model are you using?")
    assert "Groq" in reply and groq.name(groq.DEFAULT) in reply


def test_groq_durations():
    assert groq._seconds("7.5s") == 7.5
    assert groq._seconds("577ms") == pytest.approx(0.577)
    assert groq._seconds("2m52.8s") == pytest.approx(172.8)
    assert groq._seconds("12") == 12


def test_mark_busy_reads_the_body_without_a_header():
    secs = groq.mark_busy("qwen/qwen3.8-27b", {}, "Please try again in 1m2.5s. Need more tokens?")
    assert secs == pytest.approx(62.5) and "qwen/qwen3.8-27b" not in groq.order(groq.DEFAULT)


def test_key_never_in_the_status(monkeypatch, tmp_path):
    """/admin and the phone get only whether a key exists: the key is read in groq.py and only the brain's (brain*.py)
    request to api.groq.com sends it (as a header)."""
    _with_key(monkeypatch, tmp_path)
    files = ["routes_admin.py", "routes_phone.py", "server.py", "loops.py"] + [f.name for f in HUB_CODE if f.name.startswith("ui_")]
    pages = "".join(hub_file(f).read_text(encoding="utf-8") for f in files)          # UIHub's ui_*.py: split 2026-12-10
    assert "groq.key()" not in pages and "groq.headers()" not in pages
    used = "".join(f.read_text(encoding="utf-8") for f in HUB_CODE if f.name.startswith("brain"))   # split 2026-12-09
    sends = [ln for ln in used.splitlines() if "groq.headers()" in ln]
    # the tool loop and the quiet one-shot (learning, 2026-12-05): both only on a request to api.groq.com
    assert "groq.key()" not in used and len(sends) == 2 and all("groq.URL" in ln for ln in sends)
    assert groq.ready()


async def test_learning_uses_groq_when_it_is_the_brain(jarvis, monkeypatch, tmp_path):
    """2026-12-05: with Groq picked, learn.py's quiet call goes to Groq (the next model while one rests), not Claude."""
    _with_key(monkeypatch, tmp_path)
    jarvis.engine = "groq"
    seen = []

    def handler(request):
        body = __import__("json").loads(request.content)
        seen.append(body["model"])
        assert request.headers["Authorization"].startswith("Bearer gsk_") and "tools" not in body
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "5"}, text="Rate limit reached, try again in 5s")
        return httpx.Response(200, json={"choices": [{"message": {"content": '["The user plays chess."]'}}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(brain.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler)))

    async def no_haiku(*a, **k):
        raise AssertionError("Claude must not be asked when Groq answered")
    monkeypatch.setattr(jarvis, "_claude_once", no_haiku)
    out = await jarvis.extract_facts("system", "user: I play chess")
    assert out == '["The user plays chess."]' and seen[0] == groq.DEFAULT and seen[1] != groq.DEFAULT


async def test_learning_without_groq_key_uses_the_old_way(jarvis, monkeypatch):
    jarvis.engine = "groq"                                     # conftest: no key -> Haiku (faked) answers

    async def not_loaded():
        return {"server": False, "loaded": False}               # never the real Bionic
    monkeypatch.setattr(jarvis, "_lm_state", not_loaded)
    assert "(test) claude haiku" in await jarvis.extract_facts("system", "user")


def test_groq_gets_every_tool_but_only_the_matching_ones_in_full():
    """2026-12-05: one Groq round was ~5.4k tokens (3.2k of them the tools) against a 7-8k a minute free plan."""
    import json
    from jarvis import brain
    from jarvis import skills
    b = brain.Brain(FakeHub())
    _, local = b.build_request("remind me at 5 to call mom")
    _, cloud = b.build_request("remind me at 5 to call mom", cloud=True)
    names = lambda ts: [t["function"]["name"] for t in ts]              # noqa: E731
    assert names(cloud) == names(local)                                  # nothing missing: every tool callable
    by = {t["function"]["name"]: t["function"] for t in cloud}
    assert by["reminder"] == skills.BY_NAME["reminder"].schema()        # the matching tool in full
    assert by["web_lookup"] == skills.BY_NAME["web_lookup"].schema()
    assert by["look_at_screen"]["parameters"]["properties"] == {} and "Args:" in by["look_at_screen"]["description"]
    _, cloud = b.build_request("turn the volume up", cloud=True)          # the Brain: always in full
    assert {t["function"]["name"]: t["function"] for t in cloud}["memory"] == skills.BY_NAME["memory"].schema()
    assert {t["function"]["name"]: t["function"] for t in cloud}["github"]["parameters"]["properties"] == {}
    assert len(json.dumps(cloud)) < 0.7 * len(json.dumps(local))


def test_groq_how_to_keeps_the_info_tools():
    from jarvis import brain
    b = brain.Brain(FakeHub())
    _, local = b.build_request("how do I use the soundboard")
    _, cloud = b.build_request("how do I use the soundboard", cloud=True)
    assert [t["function"]["name"] for t in cloud] == [t["function"]["name"] for t in local]
    assert {t["function"]["name"]: t["function"] for t in cloud}["sanad_help"]["parameters"]["properties"]
