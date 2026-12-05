"""The Brain, 2026-12-05: ranking (stems, misheard words, meaning), the hint that rides with each question, facts
that update instead of piling up, backups + restore. Never the real memory.json or Bionic (conftest)."""
import asyncio

import pytest

import brain
import brainvec
import memory
from conftest import FakeHub


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    monkeypatch.setattr(memory, "BACKUP_DIR", tmp_path / "backups")
    memory.upsert({"kind": "project", "title": "Safi", "text": "A clean microphone app for Windows with a soundboard.",
                   "path": "D:/Projects/Safi"})
    memory.upsert({"kind": "project", "title": "Qassa", "text": "A local video editor driven by Claude."})
    memory.upsert({"kind": "person", "title": "Omar", "text": "The user's brother, studies medicine."})
    memory.upsert({"kind": "work", "title": "Network engineer at STC (2019-2022)", "text": "Ran the core network."})
    memory.upsert({"kind": "ability", "title": "Blender", "text": "Expert: modeling, rigging, animation."})
    memory.remember_fact("The user's name is Sam.")
    return memory


def test_terms_are_stemmed_without_filler():
    assert memory.terms("What are my brothers' names? Business games, studies") == \
        ["brother", "name", "business", "game", "study"]


def test_hint_finds_by_title_word_and_misheard_word(mem):
    assert "Omar" in mem.relevant_hint("what does Omar study")
    assert "folder: D:/Projects/Safi" in mem.relevant_hint("open the safi folder")
    assert "Qassa" in mem.relevant_hint("how is my qasa project")          # misheard: one letter short
    assert "Blender" in mem.relevant_hint("am I good at blender")


def test_hint_stays_quiet_for_commands_and_skips_what_is_always_in_the_prompt(mem):
    for said in ("play some music", "set a timer for 5 minutes", "what's the weather tomorrow", "open discord"):
        assert mem.relevant_hint(said) == "", said
    assert "Sam" not in mem.relevant_hint("what is my name")           # About me is in every prompt already


def test_meaning_alone_counts_only_when_it_stands_out(mem):
    facts = mem.load()
    safi = next(f["id"] for f in facts if f["title"] == "Safi")
    many = facts + [{"id": f"x{i}", "kind": "note", "title": "", "text": f"filler {i}", "ts": 0} for i in range(10)]
    vec = {f["id"]: 0.55 for f in many}
    assert mem.rank("tell me about my audio tool", many, vec) == []        # no word, nothing stands out
    vec[safi] = 0.70
    rows = mem.rank("tell me about my audio tool", many, vec)
    assert rows and rows[0][1]["id"] == safi and rows[0][2] == "meaning"


def test_search_ranks_the_title_first(mem):
    out = mem.search("Omar")
    assert out.startswith("[People] Omar:")


def test_a_new_city_replaces_the_old_one(mem):
    assert mem.add("I live in Riyadh") == "Okay, I'll remember that."
    said = mem.add("I live in Jeddah")
    assert said.startswith("Okay, updated.") and "Riyadh" in said
    texts = [f["text"] for f in mem.load()]
    assert "The user lives in Jeddah." in texts and not any("Riyadh" in t for t in texts)


def test_many_valued_facts_are_kept(mem):
    mem.add("my sister is Sara")
    mem.add("my sister is Noura")
    texts = " ".join(f["text"] for f in mem.load())
    assert "Sara" in texts and "Noura" in texts


@pytest.mark.parametrize("a, b", [
    ("The user's favorite game is Deadlock.", "The user's favorite game is Dota 2."),
    ("The user is 27 years old.", "The user is 28 years old."),
    ("The user works at STC.", "The user works for Aramco."),
])
def test_subject(a, b):
    assert memory.subject(a) and memory.subject(a) == memory.subject(b)


def test_forget_all_can_be_restored(mem):
    n = len(mem.load())
    said = mem.forget_all()
    assert "restore your brain" in said and mem.load() == []
    assert mem.backups()[0]["reason"] == "before-forget-all"
    assert "Restored my Brain" in mem.restore()
    assert len(mem.load()) == n
    assert "I have no earlier copy" not in mem.restore()   # the emptied Brain was kept: restore undoes the restore
    assert mem.load() == []


def test_backups_are_daily_and_capped(mem, monkeypatch):
    monkeypatch.setattr(memory, "MAX_BACKUPS", 3)
    for i in range(6):
        mem.remember_fact(f"Note number {i} about something else entirely {i * 7}.", kind="note")
        mem.backup("manual")
    assert len(mem.backups()) == 3


def test_no_backup_without_a_brain(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "none.json")
    monkeypatch.setattr(memory, "BACKUP_DIR", tmp_path / "b")
    assert memory.backup() is None and memory.restore() == "I have no earlier copy of my Brain to go back to."


# ---------------------------------------------------------------- brainvec with a fake Bionic
@pytest.fixture
def fake_bionic(monkeypatch):
    calls = []

    async def models():
        return [{"key": "qwen", "type": "llm", "loaded": True},
                {"key": "text-embedding-nomic-embed-text-v1.5", "type": "embedding", "loaded": True}]

    async def post(model, texts, timeout):
        calls.append(texts)
        return [[1.0, 0.0] if ("micro" in t.lower() or "audio" in t.lower()) else [0.0, 1.0] for t in texts]
    monkeypatch.setattr(brainvec, "_models", models)
    monkeypatch.setattr(brainvec, "_post", post)
    return calls


