"""The Box: drop anything into Jarvis's Brain (text, a CV, notes, PDF / Word / text files) and he files it himself.

Each drop is an item in sanad/brain_box/box.json, with its text in <id>.txt (and the original file as <id>.<ext>).
organize(): the text (in chunks) + the Brain's categories + what's already in them go to a model (Brain.organize_call:
Claude Sonnet, or the local model; settings.memory.organizer) that answers a JSON plan: new categories (only when
nothing fits) and entries (category, title, text; the same title as an existing entry = an update with the merged
text). apply_plan() writes it with memory.upsert and records exactly what it created and what each changed entry
was before, so undo() puts the Brain back. tidy(): the same for the whole Brain (move misfiled entries, merge
duplicates, fix titles), also undoable.

Never kept: passwords, card / bank / ID numbers, API keys (the prompt says so, and _secret() drops them anyway).
"""
import asyncio
import json
import logging
import re
import threading
import time
import zipfile
from pathlib import Path
from uuid import uuid4

import memory
from config import BRAIN_BOX_DIR

log = logging.getLogger("brainbox")

DIR = BRAIN_BOX_DIR
TYPES = {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".html", ".htm", ".xml", ".yaml", ".yml", ".pdf",
         ".docx"}
MAX_BYTES = 15 * 2 ** 20
MAX_TEXT = 120_000              # characters read from one drop
CHUNK = {"claude": 30_000, "local": 3_000}     # the local model reads a section at a time
MAX_ITEMS = 200
_lock = threading.RLock()
_busy = asyncio.Lock()
_get_settings = lambda: {}      # noqa: E731  (server.configure sets it)


def configure(get_settings) -> None:
    global _get_settings
    _get_settings = get_settings


def engine() -> str:
    """Who organizes: auto (Claude Sonnet, else the local model) | claude | local (stays on this PC)."""
    e = ((_get_settings() or {}).get("memory") or {}).get("organizer", "auto")
    return e if e in ("auto", "claude", "local") else "auto"


# ------------------------------------------------------------ the index
def _index() -> Path:
    return DIR / "box.json"


def items() -> list[dict]:
    with _lock:
        try:
            data = json.loads(_index().read_text(encoding="utf-8"))
            return [i for i in data if isinstance(i, dict) and i.get("id")] if isinstance(data, list) else []
        except Exception:
            return []


def _save(rows: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = _index().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows[:MAX_ITEMS], indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_index())


def get(item_id: str) -> dict | None:
    return next((i for i in items() if i["id"] == item_id), None)


def _update(item_id: str, **changes) -> dict | None:
    with _lock:
        rows = items()
        for i, row in enumerate(rows):
            if row["id"] == item_id:
                rows[i] = {**row, **changes}
                _save(rows)
                return rows[i]
    return None


def _new(name: str, kind: str, text: str, ext: str = "") -> dict:
    item = {"id": uuid4().hex[:12], "name": name[:120], "kind": kind, "ext": ext, "chars": len(text),
            "preview": " ".join(text.split())[:240], "added": time.time(), "status": "waiting", "note": "",
            "summary": "", "result": {"created": [], "before": [], "categories": []}, "counts": {}}
    DIR.mkdir(parents=True, exist_ok=True)
    if kind != "tidy":
        (DIR / f"{item['id']}.txt").write_text(text, encoding="utf-8")
    with _lock:
        _save([item] + items())
    return item


def text_of(item: dict) -> str:
    try:
        return (DIR / f"{item['id']}.txt").read_text(encoding="utf-8")
    except OSError:
        return ""


def add_text(text: str, name: str = "") -> dict:
    text = (text or "").replace("\r\n", "\n").strip()[:MAX_TEXT]
    if not text:
        raise ValueError("Nothing to put in the Box.")
    name = name.strip() or " ".join(text.split()[:7])[:60] + ("…" if len(text.split()) > 7 else "")
    return _new(name, "text", text)


def add_file(name: str, data: bytes) -> dict:
    name = Path(str(name or "file")).name[:120]
    ext = Path(name).suffix.lower()
    if ext not in TYPES:
        raise ValueError(f"I can read text, Markdown, CSV, JSON, HTML, PDF and Word (.docx) files, not {ext or 'this'}.")
    if len(data) > MAX_BYTES:
        raise ValueError("That file is too big for the Box (15 MB at most).")
    text = extract(data, ext)[:MAX_TEXT].strip()
    if not text:
        raise ValueError(f"I couldn't find any text in {name}" + (" (a scanned PDF has none)." if ext == ".pdf" else "."))
    item = _new(name, "file", text, ext)
    (DIR / f"{item['id']}{ext}").write_bytes(data)
    return item


def extract(data: bytes, ext: str) -> str:
    """The plain text of a dropped file."""
    if ext == ".pdf":
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((p.extract_text() or "").strip() for p in reader.pages[:60])
    if ext == ".docx":
        import io
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab/>", "\t", xml)
        xml = re.sub(r"<w:br/>", "\n", xml)
        return _unescape(re.sub(r"<[^>]+>", "", xml))
    text = data.decode("utf-8-sig", "replace")
    if ext in (".html", ".htm", ".xml"):
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", text)
        text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", text)
        text = _unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\n{3,}", "\n\n", text)


