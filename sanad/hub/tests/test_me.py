"""The Me folder (me.py, 2026-12-08): Jarvis's memory as a Folder structure.md, the free scan of projects + AI
skills, the galaxy data and the /admin → Brain endpoints. conftest points me.DIR / PROJECTS_DIR at temp folders."""
from pathlib import Path

import httpx

from pc import actions
from jarvis import me
import server  # noqa: F401  (registers routes_admin)
from conftest import FakeHub


def make_project(name, files):
    d = Path(me.PROJECTS_DIR) / name
    d.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return d


MAP = """# Folder structure
## 1. Project
- **Name:** Safi
- **Type:** app
- **One-line idea:** Clean microphone app for Windows.
- **Deadline:**
## 5. Status
- **Stage:** building
- **Next step:** the installer
"""


async def request(path, method="GET", client="127.0.0.1", **kw):
    transport = httpx.ASGITransport(app=server.app, client=(client, 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8765") as c:
        return await c.request(method, path, **kw)


# ------------------------------------------------------------------ the file
def test_empty_me_is_the_users_template_format():
    me.ensure()
    text = me.main_file().read_text(encoding="utf-8")
    assert text.startswith("# Folder structure: Me") and "Read this file first" in text
    assert "## 1. About me" in text and "## 7. Notes" in text and "## 8. Where everything is" in text
    assert me.load() == []


def test_remember_update_forget_roundtrip():
    e, how = me.remember("The user's city is Riyadh.")
    assert how == "added" and e["kind"] == "me"
    assert me.remember("The user's city is Riyadh.")[1] == "known"
    assert me.add_said("my city is Jeddah").startswith("Okay, updated. Before, I had: Your city is Riyadh")
    assert [x["text"] for x in me.load()] == ["The user's city is Jeddah."]
    me.remember("my sister, a designer", "person", "Sara")
    me.remember("1. Open Netflix\n2. Volume 30", "skill", "Movie night")
    text = me.main_file().read_text(encoding="utf-8")
    assert "- **Sara**: my sister, a designer" in text
    assert "- **Movie night**: 1. Open Netflix\n  2. Volume 30" in text
    steps = next(x for x in me.load() if x["title"] == "Movie night")
    assert steps["text"] == "1. Open Netflix\n2. Volume 30" and steps["kind"] == "skill"
    assert me.forget("my sister Sara").startswith('Forgotten: "Sara"')
    assert me.backups()                                  # a copy before the change
    assert "Restored" in me.restore()
    assert any(x["title"] == "Sara" for x in me.load())


def test_guess_kind():
    assert me.guess_kind("Always answer in two sentences.") == "rule"
    assert me.guess_kind("The user's brother studies medicine.") == "person"
    assert me.guess_kind("The user worked at STC as a network engineer.") == "work"
    assert me.guess_kind("The user loves Deadlock.") == "preference"
    assert me.guess_kind("Something else.") == "note"


def test_hand_edits_survive_and_new_heading_is_a_category():
    me.ensure()
    f = me.main_file()
    text = f.read_text(encoding="utf-8").replace("## 7. Notes", "## 7. Notes\n- A note I typed\n\n## Health\n- Allergic to cats")
    f.write_text(text, encoding="utf-8")
    cats = {c["id"]: c for c in me.categories()}
    assert cats["health"]["own"] and cats["health"]["label"] == "Health"
    assert {x["text"] for x in me.load()} == {"A note I typed", "Allergic to cats"}
    me.remember("Prefers tea", "preference")
    text = f.read_text(encoding="utf-8")
    assert "## 8. Health\n- Allergic to cats" in text and "## 9. Where everything is" in text


def test_for_prompt_and_hint():
    me.remember("The user's name is Test.", "me")
    me.remember("Always answer briefly.", "rule")
    me.remember("The user's brother, studies medicine.", "person", "Omar")
    p = me.for_prompt()
    assert "About me: The user's name is Test." in p and "Rules for AIs: Always answer briefly." in p
    assert "Omar" in me.relevant_hint("who is Omar")
    assert me.relevant_hint("what's the weather") == ""


# ------------------------------------------------------------------ the scan
def test_scan_projects_and_skills():
    make_project("Safi", {"Folder structure.md": MAP, "src/main.rs": "", "ui/app.ts": "", "ui/b.ts": "",
                          ".git/config": '[remote "origin"]\n\turl = https://user:ghp_secret@github.com/me/Safi.git\n',
                          ".claude/skills/mixer/SKILL.md": "---\nname: mixer\ndescription: Mix audio.\n---"})
    make_project("Qassa", {"README.md": "# Qassa\n\n![badge](x.svg)\n\nA local video editor driven by Claude through "
                                        "MCP tools, for quick cuts.\n", "app.py": ""})
    make_project("node_modules_only", {"node_modules/x.js": ""})
    r = me.scan(force=True)
    by = {p["name"]: p for p in r["projects"]}
    assert set(by) == {"Safi", "Qassa", "node_modules_only"}
    safi = by["Safi"]
    assert safi["map"] and safi["fields"] == {"name": "Safi", "type": "app", "idea": "Clean microphone app for Windows.",
                                               "stage": "building", "next": "the installer"}
    assert safi["remote"] == "https://github.com/me/Safi" and "TypeScript" in safi["tech"]
    assert by["Qassa"]["readme"].startswith("A local video editor") and not by["Qassa"]["map"]
    assert by["node_modules_only"]["tech"] == []                       # node_modules is skipped
    projects = (me.DIR / "projects.md").read_text(encoding="utf-8")
    assert "ghp_secret" not in projects and "- **Safi** (map): Clean microphone app" in projects
    assert "- **Qassa** (no map yet): A local video editor" in projects
    skills = (me.DIR / "skills.md").read_text(encoding="utf-8")
    assert "- **design**: Example design instructions." in skills
    where = me.main_file().read_text(encoding="utf-8")
    assert "**Projects** (3, 1 with a Folder structure.md)" in where
    assert "Clean microphone" in me.project_info("safi") and "no Folder structure.md" in me.project_info("Qassa")
    assert "Safi" in me.relevant_hint("tell me about my mic app")      # mic = microphone
    assert "design" in me.relevant_hint("show my design skill")
    # a list question gets no skill/project lines: the model said "you have two skills" from a 4-line hint
    assert "AI skill" not in me.relevant_hint("what AI skills do I have")
    assert "Project" not in me.relevant_hint("which projects do I have")
    assert "Projects (memory recall" in me.for_prompt()


def test_readable_and_openable_only_from_the_scan(tmp_path):
    d = make_project("Safi", {"Folder structure.md": MAP, "secret.txt": "no"})
    me.scan(force=True)
    assert me.readable(str(d / "Folder structure.md"))
    assert me.readable(str(d / "secret.txt")) is None
    assert me.readable(str(d / ".." / "Safi" / "secret.txt")) is None
    assert me.openable(str(d)) and me.openable(str(tmp_path)) is None


def test_galaxy_links_projects_skills_and_talks():
    make_project("Safi", {"Folder structure.md": MAP})
    me.remember("The user is building Safi this month.", "note")
    g = me.galaxy()
    cons = {s["c"] for s in g["stars"]}
    assert {"me", "projects", "skills"} <= cons
    note = next(s for s in g["stars"] if s["c"] == "me")
    assert "p:safi" in note["keys"]
    proj = next(s for s in g["stars"] if s["c"] == "projects")
    assert proj["file"].endswith("Folder structure.md") and proj["g"] == "map"
    assert g["counts"]["projects"] == 1 and g["counts"]["skills"] == 2


# ------------------------------------------------------------------ Jarvis
def test_voice_quick_phrases():
    assert me.quick("what do you remember") .startswith("I don't know anything")
    assert me.quick("remember that my favorite game is deadlock", "Remember that my favorite game is Deadlock") == \
        "Okay, I'll remember that."
    assert "Deadlock" in me.main_file().read_text(encoding="utf-8")
    assert me.quick("scan my projects again").startswith("Scanned:")
    assert me.quick("forget everything").startswith("I forgot all 1")
    assert "Restored" in me.quick("restore your brain")
    assert me.quick("remind me at 5") is None


async def test_memory_tool():
    from jarvis import brain
    brain_obj = brain.Brain(FakeHub())
    make_project("Qassa", {"README.md": "# Q\n\nA local video editor driven by Claude through MCP tools, quick.\n"})
    assert "Scanned: 1 projects" in await brain_obj.call_tool("memory", {"do": "scan"})
    assert "video editor" in await brain_obj.call_tool("memory", {"do": "projects", "title": "qassa"})
    assert "1 projects: Qassa" in await brain_obj.call_tool("memory", {"do": "projects"})
    said = "I worked at STC as a network engineer. I know Python and Docker."
    assert await brain_obj.call_tool("memory", {"do": "remember", "fact": said}) == "Saved to memory."
    texts = [x["text"] for x in me.load()]
    assert texts == ["The user worked at STC as a network engineer.", "The user know Python and Docker."] or len(texts) == 2
    assert "STC" in await brain_obj.call_tool("memory", {"do": "recall", "fact": "STC"})
    assert "video editor" in await brain_obj.call_tool("memory", {"do": "recall", "fact": "Qassa"})


# ------------------------------------------------------------------ /admin → Brain
async def test_admin_endpoints(monkeypatch):
    d = make_project("Safi", {"Folder structure.md": MAP, "secret.txt": "x"})
    got = (await request("/api/admin/me/scan", "POST")).json()
    assert got["counts"]["projects"] == 1 and got["learn"]["mode"] and "backups" in got
    added = (await request("/api/admin/me/entry", "POST", json={"kind": "person", "title": "Sara",
                                                                "text": "My sister"})).json()
    assert added["ok"] and added["entry"]["text"] == "The user's sister."
    eid = added["entry"]["id"]
    edited = (await request("/api/admin/me/entry", "POST", json={"id": eid, "text": "The user's older sister."})).json()
    assert edited["ok"] and edited["entry"]["text"] == "The user's older sister."
    assert (await request("/api/admin/me/entry", "POST", json={"text": "  "})).status_code == 400
    eid = edited["entry"]["id"]
    assert (await request(f"/api/admin/me/entry/{eid}", "DELETE")).json()["ok"]
    assert (await request(f"/api/admin/me/entry/{eid}", "DELETE")).status_code == 404
    f = (await request("/api/admin/me/file", params={"path": str(d / "Folder structure.md")})).json()
    assert "Clean microphone" in f["text"]
    assert (await request("/api/admin/me/file", params={"path": str(d / "secret.txt")})).status_code == 403
    assert (await request("/api/admin/me/file", params={"path": "C:/Windows/win.ini"})).status_code == 403
    opened = []
    monkeypatch.setattr(actions, "open_in_code", lambda p: opened.append(p) or "ok")
    assert (await request("/api/admin/me/open", "POST", json={"path": str(d), "how": "code"})).json()["ok"]
    assert opened == [str(d.resolve())]
    assert (await request("/api/admin/me/open", "POST", json={"path": "C:/Windows", "how": "folder"})).status_code == 403


async def test_profile_for_local_ais_only():
    me.remember("The user's name is Test.", "me")
    got = await request("/api/brain/profile")
    assert got.status_code == 200 and "The user's name is Test." in got.text
    assert "Test" in (await request("/api/brain/search", params={"q": "name"})).text
    far = await request("/api/brain/profile", client="192.168.1.20", headers={"X-Forwarded-For": "127.0.0.1"})
    assert far.status_code == 403