async def test_brainvec_indexes_once_and_scores(mem, fake_bionic):
    facts = mem.load()
    labels = {c["id"]: c["label"] for c in mem.categories()}
    assert await brainvec.sync(facts, labels)
    assert all(t.startswith("search_document: ") for t in fake_bionic[0])
    n = len(fake_bionic)
    assert await brainvec.sync(facts, labels) and len(fake_bionic) == n          # nothing changed: no new calls
    s = await brainvec.scores("my audio tool", facts, labels)
    safi = next(f["id"] for f in facts if f["title"] == "Safi")
    assert s[safi] == pytest.approx(1.0) and fake_bionic[-1][0].startswith("search_query: ")
    assert brainvec.status()["state"] == "on"


async def test_brainvec_is_quiet_without_bionic(mem):
    assert await brainvec.scores("anything", mem.load(), {}) is None        # conftest: no models


async def test_brainvec_off_by_setting(mem, fake_bionic, monkeypatch):
    monkeypatch.setattr(brainvec, "_get_settings", lambda: {"memory": {"semantic": False}})
    assert await brainvec.scores("my audio tool", mem.load(), {}) is None and not fake_bionic


async def test_the_hint_rides_with_the_question(mem):
    b = brain.Brain(FakeHub())
    hint = await b.recall_hint("what does Omar study")
    msgs, _tools = b.build_request("what does Omar study", recalled=hint)
    assert "From your Brain" in msgs[-1]["content"] and "medicine" in msgs[-1]["content"]
    assert await b.recall_hint("set a timer for 5 minutes") == ""


async def test_the_memory_tool_restores(mem):
    b = brain.Brain(FakeHub())
    mem.forget_all()
    out = await b.call_tool("memory", {"do": "restore"})
    assert out.startswith("Restored my Brain") and mem.load()
    assert "backup" in (await b.call_tool("memory", {"do": "backups"})).lower()


# ---------------------------------------------------------------- /admin → Brain → Recall & backups
class Req:
    def __init__(self, body=None, raw=b""):
        self._body, self._raw = body, raw

    async def json(self):
        return self._body

    async def body(self):
        return self._raw


async def test_admin_recall_backup_export_import(mem, monkeypatch):
    import json
    import server  # noqa: F401  (first: routes_admin is imported by server)
    import routes_admin

    events = []

    async def event(kind, text):
        events.append(text)
    monkeypatch.setattr(routes_admin.S.ui, "event", event)

    r = await routes_admin.admin_brain_search("what does omar study")
    assert r["rows"][0]["title"] == "Omar" and r["rows"][0]["why"] == "words" and "medicine" in r["hint"]
    assert r["semantic"]["enabled"] is True

    r = await routes_admin.admin_brain_backups(Req({"do": "backup"}))
    assert r["ok"] and r["backups"] and r["backups"][0]["reason"] == "manual"

    exported = json.loads((await routes_admin.admin_brain_export()).body)
    assert exported["sanad_brain"] == 1 and len(exported["entries"]) == len(mem.load())

    mem.forget_all()
    r = await routes_admin.admin_brain_import(Req(raw=json.dumps(exported).encode()))
    assert r["ok"] and r["text"].startswith(f"Imported: {len(exported['entries'])} new, 0 updated")
    again = await routes_admin.admin_brain_import(Req(raw=json.dumps(exported).encode()))
    assert again["text"].startswith("Imported: 0 new, 0 updated")          # merging twice adds nothing
    bad = await routes_admin.admin_brain_import(Req(raw=b"not json"))
    assert bad.status_code == 400

    r = await routes_admin.admin_brain_backups(Req({"do": "restore", "name": "nope.json"}))
    assert not r["ok"]
    assert (await routes_admin.admin_brain_backups(Req({"do": "explode"}))).status_code == 400


def test_short_forms_and_answer_style(mem):
    """Live 2026-12-05: "Tell me about my mic app in one sentence." found nothing (mic != microphone, and "in one
    sentence" diluted the meaning)."""
    assert memory.core_query("Tell me about my mic app in one sentence, please.") == "my mic app (microphone)"
    assert "Safi" in mem.relevant_hint("tell me about my mic app in one sentence")
    mem.remember_fact("The user's university is the university.", kind="me")
    assert memory.rank("what did I study at uni", loose=True)


def test_the_prompt_block_keeps_its_budget(mem):
    """2026-12-05: the user's Brain made a 3.3k block in every request; now it shrinks (projects to names, long
    name lists to the newest) and short skill names all stay."""
    for i in range(25):
        mem.upsert({"kind": "project", "title": f"Project{i}", "text": f"A project in D:/P/Project{i}."})
        mem.upsert({"kind": "work", "title": f"Senior something engineer at Company number {i} (2020)", "text": "x"})
    for s in ("Python", "Rust", "CSS", "Unity", "Photoshop"):
        mem.upsert({"kind": "ability", "title": s, "text": "Good."})
    p = mem.for_prompt()
    assert len(p) <= memory.PROMPT_CHARS + 400
    assert all(s in p for s in ("Python", "Rust", "CSS", "Unity", "Photoshop", "Sam"))
    assert "A project in" not in p and 'memory recall "Work & education"' in p