def _unescape(s: str) -> str:
    import html
    return html.unescape(s)


def remove(item_id: str) -> bool:
    """Take a drop out of the Box (its files go; what it put in the Brain stays)."""
    with _lock:
        rows = items()
        left = [i for i in rows if i["id"] != item_id]
        if len(left) == len(rows):
            return False
        _save(left)
    for p in DIR.glob(f"{item_id}.*"):
        try:
            p.unlink()
        except OSError:
            pass
    return True


# ------------------------------------------------------------ the prompt and the plan
_SECRET = re.compile(r"password|passcode|\bpin\b|iban|swift|cvv|card number|national id|iqama|passport (?:no|number)|"
                     r"gsk_|sk-ant-|ghp_|github_pat_|-----BEGIN|\b(?:\d[ -]?){13,19}\b", re.I)


def _secret(s: str) -> bool:
    return bool(_SECRET.search(s or ""))


def _cats_text(cats: list[dict]) -> str:
    return "\n".join(f'- {c["id"]} ("{c["label"]}", {"titled" if c["titled"] else "one fact per entry"}): '
                     f'{c["help"] or "the user’s own category"}' for c in cats)


def _known_text(facts: list[dict], cats: list[dict], limit: int = 7000) -> str:
    rows, used = [], 0
    for c in cats:
        mine = [f for f in facts if f["kind"] == c["id"]]
        if not mine:
            continue
        line = f'{c["id"]}: ' + " | ".join(f["title"] or " ".join(f["text"].split()[:9]) for f in mine)
        if used + len(line) > limit:
            line = line[:max(0, limit - used)] + "…"
        rows.append(line)
        used += len(line)
        if used >= limit:
            break
    return "\n".join(rows) or "(the Brain is empty)"


ORGANIZE_RULES = """You are the librarian of Jarvis's Brain: what Jarvis (a desk assistant) knows about the user. The user dropped something into the Box. Read it and file everything worth remembering about the user into the Brain's categories.

Rules:
- Use the existing categories. Create a new category only when several things clearly belong together and no category fits (at most 3 new ones; a short plural name like "Health", "Games", "Cars").
- In a titled category every entry has a short title (the skill, the job, the project, the person's name) and a text with the details. In a "one fact per entry" category give only text: one sentence that starts with "The user ..." (or a rule for Jarvis in "rule").
- Write in English, in the third person ("The user ..."). Translate Arabic. Keep names, dates, numbers, places exactly. Never invent or guess anything that isn't in the input (no dates or numbers of your own), and never comment on where a fact came from ("listed in the CV", "per the document"): if there are no details, a short text is fine ("Uses it at work."). Never rate a skill ("expert", "proficient") unless the input does.
- One thing per entry: each job, degree, certificate, skill, project or person separately. Keep texts short (under 400 characters) but complete.
- If an entry with the same meaning is already in the Brain (listed below), use exactly its category and title and write the full merged text (old facts + new ones).
- "skill" (Taught skills) is ONLY for step lists the user wants Jarvis to do on request. The user's own abilities (Python, Photoshop, English…) go to "ability"; jobs, studies and certificates to "work".
- A CV / résumé: name, job title, city, languages and contact go to "me"; each skill to "ability"; each job, degree, course and certificate to "work"; projects to "project"; hobbies to "preference".
- NEVER store passwords, PINs, bank or card numbers, IBANs, national ID / passport numbers or API keys: skip them.
- Skip what isn't about the user (boilerplate, page numbers, generic text).

Answer with ONE JSON object and nothing else:
{"summary": "one short friendly sentence for the user about what you filed",
 "new_categories": [{"label": "Health", "titled": true, "help": "what goes in it"}],
 "entries": [{"category": "<category id, or the label of a new category>", "title": "<short title, or empty>", "text": "..."}]}"""


def build_prompt(text: str, name: str = "", part: str = "") -> tuple[str, str]:
    cats = memory.categories()
    system = (ORGANIZE_RULES + "\n\nCategories (id, name, kind, what goes in it):\n" + _cats_text(cats)
              + "\n\nAlready in the Brain (category: titles):\n" + _known_text(memory.load(), cats))
    user = f"The drop{(' ' + repr(name)) if name else ''}{(' (' + part + ')') if part else ''}:\n\n{text}"
    return system, user


