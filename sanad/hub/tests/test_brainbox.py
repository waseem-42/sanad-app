"""The Box (brainbox.py) and the Brain's categories (2026-12-04): drops are filed by a FAKE model here (never Claude or
the local model), undo puts everything back, files (PDF / Word) are read, secrets are never kept."""
import asyncio
import io
import json
import zipfile

import pytest

import brain
import brainbox
import memory
import server  # noqa: F401  (routes_admin is imported by server)
import routes_admin
from conftest import FakeHub

CV_PLAN = {
    "summary": "I filed your CV: 2 jobs, 3 skills and your name.",
    "new_categories": [{"label": "Certificates", "titled": True, "help": "Courses and certificates"}],
    "entries": [
        {"category": "me", "title": "", "text": "The user's name is Sam and they live in Riyadh."},
        {"category": "ability", "title": "Python", "text": "5 years, Django and FastAPI."},
        {"category": "My skills", "title": "Docker", "text": "Daily use."},
        {"category": "ability", "title": "Kubernetes", "text": "CKA level."},
        {"category": "work", "title": "Network engineer at STC (2019-2022)", "text": "Ran the core network."},
        {"category": "work", "title": "Cloud engineer at Aramco (2022-now)", "text": "Builds the cloud platform."},
        {"category": "Certificates", "title": "CKA", "text": "Certified Kubernetes Administrator, 2023."},
        {"category": "note", "title": "", "text": "The user's bank card number is 4111 1111 1111 1111."},
        {"category": "project", "title": "Safi", "text": "A mic app with a soundboard for Discord, now in beta."},
    ],
}


def fake_call(plans):
    """An organizer that answers the given plans in turn, and records what it was asked."""
    asked = []

    async def call(system, user):
        asked.append((system, user))
        plan = plans[min(len(asked), len(plans)) - 1]
        return ("```json\n" + json.dumps(plan) + "\n```" if isinstance(plan, dict) else plan), "Fake"
    call.asked = asked
    return call


def by_title(title):
    return next(f for f in memory.load() if f["title"] == title)


async def test_a_cv_is_filed_into_categories_and_undo_puts_it_back():
    memory.upsert({"kind": "project", "title": "Safi", "text": "A mic app."})
    item = brainbox.add_text("Sam, Riyadh. Python, Docker, Kubernetes. STC 2019-2022, Aramco. CKA. Safi beta.",
                             "My CV")
    call = fake_call([CV_PLAN])
    done = await brainbox.organize(item["id"], call)
    assert done["status"] == "done" and done["engine"] == "Fake" and "CV" in done["summary"]
    system, user = call.asked[0]
    assert "ability" in system and "project: Safi" in system and "STC 2019-2022" in user
    kinds = {c["id"]: c for c in memory.categories()}
    assert "certificates" in kinds and not kinds["certificates"]["builtin"]
    assert by_title("Docker")["kind"] == "ability" and by_title("CKA")["kind"] == "certificates"
    assert by_title("Network engineer at STC (2019-2022)")["kind"] == "work"
    assert by_title("Safi")["text"].endswith("now in beta.") and by_title("Safi")["source"] == item["id"]
    assert not any("4111" in f["text"] for f in memory.load())                 # a card number is never kept
    assert done["counts"] == {"About me": 1, "My skills": 3, "Work & education": 2, "Certificates": 1, "Projects": 1}
    d = brainbox.details(item["id"])
    assert len(d["added"]) == 7 and d["changed"][0]["before"]["text"] == "A mic app."
    p = memory.for_prompt()
    assert "My skills: Python, Docker, Kubernetes." in p and "Certificates: CKA." in p and "Sam" in p

    assert brainbox.undo(item["id"]).startswith("Undone: 8 changes")
    assert [(f["title"], f["text"]) for f in memory.load()] == [("Safi", "A mic app.")]
    assert "certificates" not in {c["id"] for c in memory.categories()}
    assert brainbox.get(item["id"])["status"] == "undone"
    assert brainbox.undo(item["id"]) == "There's nothing to undo."


async def test_a_bad_answer_fails_cleanly_and_can_be_filed_again():
    item = brainbox.add_text("I like tea.")
    failed = await brainbox.organize(item["id"], fake_call(["Sorry, I can't."]))
    assert failed["status"] == "failed" and "no JSON" in failed["note"]
    plan = {"summary": "Noted.", "entries": [{"category": "preference", "text": "I like tea."}]}
    done = await brainbox.organize(item["id"], fake_call([plan]))
    assert done["status"] == "done" and memory.load()[0]["text"] == "The user likes tea."


async def test_nothing_answered_keeps_it_waiting_to_retry():
    item = brainbox.add_text("Something")

    async def nobody(system, user):
        return None, ""
    out = await brainbox.organize(item["id"], nobody)
    assert out["status"] == "failed" and "no model" in out["note"]


