"""The Box with the LOCAL model (2026-12-04): sections, JSON schema, the second look, and the fixes in code.
A fake model only (conftest: temp Brain + Box); the real one is measured by sanad/.jarvis/bench/box_bench.py."""
import json

import brainbox
import memory

CV = """WASEEM EXAMPLE
3D Artist | Riyadh
SKILLS AND ABILITIES
Blender & Substance Painter: modeling, texturing.
Software & Tools: Blender, Photoshop, Unity.
""" + "\n".join(f"Job {i}: VFX Artist at Studio {i} (2020) made effects for campaigns and events." for i in range(60)) + """
EDUCATION
Business Administration, University of The People (2024)
"""


def local(plans):
    asked = []

    async def call(system, user, schema=None):
        asked.append({"system": system, "user": user, "schema": schema})
        plan = plans[min(len(asked), len(plans)) - 1]
        return json.dumps(plan), "Qwen (local)"
    call.asked = asked
    return call


def setup_function():
    brainbox.configure(lambda: {"memory": {"organizer": "local"}})


def teardown_function():
    brainbox.configure(lambda: {})


def test_pieces_are_cut_between_lines_and_at_headings():
    parts = brainbox._chunks(CV, 3000)
    assert len(parts) >= 2 and all(len(p) <= 3000 for p in parts)
    assert "\n".join(parts).split() == CV.split()                     # nothing lost, no line cut in half
    assert any(p.startswith("EDUCATION") for p in parts)              # a new section starts a new piece


def test_missed_lines():
    facts = [{"title": "Blender", "text": "Uses Blender for modeling and texturing.", "kind": "ability"}]
    text = ("SKILLS\nBlender: modeling, texturing.\nI play Deadlock and Valorant with friends every Friday.\n"
            "أحب القهوة العربية بدون سكر\nwifi password: hunter2 for the router")
    jobs = [{"title": "Lecturer at PNU (2026)", "text": "Taught Blender, Photoshop and DaVinci Resolve.", "kind": "work"}]
    tools = "Software & Tools: Blender, Photoshop, DaVinci Resolve, Unity."
    assert brainbox.missed_lines(tools, jobs) == [tools]               # named in a job, but no skill entries
    jobs += [{"title": t, "text": "Uses it.", "kind": "ability"} for t in ("Blender", "Photoshop", "DaVinci Resolve")]
    assert brainbox.missed_lines(tools, jobs) == []
    assert not brainbox._unlisted("Blender & Substance Painter: modeling, rigging, animation, texturing.", jobs)
    missed = brainbox.missed_lines(text, facts)
    assert missed == ["I play Deadlock and Valorant with friends every Friday.", "أحب القهوة العربية بدون سكر"]


def test_local_clean_fixes_what_a_small_model_gets_wrong():
    memory.upsert({"kind": "preference", "text": "The user loves Arabic coffee without sugar."})
    plan = {"summary": "", "entries": [
        {"category": "skill", "title": "Blender Specialization – Skillshare (2023)", "text": "18 classes."},
        {"category": "skill", "title": "Photoshop", "text": "Uses it for posters."},
        {"category": "ability", "title": "McKinsey Forward Program – McKinsey & Company (2024)", "text": "Leadership."},
        {"category": "ability", "title": "Training & Lecturing", "text": "Lectures on 3D design."},
        {"category": "person", "title": "LinkedIn", "text": "linkedin.com/in/someone"},
        {"category": "person", "title": "the university", "text": "Volunteered 350 hours."},
        {"category": "person", "title": "Faris", "text": "The user's brother."},
        {"category": "person", "title": "Friends on Discord", "text": "The user plays with them every Friday."},
        {"category": "preference", "title": "", "text": "The user has full professional proficiency in English."},
        {"category": "preference", "title": "", "text": "The user wants answers short, max 2 sentences."},
        {"category": "note", "title": "", "text": "The user uploaded a file named CV.docx."},
        {"category": "me", "title": "", "text": "The user's name is Sam. The user lives in Riyadh."},
        {"category": "preference", "title": "", "text": "The user likes Arabic coffee without sugar."},
        {"category": "skill", "title": "Movie night", "text": "1. Open Netflix\n2. Set the volume to 30"},
    ]}
    out = [(e["category"], e["title"] or e["text"]) for e in brainbox.local_clean(plan, memory.load())["entries"]]
    assert out == [
        ("work", "Blender Specialization – Skillshare (2023)"),
        ("ability", "Photoshop"),
        ("work", "McKinsey Forward Program – McKinsey & Company (2024)"),
        ("ability", "Training & Lecturing"),
        ("me", "The user's LinkedIn: linkedin.com/in/someone"),
        ("work", "the university"),
        ("person", "Faris"),
        ("preference", "The user plays with them every Friday."),
        ("me", "The user has full professional proficiency in English."),
        ("rule", "The user wants answers short, max 2 sentences."),
        ("me", "The user's name is Sam."),
        ("me", "The user lives in Riyadh."),
        ("skill", "Movie night"),                                   # steps: a real Taught skill
    ]