def _json(reply: str) -> dict:
    s = (reply or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    a = s.find("{")
    if a < 0:
        raise ValueError("no JSON in the answer")
    try:                       # the first whole object (Claude once sent the JSON and then more text after it)
        return json.JSONDecoder().raw_decode(s[a:])[0]
    except ValueError:
        b = s.rfind("}")
        if b <= a:
            raise ValueError("no JSON in the answer")
        return json.loads(s[a:b + 1])


def parse_plan(reply: str) -> dict:
    """The model's JSON, checked: {summary, new_categories, entries}. Raises ValueError when there's nothing usable."""
    data = _json(reply)
    if not isinstance(data, dict):
        raise ValueError("the answer isn't a JSON object")
    cats = []
    for c in (data.get("new_categories") or [])[:3]:
        if isinstance(c, dict) and str(c.get("label") or "").strip():
            cats.append({"label": str(c["label"]).strip()[:40], "titled": c.get("titled") is not False,
                         "help": str(c.get("help") or "")[:200]})
    entries = []
    for e in (data.get("entries") or [])[:120]:
        if not isinstance(e, dict):
            continue
        title, text = str(e.get("title") or "").strip(), str(e.get("text") or "").strip()
        if (title or text) and not _secret(title + " " + text):
            entries.append({"category": str(e.get("category") or "note").strip(), "title": title, "text": text})
    return {"summary": str(data.get("summary") or "").strip()[:300], "new_categories": cats, "entries": entries}


def apply_plan(plan: dict, source: str) -> dict:
    """Write a plan into the Brain. Returns {created, before, categories, counts} for undo and the Box list."""
    made_cats = []
    for c in plan.get("new_categories") or []:
        cat, created = memory.add_category(c["label"], titled=c["titled"], help=c["help"])
        if cat and created:
            made_cats.append(cat["id"])
    cats = {c["id"]: c for c in memory.categories()}
    created, before, counts = [], [], {}
    for e in plan.get("entries") or []:
        kind = memory.kind_of(e["category"], cats) or "note"
        entry = {"kind": kind, "title": e["title"], "text": e["text"], "source": source}
        if cats[kind]["titled"] and not entry["title"]:
            entry["title"] = " ".join(e["text"].split()[:5])[:80]
        if not cats[kind]["titled"]:
            entry["text"] = memory.third_person(e["text"]) if kind != "rule" else e["text"]
        old = memory.find_same(entry)
        if old and old["text"] == memory._clean(entry["text"], memory.LONG_CHARS) and \
                old["title"].lower() == entry["title"].lower():
            continue                                    # already known as it is
        if old:
            entry["id"] = old["id"]
            before.append(old)
        _, new = memory.upsert(entry)
        if not new:
            continue
        if not old:
            created.append(new["id"])
        label = cats[kind]["label"]
        counts[label] = counts.get(label, 0) + 1
    return {"created": created, "before": before, "categories": made_cats, "counts": counts}


def _merge_results(a: dict, b: dict) -> dict:
    counts = dict(a.get("counts") or {})
    for k, v in (b.get("counts") or {}).items():
        counts[k] = counts.get(k, 0) + v
    seen = {e["id"] for e in a.get("before") or []}
    return {"created": (a.get("created") or []) + b["created"],
            "before": (a.get("before") or []) + [e for e in b["before"] if e["id"] not in seen],
            "categories": (a.get("categories") or []) + b["categories"], "counts": counts}


def _is_heading(line: str) -> bool:
    """'SKILLS AND ABILITIES', '## Experience', 'Education:' - where a new section starts."""
    s = line.strip()
    return bool(s) and len(s) <= 60 and (s.startswith("#") or (s.upper() == s and s.lower() != s)   # (Arabic has no case)
                                         or (s.endswith(":") and len(s.split()) <= 4))


def _chunks(text: str, size: int) -> list[str]:
    """Pieces of at most `size` characters, cut between lines (never inside one unless a line is longer than
    `size`), and before a section heading once the piece is 40 % full: a small model reads one section at a time."""
    units = []
    for line in text.split("\n"):
        while len(line) > size:                     # one huge line: cut at a sentence end if there is one
            cut = line.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            units.append(line[:cut])
            line = line[cut:].lstrip()
        units.append(line)
    out, cur = [], ""
    for line in units:
        full = len(cur) + len(line) + 1 > size
        if cur.strip() and (full or (_is_heading(line) and len(cur) > size * 0.4)):
            out.append(cur.strip())
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur.strip())
    return out or [""]


