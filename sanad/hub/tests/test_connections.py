"""connections.py: GitHub + folders feed the Brain (fake gh, temp memory / Box / folders: never the real ones)."""
import asyncio
import json

import brainbox
import connections
import memory

PROFILE = {"login": "octo", "name": "Octo", "bio": "Builds desk gadgets", "location": None, "company": None,
           "blog": "", "html_url": "https://github.com/octo"}
REPOS = [
    {"name": "Sanad", "full_name": "octo/Sanad", "description": "Old phone as a desk companion", "private": True,
     "fork": False, "archived": False, "html_url": "https://github.com/octo/Sanad", "pushed_at": "2026-12-01T00:00:00Z",
     "stargazers_count": 0, "topics": ["jarvis"]},
    {"name": "Tool", "full_name": "octo/Tool", "description": "", "private": False, "fork": False, "archived": False,
     "html_url": "https://github.com/octo/Tool", "pushed_at": "2026-10-01T00:00:00Z", "stargazers_count": 1,
     "topics": []},
    {"name": "someone-else", "full_name": "octo/someone-else", "description": "a fork", "private": False,
     "fork": True, "html_url": "x"},
]
LANGS = {"octo/Sanad": {"Python": 9000, "JavaScript": 3000, "Batchfile": 20}, "octo/Tool": {"Rust": 500}}
READMES = {"octo/Sanad": "# Sanad\n\n![badge](x.svg)\n\nSanad turns an old Android phone into a touch panel and voice "
                         "assistant for the PC.\n", "octo/Tool": "# Tool\n"}


def fake_gh(repos=REPOS):
    def gh(*args, timeout=30):
        path = args[1]
        if path == "user":
            return json.dumps(PROFILE)
        if path.startswith("user/repos"):
            return json.dumps(repos[:2]) + "\n" + json.dumps(repos[2:])     # two pages, back to back
        full = "/".join(path.split("/")[1:3])
        if path.endswith("/languages"):
            return json.dumps(LANGS.get(full, {}))
        if path.endswith("/readme"):
            if full not in READMES:
                raise RuntimeError("Not Found")
            return READMES[full]
        raise RuntimeError("unexpected " + path)
    return gh


def test_readme_summary_skips_headings_badges_and_html():
    text = "# T\n\n[![x](y)](z)\n\n&nbsp;·&nbsp; Windows 10 / 11 &nbsp;·&nbsp; English\n\n<p>hi</p>\n\n" \
           "This tool makes **your** microphone clean with [AI](http://x), on Windows, for free.\n"
    assert connections.readme_summary(text) == "This tool makes your microphone clean with AI, on Windows, for free."
    assert connections.readme_summary("# Only a title\n") == ""


def test_github_sync_files_projects_skills_and_me(monkeypatch):
    monkeypatch.setattr(connections, "_gh", fake_gh())
    r = asyncio.run(connections.sync_github(connect=True))
    assert r["ok"] and r["changed"], r
    facts = memory.load()
    projects = {f["title"]: f for f in facts if f["kind"] == "project"}
    assert set(projects) == {"Sanad", "Tool"}                         # the fork is skipped
    assert "touch panel and voice assistant" in projects["Sanad"]["text"]
    assert "https://github.com/octo/Sanad" in projects["Sanad"]["text"] and "private" in projects["Sanad"]["text"]
    skills = {f["title"] for f in facts if f["kind"] == "ability"}
    assert skills == {"Python", "JavaScript", "Rust"}                 # Batchfile is too small a share
    assert any(f["kind"] == "me" and "octo" in f["text"] for f in facts)
    assert all(f.get("source") == "github" for f in facts)
    s = connections.state()["github"]
    assert s["on"] and s["login"] == "octo" and s["last"] > 0
    item = brainbox.items()[0]
    assert item["kind"] == "github" and item["status"] == "done" and item["engine"] == "GitHub"
    # again: nothing new, no second Box item
    r2 = asyncio.run(connections.sync_github())
    assert r2["ok"] and not r2["changed"] and len(brainbox.items()) == 1
    # Undo takes it all back
    assert "Undone" in brainbox.undo(item["id"])
    assert memory.load() == []


def test_github_keeps_what_the_user_wrote(monkeypatch):
    memory.upsert({"kind": "project", "title": "sanad", "text": "My desk companion. Folder D:\\Sanad.",
                   "path": "D:\\Sanad"})
    memory.upsert({"kind": "ability", "title": "Python", "text": "Uses it at work."})
    monkeypatch.setattr(connections, "_gh", fake_gh())
    asyncio.run(connections.sync_github(connect=True))
    facts = {(f["kind"], f["title"].lower()): f for f in memory.load()}
    p = facts[("project", "sanad")]
    assert p["text"].startswith("My desk companion.") and "On GitHub: https://github.com/octo/Sanad" in p["text"]
    assert p.get("path") == "D:\\Sanad" and p.get("source") != "github"
    py = facts[("ability", "python")]
    assert py["text"].startswith("Uses it at work.") and "On GitHub: used in 1" in py["text"]
    # a second sync replaces the GitHub line instead of adding another
    asyncio.run(connections.sync_github())
    p = next(f for f in memory.load() if f["title"].lower() == "sanad")
    assert p["text"].count("On GitHub:") == 1
    # disconnect + forget: GitHub-only entries go, the user's own lose only the GitHub line
    text = connections.disconnect_github(forget=True)
    assert "disconnected" in text
    left = {(f["kind"], f["title"].lower()): f for f in memory.load()}
    assert ("project", "tool") not in left and ("ability", "rust") not in left
    assert left[("project", "sanad")]["text"] == "My desk companion. Folder D:\\Sanad."
    assert left[("ability", "python")]["text"] == "Uses it at work."
    assert not connections.state()["github"]["on"]


