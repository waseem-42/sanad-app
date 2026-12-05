import json

import memory


def test_forgetting_one_fact_preserves_new_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory.json")
    original, _ = memory.remember_fact("The user prefers dark mode.")
    assert memory.add("my cat is Luna") == "Okay, I'll remember that."
    assert memory.add_fact("The user plays Deadlock.")

    current, removed = memory.forget_id(original[0]["id"])

    assert removed
    assert [f["text"] for f in current] == ["The user's cat is Luna.", "The user plays Deadlock."]
    assert current[1]["learned"]
    assert memory.forget_id(original[0]["id"]) == (current, False)


def test_remember_deduplicates_and_preserves_legacy_fact(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    monkeypatch.setattr(memory, "FILE", path)
    path.write_text(json.dumps([{"text": "The user prefers tea."}]), encoding="utf-8")
    before = memory.load()

    assert memory.remember_fact("  THE USER PREFERS   TEA. ") == (before, False)
    current, added = memory.remember_fact("The user works at home.")

    assert added
    assert current[0]["id"] == before[0]["id"]
    assert memory.forget_id(before[0]["id"]) == ([current[1]], True)