# ------------------------------------------------------------ the local model (2026-12-04)
# A 4B model loses facts in a long prompt: it gets a short prompt with one worked example, a piece of ~3k characters
# (one or two sections), a JSON schema (LM Studio constrains the answer: always valid JSON, only real category ids),
# and a second look at the lines whose words aren't in the Brain after the first one. Bench (sanad/.jarvis/bench,
# the user's real CV + a mixed note): see HANDOFF.
LOCAL_RULES = """You file facts about the user into Jarvis's Brain (Jarvis is the user's desk assistant). Read the text and output EVERY fact about the user as its own entry. Missing a fact is worse than a short entry.

Categories (id: what goes in it):
{cats}

How to write entries:
- Titled categories ({titled}): "title" = a short name (the job with place and years, the skill or tool, the project, the person's name); "text" = the details from the input.
- Other categories ({untitled}): "title" is empty and "text" is ONE short sentence that starts with "The user" (a rule is an order for Jarvis, like "Answer the user in Arabic.").
- One thing per entry: every job, degree, course, certificate, skill, tool, language, project, person and hobby separately. A list like "Blender, Photoshop, Unity" is 3 entries.
- Name, job title, city, phone, email, spoken languages and profile links (LinkedIn, ArtStation, GitHub, a website) go to "me", one entry each.
- Jobs, degrees, courses, trainings, programs and certificates go to "work". Skills, tools and software go to "ability".
- What the user tells Jarvis to do or how to answer ("always ...", "never ...", "answer short") goes to "rule".
- Something the user BUILDS or works on (an app, an add-on, a website, a game they make) goes to "project" (title = its name). Games the user PLAYS go to "preference".
- Likes, hobbies, habits, food, car go to "preference". A family member or friend with a name goes to "person" (title = the name).
- Translate Arabic to English. Copy names, dates and numbers exactly. Never add anything that isn't in the text. Never rate a skill unless the text does.
- Skip passwords, PINs, bank, IBAN and card numbers, ID numbers and API keys.

Example. Input:
"Lina Haddad - interior designer, Amman. lina@example.com. Tools: SketchUp, AutoCAD. 2019-2022 designer at Studio Nour. Building an app called Roomly. My son Adam. I love hiking. Always answer me in French."
Output:
{{"summary": "Filed Lina's details, 2 tools, a job, a project, her son, a hobby and a rule.", "entries": [
{{"category": "me", "title": "", "text": "The user's name is Lina Haddad."}},
{{"category": "me", "title": "", "text": "The user is an interior designer."}},
{{"category": "me", "title": "", "text": "The user lives in Amman."}},
{{"category": "me", "title": "", "text": "The user's email is lina@example.com."}},
{{"category": "ability", "title": "SketchUp", "text": "Uses SketchUp."}},
{{"category": "ability", "title": "AutoCAD", "text": "Uses AutoCAD."}},
{{"category": "work", "title": "Designer at Studio Nour (2019-2022)", "text": "Worked as a designer at Studio Nour from 2019 to 2022."}},
{{"category": "project", "title": "Roomly", "text": "An app the user is building."}},
{{"category": "person", "title": "Adam", "text": "The user's son."}},
{{"category": "preference", "title": "", "text": "The user loves hiking."}},
{{"category": "rule", "title": "", "text": "Answer the user in French."}}]}}
(The example is about someone else: file only what is in the user's text.)"""

_STOP = set("the and for with from that this have has was were are you your our their they them his her its into "
            "about also more most very what when where which who will would can could should all any each other "
            "than then there here just not but out over under onto per via using used use etc".split())