async def test_long_text_goes_in_parts(monkeypatch):
    monkeypatch.setitem(brainbox.CHUNK, "claude", 400)
    text = "\n\n".join(f"Paragraph {i}: " + "word " * 40 for i in range(6))
    item = brainbox.add_text(text)
    call = fake_call([{"summary": "", "entries": [{"category": "note", "text": "The user wrote a long thing."}]}])
    done = await brainbox.organize(item["id"], call)
    assert len(call.asked) > 2 and "part 1 of" in call.asked[0][1] and done["status"] == "done"
    assert len(memory.load()) == 1                                   # the same fact from every part: kept once


def _pdf(text: str) -> bytes:
    """A minimal one-page PDF with `text` (built by hand, offsets computed)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="x"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def test_files_are_read():
    pdf = brainbox.add_file("cv.pdf", _pdf("Sam - Cloud engineer"))
    assert "Sam - Cloud engineer" in brainbox.text_of(pdf) and (brainbox.DIR / f"{pdf['id']}.pdf").exists()
    doc = brainbox.add_file("notes.docx", _docx(["I play Deadlock", "My sister is Sara &amp; she is 20"]))
    assert brainbox.text_of(doc).split("\n")[:2] == ["I play Deadlock", "My sister is Sara & she is 20"]
    html = brainbox.add_file("page.html", b"<html><style>x{}</style><p>Hello <b>there</b></p></html>")
    assert brainbox.text_of(html).strip() == "Hello there"
    with pytest.raises(ValueError, match="not .exe"):
        brainbox.add_file("virus.exe", b"MZ")
    with pytest.raises(ValueError, match="couldn't find any text"):
        brainbox.add_file("empty.txt", b"   ")
    assert brainbox.remove(pdf["id"]) and not (brainbox.DIR / f"{pdf['id']}.pdf").exists()
    assert [i["name"] for i in brainbox.items()] == ["page.html", "notes.docx"]


def test_secrets_are_dropped_from_a_plan():
    plan = brainbox.parse_plan(json.dumps({"entries": [
        {"category": "note", "text": "The user's password is hunter2."},
        {"category": "me", "text": "The user's IBAN is SA03 8000 0000 6080 1016 7519."},
        {"category": "note", "text": "Key gsk_" + "x" * 30},       # built here: a key-shaped literal stops the push
        {"category": "preference", "text": "The user likes tea."}]}))
    assert [e["text"] for e in plan["entries"]] == ["The user likes tea."]


async def test_tidy_moves_merges_renames_and_undo():
    memory.upsert({"kind": "note", "title": "", "text": "The user is great at Blender."})
    memory.upsert({"kind": "person", "title": "Sara", "text": "The user's sister."})
    memory.upsert({"kind": "person", "title": "Sarah", "text": "Born 3 March."})
    memory.upsert({"kind": "project", "title": "sanad hub", "text": "Desk companion."})
    before = memory.load()
    plan = {"summary": "Moved Blender, merged Sara, renamed Sanad.",
            "moves": [{"n": 1, "category": "ability"}],
            "merges": [{"ns": [2, 3], "category": "person", "title": "Sara",
                        "text": "The user's sister, born 3 March."}],
            "renames": [{"n": 4, "title": "Sanad"}]}
    item = await brainbox.tidy(fake_call([plan]))
    assert item["status"] == "done" and item["counts"] == {"merged": 1, "moved": 1, "renamed": 1}
    now = memory.load()
    assert {f["title"] for f in now} >= {"Sara", "Sanad"} and len(now) == 3
    assert next(f for f in now if "Blender" in (f["title"] + f["text"]))["kind"] == "ability"
    brainbox.undo(item["id"])
    assert sorted((f["kind"], f["title"], f["text"]) for f in memory.load()) == \
        sorted((f["kind"], f["title"], f["text"]) for f in before)


def test_categories_add_rename_remove():
    cat, made = memory.add_category("Health")
    assert made and cat["id"] == "health" and cat["prompt"] == "names"
    assert memory.add_category("health") == ({**cat}, False) or memory.add_category("health")[1] is False
    assert memory.kind_of("Health") == "health" and memory.kind_of("my skills") == "ability"
    assert memory.kind_of("CV") == "work"
    memory.upsert({"kind": "health", "title": "Allergy", "text": "Penicillin."})
    assert "Health: Allergy." in memory.for_prompt()
    assert memory.edit_category("health", label="Health & sport", prompt="recall")["label"] == "Health & sport"
    assert "Health: Allergy." not in memory.for_prompt() and "Allergy" in memory.for_prompt()
    assert memory.edit_category("me", label="x") is None                     # built-ins stay
    assert memory.remove_category("health") == (True, 1)
    f = memory.load()[0]
    assert f["kind"] == "note" and f["text"] == "Allergy: Penicillin." and f["title"] == ""
    assert "Health" not in memory.summary()


def test_old_list_file_is_rewritten_with_categories():
    memory.FILE.write_text(json.dumps([{"text": "The user likes tea."}]), "utf-8")
    memory.add_category("Games")
    data = json.loads(memory.FILE.read_text("utf-8"))
    assert data["categories"][0]["label"] == "Games" and data["entries"][0]["text"] == "The user likes tea."


async def test_the_memory_tool_files_and_tidies(monkeypatch):
    b = brain.Brain(FakeHub())
    calls = fake_call([{"summary": "Filed your jobs.", "entries": [
        {"category": "work", "title": "Network engineer at STC", "text": "2019-2022."}]}])
    monkeypatch.setattr(brain.Brain, "organize_call", lambda self, s, u: calls(s, u))
    out = await b.call_tool("memory", {"do": "organize", "fact": "I worked at STC as a network engineer 2019-2022"})
    assert out.startswith("Got it")
    for _ in range(50):
        await asyncio.sleep(0.01)
        if brainbox.items()[0]["status"] == "done":
            break
    assert by_title("Network engineer at STC")["kind"] == "work"
    assert "Work & education (1)" in await b.call_tool("memory", {"do": "categories"})
    assert await b.call_tool("memory", {"do": "add_category", "title": "Cars"}) == "Made a new category: Cars."
    assert "Network engineer at STC" in await b.call_tool("memory", {"do": "recall", "fact": "work"})


async def test_organize_call_falls_back_to_the_local_model(monkeypatch):
    b = brain.Brain(FakeHub())

    async def local(self, system, user):
        return '{"entries": []}'
    async def no_claude(self, *a, **k):
        return None
    monkeypatch.setattr(brain.Brain, "_organize_local", local)
    monkeypatch.setattr(brain.Brain, "_claude_once", no_claude)
    assert (await b.organize_call("s", "u"))[1].endswith("(local)")            # Claude gave nothing: the local model
    brainbox.configure(lambda: {"memory": {"organizer": "local"}})
    try:
        assert (await b.organize_call("s", "u"))[0] == '{"entries": []}'
    finally:
        brainbox.configure(lambda: {})


async def test_admin_box_endpoints(monkeypatch):
    class Req:
        def __init__(self, body=None, raw=b""):
            self._b, self._r = body, raw

        async def json(self):
            return self._b

        async def body(self):
            return self._r

    started = []
    monkeypatch.setattr(routes_admin, "_box_start", lambda item_id: started.append(item_id))
    r = await routes_admin.admin_box_add(Req({"text": "My sister is Sara"}))
    assert r["ok"] and started == [r["item"]["id"]] and r["items"][0]["status"] == "waiting"
    bad = await routes_admin.admin_box_file(Req(raw=b"MZ"), name="x.exe")
    assert bad.status_code == 400
    ok = await routes_admin.admin_box_file(Req(raw=b"I love tea"), name="likes.txt")
    assert ok["item"]["name"] == "likes.txt" and len(started) == 2
    r = await routes_admin.admin_update_memory(Req({"category": {"label": "Games", "titled": True}}))
    assert r["category"]["id"] == "games" and any(k["id"] == "games" for k in r["kinds"])
    r = await routes_admin.admin_box_cmd(ok["item"]["id"], "remove")
    assert r["ok"] and [i["name"] for i in r["items"]] == ["My sister is Sara"]
    assert (await routes_admin.admin_update_memory(Req({"remove_category": "me"}))).status_code == 400


def test_recover_marks_stopped_drops():
    item = brainbox.add_text("x")
    brainbox._update(item["id"], status="working")
    brainbox.recover()
    assert brainbox.get(item["id"])["status"] == "failed" and "restarted" in brainbox.get(item["id"])["note"]


async def test_saving_a_skill_does_not_run_its_steps():
    b = brain.Brain(FakeHub())
    b._said = "save a skill called movie night: open Netflix"
    assert await b.call_tool("memory", {"do": "remember", "kind": "skill", "title": "Movie night",
                                        "fact": "1. Open Netflix"}) == "Saved to memory."
    assert (await b.call_tool("open_app", {"name": "Netflix"})).startswith("Not done")
    b._said = "do movie night"                                   # the next request may run it
    assert not (await b.call_tool("open_app", {"name": "Netflix"})).startswith("Not done")


async def test_a_long_remember_goes_to_the_box(monkeypatch):
    b = brain.Brain(FakeHub())
    started = []
    monkeypatch.setattr(brain.Brain, "organize_box", lambda self, item_id: started.append(item_id) or asyncio.sleep(0))
    out = await b.call_tool("memory", {"do": "remember", "kind": "work", "fact":
                                       "I worked at STC. Then at Aramco. I know Python and Docker."})
    assert out.startswith("Got it") and started and brainbox.items()[0]["status"] == "waiting"
    assert memory.load() == []
