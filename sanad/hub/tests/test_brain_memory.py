"""Jarvis's Brain (memory.py, 2026-12-04, after Mila's brain): kinds, titled skills/projects, the prompt budget with
an index, recall, find_projects, the `memory` tool and the /admin endpoint. Never the real memory.json (conftest)."""
import json

import pytest

import brain
import memory
import server  # noqa: F401  (routes_admin is imported by server)
import routes_admin
from conftest import FakeHub


@pytest.mark.parametrize("text, kind", [
    ("Always answer in two sentences.", "rule"),
    ("Never open Edge.", "rule"),
    ("The user's name is Sam.", "me"),
    ("The user lives in Riyadh.", "me"),
    ("The user's sister is Sara.", "person"),
    ("The user prefers dark mode.", "preference"),
    ("The user is building a game called Qassa.", "project"),
    ("The user's car is a Camry.", "note"),
])
def test_guess_kind(text, kind):
    assert memory.guess_kind(text) == kind


def test_old_entries_load_with_a_kind_and_a_stable_id(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    monkeypatch.setattr(memory, "FILE", path)
    path.write_text(json.dumps([{"text": "Always speak English."}, {"text": "The user plays Deadlock."}]), "utf-8")
    first = memory.load()
    assert [f["kind"] for f in first] == ["rule", "preference"] and memory.load() == first


def test_a_skill_with_the_same_title_is_replaced_and_keeps_its_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    memory.remember_fact("1. open Discord", kind="skill", title="Morning setup")
    facts, changed = memory.remember_fact("1. open Discord\n2. open Spotify", kind="skill", title="morning setup")
    skills = [f for f in facts if f["kind"] == "skill"]
    assert changed and len(skills) == 1 and skills[0]["text"] == "1. open Discord\n2. open Spotify"
    assert skills[0]["title"] == "morning setup"


def test_prompt_has_rules_and_names_but_not_the_skill_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    memory.remember_fact("The user's name is Sam.")
    memory.remember_fact("Always answer short.")
    memory.upsert({"kind": "project", "title": "Safi", "text": "A mic app with a soundboard.", "path": "D:/x/Safi"})
    memory.upsert({"kind": "skill", "title": "Movie night", "text": "Dim the lights\nOpen Netflix in full screen"})
    p = memory.for_prompt()
    assert "Sam" in p and "ALWAYS follow" in p and "Always answer short." in p
    assert "Safi: A mic app" in p and "Movie night" in p and "Netflix" not in p
    assert "memory recall" in p


def test_what_does_not_fit_is_listed_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    for i in range(40):
        memory.upsert({"kind": "person", "title": f"Friend{i}", "text": f"Friend number {i} " + "x" * 120})
    p = memory.for_prompt(budget=900)
    assert len(p) < 1600 and "Also remembered" in p and "Friend39: Friend number 39" in p and "more)" in p


def test_recall_returns_the_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    memory.upsert({"kind": "skill", "title": "Movie night", "text": "Dim the lights\nOpen Netflix"})
    memory.remember_fact("The user's sister is Sara.")
    out = memory.search("movie night")
    assert out.startswith("[Taught skills] Movie night:") and "Open Netflix" in out
    assert "Sara" in memory.search("sister") and "Nothing" in memory.search("spaceship")


def test_find_projects_reads_the_readme_and_skips_known_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    root = tmp_path / "projects"
    (root / "Safi").mkdir(parents=True)
    (root / "Safi" / "README.md").write_text("# Safi\n\n![badge](x.svg)\n\nA **mic** app for [Discord](https://x).\n",
                                            "utf-8")
    (root / "Empty").mkdir()
    (root / ".git").mkdir()
    facts, added = memory.find_projects(root)
    assert added == ["Empty", "Safi"]
    safi = next(f for f in facts if f["title"] == "Safi")
    assert safi["kind"] == "project" and safi["text"] == "A mic app for Discord." and safi["path"].endswith("Safi")
    assert memory.find_projects(root)[1] == []


async def test_the_memory_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    (memory.PROJECTS_ROOT / "Nabd").mkdir(exist_ok=True)
    b = brain.Brain(FakeHub())
    assert await b.call_tool("memory", {"do": "remember", "kind": "skill", "title": "Movie night",
                                        "fact": "1. Dim the lights\n2. Open Netflix"}) == "Saved to memory."
    assert "2. Open Netflix" in await b.call_tool("memory", {"do": "recall", "fact": "movie night"})
    assert "Movie night" in b.system()
    assert "Nabd" in await b.call_tool("memory", {"do": "find_projects"})
    assert (await b.call_tool("memory", {"do": "forget", "title": "Movie night"})).startswith("Forgotten")
    assert not [f for f in memory.load() if f["kind"] == "skill"]


async def test_admin_edits_one_entry(tmp_path, monkeypatch):
    class Req:
        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body

    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    got = await routes_admin.admin_get_memory()
    assert {k["id"] for k in got["kinds"]} == set(memory.KINDS)
    r = await routes_admin.admin_update_memory(Req({"entry": {"kind": "project", "title": "Sanad", "text": "Hub"}}))
    entry = r["facts"][0]
    r = await routes_admin.admin_update_memory(Req({"entry": {**entry, "text": "Desk companion"}}))
    assert r["changed"] and [f["text"] for f in r["facts"]] == ["Desk companion"]
    bad = await routes_admin.admin_update_memory(Req({"entry": {"kind": "spaceship", "text": "x"}}))
    assert bad.status_code == 400


@pytest.mark.parametrize("typed, saved", [
    ("My name is Sam. I live in Riyadh.", "The user's name is Sam. The user lives in Riyadh."),
    ("Always call me Sam.", "Always call me Sam."),
    ("I'm a developer", "The user is a developer."),
])
def test_admin_text_is_third_person(typed, saved):
    assert memory.third_person(typed) == saved