async def test_local_organize_uses_the_schema_and_takes_a_second_look():
    call = local([
        {"summary": "Filed your car.", "entries": [
            {"category": "preference", "title": "", "text": "The user drives a white 2019 Toyota Camry."}]},
        {"summary": "", "entries": [
            {"category": "preference", "title": "", "text": "The user plays Deadlock with friends every Friday."}]},
    ])
    item = brainbox.add_text("my car is a white 2019 Toyota Camry\nI play Deadlock with my friends every Friday night")
    item = await brainbox.organize(item["id"], call)
    assert item["status"] == "done" and item["engine"] == "Qwen (local)"
    assert len(call.asked) == 2                                       # the Deadlock line got a second look
    first, second = call.asked
    assert "CV" not in first["user"] and "The user's text" in first["user"]
    enum = first["schema"]["properties"]["entries"]["items"]["properties"]["category"]["enum"]
    assert "skill" not in enum and "work" in enum and "me" in enum   # no steps in the drop: no Taught skills
    assert "NOT filed yet" in second["user"] and "Deadlock" in second["user"] and "Camry" not in second["user"]
    texts = [f["text"] for f in memory.load()]
    assert any("Camry" in t for t in texts) and any("Deadlock" in t for t in texts)
    assert "Undone" in brainbox.undo(item["id"]) and memory.load() == []


async def test_claude_path_is_unchanged():
    brainbox.configure(lambda: {"memory": {"organizer": "claude"}})
    asked = []

    async def call(system, user):                                     # two arguments: no schema for Claude
        asked.append(user)
        return json.dumps({"summary": "ok", "entries": [{"category": "me", "title": "", "text": "The user is tall."}]}), "Claude"
    item = brainbox.add_text("I am tall")
    item = await brainbox.organize(item["id"], call)
    assert item["status"] == "done" and len(asked) == 1 and asked[0].startswith("The drop")


def test_the_second_look_drops_repeats_in_other_words():
    memory.upsert({"kind": "work", "title": "AI Trainer at King Abdulaziz Public Library (2026)",
                   "text": "Delivered technical training content for the AI Generation Summer Camp."})
    memory.upsert({"kind": "work", "title": "Guest Lecturer at PNU (2026)", "text": "Taught Photoshop and Blender."})
    plan = {"summary": "", "entries": [
        {"category": "work", "title": "AI Generation Summer Camp Trainer",
         "text": "Delivered technical training content for the AI Generation Summer Camp."},
        {"category": "preference", "title": "", "text": "The user delivered technical training for the AI Generation Summer Camp."},
        {"category": "ability", "title": "Photoshop", "text": "Taught Photoshop."},          # a skill: kept
        {"category": "work", "title": "VFX Artist at Wallan (2025)", "text": "Made VFX for campaigns."},
    ]}
    second = brainbox.local_clean(plan, memory.load(), second=True)["entries"]
    assert [e["title"] or e["text"] for e in second] == ["Photoshop", "VFX Artist at Wallan (2025)"]
    first = brainbox.local_clean(plan, memory.load())["entries"]
    assert len(first) == 4                                            # the first read isn't filtered that way


def test_a_local_tidy_is_careful():
    """The plan the local model really made for the user's Brain (2026-12-04), replayed: careful mode refuses it."""
    facts = [memory.upsert(e)[1] for e in [
        {"kind": "project", "title": "Sanad", "text": "Old phone as a desk companion."},
        {"kind": "project", "title": "CardWars", "text": "1. Open STARTGAME.bat\n2. Host a room"},
        {"kind": "ability", "title": "JavaScript", "text": "On GitHub: used in 3 of the user's repos.", "source": "github"},
        {"kind": "ability", "title": "TypeScript", "text": "On GitHub: used in 3 of the user's repos.", "source": "github"},
        {"kind": "ability", "title": "Arabic", "text": "Native or bilingual proficiency."},
        {"kind": "ability", "title": "English", "text": "Full professional proficiency."},
        {"kind": "preference", "text": "The user likes tea."},
        {"kind": "preference", "text": "The user really likes tea a lot."},
        {"kind": "ability", "title": "Photoshop", "text": "Uses it."},
        {"kind": "ability", "title": "Photoshop CC", "text": "Teaches it."},
    ]]
    plan = {"summary": "Made a tools category.", "new_categories": [{"label": "tools", "titled": True}],
            "moves": [{"n": 1, "category": "tools"}, {"n": 2, "category": "skill"}, {"n": 5, "category": "preference"},
                      {"n": 6, "category": "me"}],
            "merges": [{"ns": [3, 4], "category": "ability", "title": "Programming", "text": "JS and TS."},
                       {"ns": [5, 6], "category": "ability", "title": "Languages", "text": "Arabic and English."},
                       {"ns": [7, 8], "category": "preference", "title": "", "text": "The user really likes tea."},
                       {"ns": [9, 10], "category": "ability", "title": "Photoshop", "text": "Uses and teaches it."}],
            "renames": [{"n": 1, "title": "Sanad (Desk Companion)"}, {"n": 6, "title": "English language"}]}
    res = brainbox.apply_tidy(plan, facts, "t", careful=True)
    assert res["categories"] == [] and res["counts"] == {"merged": 2, "moved": 1}     # 6 moved: no rename after
    titles = {f["title"] for f in memory.load()}
    assert {"Sanad", "CardWars", "JavaScript", "TypeScript", "Arabic"} <= titles       # untouched
    assert "Programming" not in titles and "Languages" not in titles and "Sanad (Desk Companion)" not in titles
    assert next(f for f in memory.load() if f["title"] == "CardWars")["kind"] == "project"
    assert any(f["kind"] == "me" and "English" in f["text"] for f in memory.load())   # titled → me is fine
    assert not any(c["id"] == "tools" for c in memory.categories())