def _words(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9](?:[a-z0-9+#&/.-]*[a-z0-9+#])?", (text or "").lower())   # "tea." → "tea"
    return {w for w in words if len(w) >= 3 and w not in _STOP}


def _has_steps(text: str) -> bool:
    """A step list the user teaches Jarvis ('1. open Discord 2. …'): the only thing for Taught skills."""
    return len(re.findall(r"(?im)^\s*(?:\d+[.)]|step\s*\d)", text or "")) >= 2


def _local_cats(source: str) -> list[dict]:
    """Categories offered to the local model: Taught skills only when the drop has steps (else it put courses
    there: Skillshare, McKinsey, Tuwaiq…)."""
    return [c for c in memory.categories() if c["id"] != "skill" or _has_steps(source)]


_COURSE = re.compile(r"\b(course|program|programme|class|classes|certificat\w*|masterclass|specialization|training|"
                     r"degree|diploma|bootcamp|cpds?|academy|university|school|19\d\d|20\d\d)\b", re.I)
_PROFILE = re.compile(r"\b(linkedin|github|artstation|behance|dribbble|twitter|instagram|tiktok|youtube|website|"
                      r"portfolio)\b|https?://|www\.|\w+\.(?:com|net|org|io|dev|me|sa)\b", re.I)
_RULE = re.compile(r"\b(answers?|repl(y|ies)|respon(d|ses?)|talks?|talking|speak(s|ing)? to)\b.{0,40}"
                   r"\b(short|shorter|long|brief|sentences?|words|always|never|only|max\w*)\b|"
                   r"\b(always|never)\b.{0,30}\b(answer|reply|respond|call|tell|remind)\b", re.I)
_LINK = re.compile(r"https?://|www\.|\b\w+\.(?:com|net|org|io|dev|me|sa)\b", re.I)
_ABOUT = re.compile(r"\b(speaks?|fluent|native|bilingual|proficien\w*|mother tongue|e-?mail|phone( number)?|"
                    r"portfolio|profile)\b|@\w", re.I)
_ORG = re.compile(r"\b(university|college|school|academy|institute|club|company|co\.|corp\w*|ltd|inc|center|centre|"
                  r"foundation|ministry|hospital|bank|volunteer\w*|program\w*)\b", re.I)
_JUNK = re.compile(r"\b(uploaded|file named|the drop|part \d+ of \d+|the document|the input|the text)\b", re.I)


def plan_schema(cats: list[dict]) -> dict:
    """The JSON the local model must answer (LM Studio's response_format): category ids only."""
    return {"type": "object", "properties": {
        "summary": {"type": "string"},
        "entries": {"type": "array", "maxItems": 60, "items": {"type": "object", "properties": {
            "category": {"type": "string", "enum": [c["id"] for c in cats]},
            "title": {"type": "string"}, "text": {"type": "string"}},
            "required": ["category", "title", "text"]}}},
        "required": ["summary", "entries"]}


def build_local_prompt(text: str, name: str = "", part: str = "", filed: list[dict] | None = None) -> tuple[str, str]:
    """`name` isn't shown to the local model (it filed "The user uploaded a file named CV.docx")."""
    cats = _local_cats(text)
    system = LOCAL_RULES.format(
        cats="\n".join(f'- {c["id"]}: {c["label"]}' + (f' ({c["help"]})' if c["help"] else "") for c in cats),
        titled=", ".join(c["id"] for c in cats if c["titled"]),
        untitled=", ".join(c["id"] for c in cats if not c["titled"]))
    known = _known_text(memory.load(), cats, limit=2500)
    if known != "(the Brain is empty)":
        system += ("\n\nAlready in the Brain (category: titles). For one of these, use exactly the same category and "
                   "title, and write the full text with the new details:\n" + known)
    if filed:
        user = ("These lines of the drop were NOT filed yet. File every fact about the user in them (answer "
                "\"entries\": [] if there is none):\n\n" + text)
    else:
        user = f"The user's text{(' (' + part + ')') if part else ''}:\n\n{text}"
    return system, user


def missed_lines(text: str, facts: list[dict]) -> list[str]:
    """Lines with facts that left no trace in the Brain: most of their words appear in no entry (Arabic lines:
    when no entry was written since). Headings, short lines and secrets don't count."""
    known = set()
    for f in facts:
        known |= _words(f["title"] + " " + f["text"])
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if len(s) < 12 or _is_heading(s) or _secret(s):
            continue
        if re.search(r"[؀-ۿ]{2,}", s) and not re.search(r"[A-Za-z]{3,}", s):
            out.append(s)                         # Arabic: can't compare words with the English entries; ask again
            continue
        w = _words(s)
        if len(w) >= 2 and len(w & known) / len(w) < 0.4:
            out.append(s)
        elif _unlisted(s, facts):
            out.append(s)
    return out


_LIST_HEAD = re.compile(r"\b(skills?|tools?|software|programs?|languages?|technolog\w*|stack|hobbies|interests)\b", re.I)


def _unlisted(line: str, facts: list[dict]) -> bool:
    """A list line ("Software & Tools: Blender, Photoshop, Unity") whose items have no entry of their own: the words
    can be in a job's text (taught Blender) while the skill itself was never filed."""
    head, _, rest = line.rpartition(":")
    if head and not _LIST_HEAD.search(head):
        return False
    items = [x.strip(" .") for x in re.split(r",|;|\band\b|\s&\s", rest or line)]
    items = [x for x in items if x and len(x.split()) <= 4]
    if len(items) < 3:
        return False
    titles = [f["title"].lower() for f in facts if f["title"]]
    loose = " ".join(f["text"].lower() for f in facts if not f["title"])
    gone = [x for x in items if not any(x.lower() in t or (t and t in x.lower()) for t in titles)
            and x.lower() not in loose]
    return len(gone) >= 2


def _same_fact(a: str, b: str, enough: float = 0.6) -> bool:
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= enough


def local_clean(plan: dict, facts: list[dict], second: bool = False) -> dict:
    """What a small model gets wrong, fixed in code (seen on the user's CV, 2026-12-04):
    - a course or a tool in Taught skills (no steps) → Work & education / My skills;
    - a LinkedIn / ArtStation "person", or a language / email / profile line in Likes or Notes → About me;
    - remarks about the drop itself ("The user uploaded a file named …") → dropped;
    - several facts lumped into one untitled entry → one entry per sentence;
    - an untitled fact the Brain already has in other words → dropped;
    - second=True (the second look): what repeats an entry of any category in other words (a job under a new title,
      a job's text as a Likes line) → dropped. Skills stay (the second look is there to catch them)."""
    cats = {c["id"]: c for c in memory.categories()}
    have = [(f["kind"], f["text"]) for f in facts]
    entries = []
    for e in plan["entries"]:
        kind = memory.kind_of(e["category"], cats) or "note"
        both = e["title"] + " " + e["text"]
        if _JUNK.search(both) and not cats[kind]["titled"]:
            continue
        if kind == "skill" and not _has_steps(e["text"]):
            kind = "work" if _COURSE.search(both) else "ability"
        elif kind == "ability" and (re.search(r"\b(19|20)\d\d\b", e["title"])
                                    or (_COURSE.search(e["title"]) and re.search(r"\s[–-]\s|\bat\b|,", e["title"]))):
            kind = "work"                         # "Blender Specialization – Skillshare (2023)" is a course
        elif kind == "person" and re.match(r"(?i)\s*(my |the |his |her )?(friends?|family|team|parents|kids|children|"
                                           r"colleagues|coworkers|people)\b", e["title"]):
            kind, e = "preference", {**e, "title": ""}       # "Friends" isn't one person
        elif kind == "person" and _ORG.search(e["title"]):
            kind = "work"                         # "the university" (volunteering) isn't a person
        elif kind == "person" and _PROFILE.search(e["title"]):
            kind, e = "me", {**e, "title": "", "text": f"The user's {e['title']}: {e['text']}".rstrip(": ")}
        elif kind in ("preference", "note") and _RULE.search(e["text"]):
            kind = "rule"                         # how Jarvis should answer: a rule rides in every prompt
        elif kind in ("preference", "note") and (_ABOUT.search(e["text"]) or _LINK.search(e["text"])):
            kind = "me"
        e = {**e, "category": kind}
        if cats[kind]["titled"]:
            if not e["title"]:
                e["title"] = " ".join(e["text"].split()[:6])[:80]
            known_title = any(f["title"].lower() == e["title"].lower() for f in facts if f["title"])
            if second and kind != "ability" and not known_title and \
                    any(_same_fact(e["text"], f["text"], 0.7) for f in facts if f["title"]):
                continue                          # the second look re-filed a job under another title
            entries.append(e)
            continue
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", e["text"]) if len(p.strip()) > 12]
        for p in parts or [e["text"]]:
            if any((k == kind or second) and _same_fact(p, t) for k, t in have):
                continue
            have.append((kind, p))
            entries.append({**e, "title": "", "text": p})
    return {**plan, "entries": entries}


async def _file_local(part: str, item: dict, tag: str, call) -> tuple[dict, str, str]:
    """One piece with the local model: a first read, then a second look at the lines it missed."""
    system, user = build_local_prompt(part, item["name"], tag)
    reply, used = await call(system, user, schema=plan_schema(_local_cats(part)))
    if reply is None:
        raise RuntimeError("the local model couldn't read it right now (is Bionic running?)")
    plan = local_clean(parse_plan(reply), memory.load())
    result = await asyncio.to_thread(apply_plan, plan, item["id"])
    missed = missed_lines(part, memory.load())
    if missed:
        log.info("box: second look at %d line(s) of %s", len(missed), item["name"])
        system, user = build_local_prompt("\n".join(missed), item["name"], tag, filed=memory.load())
        reply2, _ = await call(system, user, schema=plan_schema(_local_cats("\n".join(missed))))
        if reply2:
            try:
                plan2 = local_clean(parse_plan(reply2), memory.load(), second=True)
                result = _merge_results(result, await asyncio.to_thread(apply_plan, plan2, item["id"]))
            except ValueError as e:
                log.info("box: second look gave nothing usable (%s)", e)
    return result, plan["summary"], used


def _count_text(counts: dict) -> str:
    n = sum(counts.values())
    if not n:
        return "nothing new"
    parts = ", ".join(f"{v} in {k}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
    return f"{n} thing{'s' if n != 1 else ''} ({parts})"


async def organize(item_id: str, call) -> dict | None:
    """File one drop. call(system, user, size_hint) -> (reply or None, engine used). Returns the updated item."""
    async with _busy:
        item = get(item_id)
        if not item or item["kind"] in ("tidy", "github"):     # GitHub syncs are filed by connections.py
            return item
        if item["status"] == "done" and (item.get("result") or {}).get("created"):
            return item                                  # filed already (Undo first to file it again)
        text = text_of(item)
        if not text:
            return _update(item_id, status="failed", note="Its text is gone.")
        _update(item_id, status="working", note="", started=time.time())
        result = {"created": [], "before": [], "categories": [], "counts": {}}
        summaries, used = [], ""
        local = engine() == "local"
        parts = _chunks(text, CHUNK["local"] if local else CHUNK["claude"])
        try:
            for n, part in enumerate(parts, 1):
                tag = f"part {n} of {len(parts)}" if len(parts) > 1 else ""
                if local:
                    res, summary, used = await _file_local(part, item, tag, call)
                    result = _merge_results(result, res)
                    if summary:
                        summaries.append(summary)
                    _update(item_id, result=result, counts=result["counts"],
                            note=f"Part {n} of {len(parts)} done" if len(parts) > 1 else "")
                    continue
                system, user = build_prompt(part, item["name"], tag)
                reply, used = await call(system, user)
                if reply is None:
                    raise RuntimeError("no model could read it right now (Claude's limit, or the local model is off)")
                plan = parse_plan(reply)
                result = _merge_results(result, await asyncio.to_thread(apply_plan, plan, item_id))
                if plan["summary"]:
                    summaries.append(plan["summary"])
                _update(item_id, result=result, counts=result["counts"],
                        note=f"Part {n} of {len(parts)} done" if len(parts) > 1 else "")
        except Exception as e:
            log.warning("box: couldn't organize %s: %s", item["name"], e)
            return _update(item_id, status="failed", result=result, counts=result["counts"], engine=used,
                           note=f"Couldn't sort it: {e}" + (" (what was filed before that stays; Undo removes it)"
                                                           if result["created"] or result["before"] else ""))
        summary = " ".join(summaries)[:400] or f"Filed {_count_text(result['counts'])}."
        log.info("box: %s -> %s", item["name"], _count_text(result["counts"]))
        return _update(item_id, status="done", summary=summary, result=result, counts=result["counts"],
                       engine=used, note="", done=time.time())


def undo(item_id: str) -> str:
    """Put the Brain back the way it was before this drop (or tidy-up) was filed."""
    item = get(item_id)
    if not item:
        return "That's not in the Box any more."
    res = item.get("result") or {}
    if item["status"] == "undone" or not (res.get("created") or res.get("before") or res.get("categories")):
        return "There's nothing to undo."
    for fid in res.get("created") or []:
        memory.forget_id(fid)
    for old in res.get("before") or []:
        memory.upsert(old)
    left = {f["kind"] for f in memory.load()}
    for cid in res.get("categories") or []:
        if cid not in left:
            memory.remove_category(cid)
    _update(item_id, status="undone", result={"created": [], "before": [], "categories": []}, counts={})
    n = len(res.get("created") or []) + len(res.get("before") or [])
    return f"Undone: {n} change{'s' if n != 1 else ''} taken back."


def details(item_id: str) -> dict | None:
    """What a drop did: the entries it added (as they are now) and the ones it changed (before / now)."""
    item = get(item_id)
    if not item:
        return None
    now = {f["id"]: f for f in memory.load()}
    labels = {c["id"]: c["label"] for c in memory.categories()}
    res = item.get("result") or {}
    tag = lambda f: {**f, "category": labels.get(f["kind"], f["kind"])}  # noqa: E731
    return {"item": item,
            "added": [tag(now[i]) for i in res.get("created") or [] if i in now],
            "changed": [{"before": tag(b), "now": tag(now[b["id"]]) if b["id"] in now else None}
                        for b in res.get("before") or []],
            "text": text_of(item)[:20000]}


# ------------------------------------------------------------ tidy up the whole Brain
TIDY_RULES = """You are the librarian of Jarvis's Brain (what Jarvis knows about the user). Tidy it up:
- move entries that are in the wrong category (the user's own abilities belong in "ability", jobs / studies / certificates in "work", step lists for Jarvis in "skill"),
- merge entries that say the same thing (give the merged title and full text; keep every fact),
- give titled entries a short clear title,
- create a new category only when several entries clearly belong together and no category fits (at most 3).
Change only what really needs it. Never invent facts. Write in English, third person.

Answer with ONE JSON object and nothing else (n = the entry numbers below):
{"summary": "one short sentence about what you changed",
 "new_categories": [{"label": "...", "titled": true, "help": "..."}],
 "moves": [{"n": 4, "category": "<id or new category label>"}],
 "merges": [{"ns": [2, 9], "category": "<id>", "title": "...", "text": "..."}],
 "renames": [{"n": 7, "title": "..."}]}"""


def build_tidy_prompt(facts: list[dict]) -> tuple[str, str]:
    cats = memory.categories()
    rows = [f'[{n}] {f["kind"]} | {f["title"]} | {" ".join(f["text"].split())[:180]}' for n, f in enumerate(facts, 1)]
    return (TIDY_RULES + "\n\nCategories:\n" + _cats_text(cats)), "The Brain's entries:\n" + "\n".join(rows)


def _tidy_merge_ok(group: list[dict]) -> bool:
    """Careful mode: only real duplicates (one category, and the same name or the same facts)."""
    if len({f["kind"] for f in group}) > 1 or any(f.get("source") == "github" for f in group):
        return False
    first = group[0]
    for f in group[1:]:
        a, b = first["title"].lower().strip(), f["title"].lower().strip()
        if a or b:                                # named entries: only the same name (not JavaScript + TypeScript)
            if not (a and b and (a in b or b in a)):
                return False
        elif not _same_fact(first["text"], f["text"], 0.7):
            return False
    return True


def _tidy_move_ok(f: dict, kind: str, cats: dict) -> bool:
    """Careful mode: projects and GitHub entries stay, Taught skills only for steps, and an untitled fact can't
    become a titled entry without a title."""
    if f["kind"] == "project" or f.get("source") == "github":
        return False
    if kind == "skill" and not _has_steps(f["text"]):
        return False
    if cats[f["kind"]]["titled"] and not cats[kind]["titled"] and kind not in ("me", "rule"):
        return False                              # it made the languages Arabic and English "likes"
    return not (cats[kind]["titled"] and not f["title"])


def apply_tidy(plan: dict, facts: list[dict], source: str, careful: bool = False) -> dict:
    """careful=True (the local model answered, 2026-12-04: on a copy of the user's Brain it moved every project into
    a new "tools" category and lumped six languages into one entry): no new categories, only real duplicates are
    merged, and moves pass _tidy_move_ok."""
    made_cats = []
    for c in ([] if careful else (plan.get("new_categories") or [])[:3]):
        if isinstance(c, dict) and str(c.get("label") or "").strip():
            cat, created = memory.add_category(str(c["label"]), titled=c.get("titled") is not False,
                                               help=str(c.get("help") or ""))
            if cat and created:
                made_cats.append(cat["id"])
    cats = {c["id"]: c for c in memory.categories()}
    byn = {n: f for n, f in enumerate(facts, 1)}
    created, before, done, counts = [], [], set(), {}

    def keep_before(f):
        if f["id"] not in {b["id"] for b in before}:
            before.append(f)

    def bump(what):
        counts[what] = counts.get(what, 0) + 1

    for m in plan.get("merges") or []:
        group = [byn[n] for n in (m.get("ns") or []) if isinstance(n, int) and n in byn and n not in done]
        if len(group) < 2 or (careful and not _tidy_merge_ok(group)):
            continue
        kind = memory.kind_of(m.get("category"), cats) or group[0]["kind"]
        if careful:
            kind = group[0]["kind"]
        text = str(m.get("text") or "").strip()
        if not text or _secret(text):
            continue
        for f in group:
            keep_before(f)
            memory.forget_id(f["id"])
        done.update(n for n in m["ns"] if n in byn)
        _, new = memory.upsert({"kind": kind, "title": str(m.get("title") or ""), "text": text, "source": source})
        if new:
            created.append(new["id"])
            bump("merged")
    for mv in plan.get("moves") or []:
        n = mv.get("n")
        if not isinstance(n, int) or n not in byn or n in done:
            continue
        kind = memory.kind_of(mv.get("category"), cats)
        f = byn[n]
        if not kind or kind == f["kind"] or (careful and not _tidy_move_ok(f, kind, cats)):
            continue
        clash = memory.find_same({**f, "kind": kind})
        if clash and clash["id"] != f["id"]:
            keep_before(clash)
        keep_before(f)
        memory.upsert({**f, "kind": kind})
        done.add(n)
        bump("moved")
    for rn in plan.get("renames") or []:
        n, title = rn.get("n"), str(rn.get("title") or "").strip()
        if not isinstance(n, int) or n not in byn or n in done or not title:
            continue
        f = byn[n]
        if not cats.get(f["kind"], {}).get("titled") or title == f["title"]:
            continue
        if careful and (f.get("source") == "github" or f["kind"] == "project"     # a project keeps its folder /
                        or not (_words(title) & _words(f["title"]))):             # repo name (GitHub sync matches it)
            continue                              # careful: a clearer name for the same thing, not a new name
        keep_before(f)
        memory.upsert({**f, "title": title})
        bump("renamed")
    return {"created": created, "before": before, "categories": made_cats, "counts": counts}


async def tidy(call) -> dict:
    """Tidy the whole Brain (one model call); recorded in the Box as "Tidy up" with Undo."""
    async with _busy:
        facts = memory.load()
        item = _new("Tidy up the Brain", "tidy", "")
        if len(facts) < 2:
            return _update(item["id"], status="done", summary="The Brain is too small to need tidying.")
        _update(item["id"], status="working", started=time.time())
        system, user = build_tidy_prompt(facts[-300:])
        try:
            reply, used = await call(system, user)
            if reply is None:
                raise RuntimeError("no model could do it right now")
            plan = _json(reply)
            careful = "local" in (used or "").lower() or engine() == "local"
            res = await asyncio.to_thread(apply_tidy, plan, facts[-300:], item["id"], careful)
        except Exception as e:
            log.warning("box: tidy failed: %s", e)
            return _update(item["id"], status="failed", note=f"Couldn't tidy up: {e}")
        n = sum(res["counts"].values())
        summary = str(plan.get("summary") or "").strip()[:300] if n else "Everything was already in order."
        if careful and n:                          # the model's own summary may describe changes that were refused
            c = res["counts"]
            summary = "Tidied carefully: " + ", ".join(
                f"{v} {k}" for k, v in (("merged", c.get("merged")), ("moved", c.get("moved")),
                                        ("renamed", c.get("renamed"))) if v) + "."
        return _update(item["id"], status="done", summary=summary or f"{n} changes.", result=res,
                       counts=res["counts"], engine=used, done=time.time())


def recover() -> None:
    """At hub start: a drop that was being filed when the hub stopped is marked so (Organize again / Undo)."""
    with _lock:
        rows = items()
        stuck = [r for r in rows if r.get("status") == "working"]
        for r in stuck:
            r["status"], r["note"] = "failed", "Stopped: the hub restarted while filing it. Organize it again."
        if stuck:
            _save(rows)


def busy() -> bool:
    return _busy.locked() or any(i["status"] == "working" for i in items())