def test_private_repos_can_be_left_out(monkeypatch):
    monkeypatch.setattr(connections, "_gh", fake_gh())
    connections._set_github(private=False)
    asyncio.run(connections.sync_github(connect=True))
    assert {f["title"] for f in memory.load() if f["kind"] == "project"} == {"Tool"}


def test_github_not_signed_in_says_how(monkeypatch):
    def gh(*a, **k):
        raise RuntimeError("GitHub isn't signed in on this PC: run gh auth login once")
    monkeypatch.setattr(connections, "_gh", gh)
    r = asyncio.run(connections.sync_github(connect=True))
    assert not r["ok"] and "gh auth login" in r["text"]
    assert not connections.state()["github"]["on"] and memory.load() == []


def test_secrets_never_come_in(monkeypatch):
    repos = [dict(REPOS[1], name="keys", full_name="octo/keys", description="my password is hunter2")]
    monkeypatch.setattr(connections, "_gh", fake_gh(repos))
    asyncio.run(connections.sync_github(connect=True))
    assert not any("hunter2" in f["text"] for f in memory.load())


def test_folder_files_go_to_the_box(tmp_path):
    folder = tmp_path / "CV"
    (folder / "old").mkdir(parents=True)
    (folder / "cv.txt").write_text("I worked at STC from 2019 to 2022.", encoding="utf-8")
    (folder / "old" / "notes.md").write_text("I like football.", encoding="utf-8")
    (folder / "photo.png").write_bytes(b"\x89PNG")                       # not a type the Box reads
    (folder / ".git").mkdir()
    (folder / ".git" / "x.txt").write_text("ignored", encoding="utf-8")
    ok, text = connections.add_folder(str(folder))
    assert ok, text
    filed = []

    async def organize(item_id):
        filed.append(item_id)

    async def run():
        r = await connections.sync_folders(organize)
        await asyncio.gather(*connections._tasks)
        return r
    r = asyncio.run(run())
    assert r["ok"] and len(r["items"]) == 2 and sorted(filed) == sorted(r["items"])
    names = sorted(i["name"] for i in brainbox.items())
    assert names == ["CV/cv.txt", "CV/old/notes.md"]
    # nothing new the second time; a changed file comes again
    assert asyncio.run(connections.sync_folders(organize))["items"] == []
    (folder / "cv.txt").write_text("I worked at STC from 2019 to 2023, then at Aramco.", encoding="utf-8")
    assert len(asyncio.run(run())["items"]) == 1
    assert connections.remove_folder(str(folder)) and connections.state()["folders"] == []


def test_folder_guards(tmp_path):
    assert not connections.add_folder(str(tmp_path / "missing"))[0]
    assert not connections.add_folder("C:\\")[0]                        # a whole drive
    assert not connections.add_folder("")[0]
    assert connections.add_folder(str(tmp_path))[0]
    assert "already" in connections.add_folder(str(tmp_path))[1]


def test_a_github_box_item_is_never_sent_to_a_model(monkeypatch):
    monkeypatch.setattr(connections, "_gh", fake_gh())
    asyncio.run(connections.sync_github(connect=True))
    item = brainbox.items()[0]

    async def call(system, user):
        raise AssertionError("a GitHub sync must not go to a model")
    assert asyncio.run(brainbox.organize(item["id"], call))["kind"] == "github"


def test_jarvis_connects_github_and_folders(monkeypatch, tmp_path):
    import brain

    class Hub:
        pass
    b = brain.Brain(Hub())
    monkeypatch.setattr(connections, "_gh", fake_gh())
    said = asyncio.run(b.call_tool("memory", {"do": "connect"}))
    assert "Nothing is connected" in said
    b._said = "Connect my GitHub to your brain"                   # the local model often sends no fact
    assert "2 repos" in asyncio.run(b.call_tool("memory", {"do": "connect"}))
    b._said = ""
    said = asyncio.run(b.call_tool("memory", {"do": "connect", "fact": "github"}))
    assert "up to date" in said and any(f["title"] == "Sanad" for f in memory.load())
    (tmp_path / "a.txt").write_text("I like tea.", encoding="utf-8")

    async def no_file(self, item_id):
        return None
    monkeypatch.setattr(brain.Brain, "organize_box", no_file)
    said = asyncio.run(b.call_tool("memory", {"do": "connect", "fact": str(tmp_path)}))
    assert "Connected the folder" in said and "1 file sent to the Box" in said
    said = asyncio.run(b.call_tool("memory", {"do": "connect"}))                # sync everything connected
    assert "up to date" in said and "No new files" in said


def test_admin_endpoints(monkeypatch, tmp_path):
    import server
    import routes_admin as ra
    monkeypatch.setattr(connections, "_gh", fake_gh())

    async def no_file(item_id):
        return None
    monkeypatch.setattr(server.brain, "organize_box", no_file)

    async def run():
        assert (await ra.admin_connections())["github"]["on"] is False
        r = await ra.admin_conn_github({"action": "connect"})
        assert r["ok"] and r["connections"]["github"]["login"] == "octo" and r["connections"]["github"]["known"] >= 5
        assert any(i["kind"] == "github" for i in r["items"])
        assert (await ra.admin_conn_folder({"action": "add", "path": str(tmp_path / "nope")})).status_code == 400
        r = await ra.admin_conn_folder({"action": "add", "path": str(tmp_path)})
        assert r["ok"] and len(r["connections"]["folders"]) == 1
        r = await ra.admin_conn_github({"action": "disconnect"})
        assert not r["connections"]["github"]["on"]
        gh_item = next(i for i in r["items"] if i["kind"] == "github")
        assert (await ra.admin_box_cmd(gh_item["id"], "organize")).status_code == 400
    asyncio.run(run())
