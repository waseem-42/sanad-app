"""Me: everything Sanad knows about the user, in one folder any AI can read (2026-12-08, user: "I want the galaxy to
be me ... everything he knows about me ... make it simple for any AI to read it ... without taking any credits or
token").

sanad/data/me/ (gitignored), written in the user's own "Folder structure" format (their template: an AI-rules header,
then numbered sections), so every agent already knows how to use it:
  Folder structure.md  the user's facts, one "- " line each, under sections 1-7. This IS Jarvis's memory:
                       "remember that ..." adds a line, "forget ..." removes one, the user may edit it by hand
                       (a "## " heading they add becomes a category). Section 8 "Where everything is" is rewritten
                       by the scan.
  projects.md          every project folder in config.PROJECTS_DIR, one line each (rebuilt by scan())
  skills.md            every AI skill (SKILL.md) in every profile and project (aiskills.scan, rebuilt by scan())
  github.md            your GitHub repos, only while your account is connected (github_account.py, 2026-12-09)
An entry is "- text" or "- **Title**: text"; lines indented under it continue it (a taught skill's steps).

The scan reads files only (names, Folder structure.md, README, .git/config): no AI, no network, so it's free. It
runs at hub start, every SCAN_EVERY and on "Scan again" / "rescan my projects".
Backups: a copy of Folder structure.md before every change (BACKUP_DIR, newest MAX_BACKUPS); "restore your brain".
The /admin Brain galaxy (web/admin/18-brain.js) draws galaxy(): these + conversations + reminders, tasks, commands.
Page design after Mila's brain page (github.com/Faris372/Mila, CC BY-NC 4.0, FatihMakes); no Mila code copied.
"""
import difflib
import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("me")

DIR = config.ME_DIR
BACKUP_DIR = config.ME_BACKUP_DIR
PROJECTS_DIR = config.PROJECTS_DIR
MAIN = "Folder structure.md"
MAX_BACKUPS = 40
MAX_ENTRIES = 800              # a runaway guard
ENTRY_CHARS = 1500
PROMPT_CHARS = 1800            # what rides in every system prompt (the local model has 16k tokens)
HINT_CHARS = 700               # what rides with one question (relevant_hint)
SCAN_EVERY = 6 * 3600
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".cache", ".next", "target",
             "$recycle.bin", ".idea", ".vs", ".gradle", "out", "public-out", "graphify-out", ".pytest_cache"}

# (kind, heading, titled): titled = entries usually have a **Title** (a person's name, a taught skill's name)
SECTIONS = [
    ("me", "About me", False),
    ("rule", "Rules for AIs", False),
    ("work", "Work, studies & abilities", False),
    ("preference", "Likes & habits", False),
    ("person", "People", True),
    ("skill", "Steps I taught Jarvis", True),
    ("note", "Notes", False),
]
WHERE = "Where everything is"
KINDS = {k: label for k, label, _t in SECTIONS}
KIND_ALIASES = {"identity": "me", "about": "me", "about me": "me", "profile": "me", "rules": "rule",
                "ability": "work", "abilities": "work", "job": "work", "jobs": "work", "education": "work",
                "study": "work", "studies": "work", "my skills": "work", "preferences": "preference",
                "likes": "preference", "habit": "preference", "habits": "preference", "people": "person",
                "family": "person", "friend": "person", "friends": "person", "routine": "skill", "steps": "skill",
                "taught skill": "skill", "notes": "note", "other": "note", "project": "note", "projects": "note"}

HEADER = """# Folder structure: Me

> **Any AI agent or subagent: this folder is about the user (the person you work for). Read this file first when
> you need to know who they are, how they want you to work, their projects or their skills.**
> 1. This file is the source of truth about the user. Don't ask for anything already written here.
> 2. Rules for AIs (section 2) apply to every task, in every project.
> 3. A project? Find it in `projects.md` (one line each), then read that project's own `Folder structure.md` or
>    README. A skill? Find it in `skills.md`, then open its `SKILL.md`. Open only the one file you need.
> 4. One fact per line, starting with "- ". A name or title goes first in bold: `- **Sara**: my sister`.
> 5. Something important about the user changed? Fix the line here (or tell the user what to fix).
> 6. `projects.md`, `skills.md` and section 8 are rebuilt by Sanad's scan: don't edit them by hand.

---
"""

_lock = threading.RLock()
_scan_lock = threading.Lock()
_last_scan: dict = {"ts": 0.0, "projects": [], "skills": []}


def main_file() -> Path:
    return DIR / MAIN


# ===================================================================== the file
_H2 = re.compile(r"^##\s+(?:\d+\.\s*)?(.+?)\s*$")
_TITLED = re.compile(r"^\*\*(.+?)\*\*\s*:?\s*(?:[-–:]\s*)?(.*)$", re.S)


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "notes"


def kind_of_heading(heading: str) -> str:
    h = heading.strip().lower()
    for k, label, _t in SECTIONS:
        if h == label.lower() or h == k:
            return k
    return KIND_ALIASES.get(h, _slug(heading))


def _eid(kind: str, title: str, text: str) -> str:
    return hashlib.sha1(f"{kind}|{(title or text).strip().lower()}".encode()).hexdigest()[:10]


def _entry(kind: str, raw: str) -> dict | None:
    raw = raw.strip()
    if not raw or raw in ("-", "…"):
        return None
    title, text = "", raw
    m = _TITLED.match(raw)
    if m:
        title, text = m.group(1).strip(), m.group(2).strip()
    return {"id": _eid(kind, title, text), "kind": kind, "title": title, "text": text}


def parse(text: str) -> tuple[str, list[dict], list[dict]]:
    """(header, categories [{id, label, own}], entries). Unknown "## " headings become the user's own categories;
    "Where everything is" is left out (the scan writes it)."""
    header, cats, entries = [], [], []
    kind, cur, skip = None, None, False

    def flush():
        nonlocal cur
        if cur is not None and kind:
            e = _entry(kind, "\n".join(cur))
            if e:
                entries.append(e)
        cur = None

    for line in (text or "").splitlines():
        m = _H2.match(line)
        if m:
            flush()
            heading = m.group(1).strip()
            skip = heading.lower() == WHERE.lower()
            if skip:
                kind = None
                continue
            kind = kind_of_heading(heading)
            if not any(c["id"] == kind for c in cats):
                cats.append({"id": kind, "label": KINDS.get(kind, heading), "own": kind not in KINDS})
            continue
        if kind is None:
            if not skip:
                header.append(line)
            continue
        if line.startswith("- ") or line.strip() == "-":
            flush()
            cur = [line[2:]]
        elif cur is not None and line.startswith((" ", "\t")) and line.strip():
            cur.append(line.strip())
        elif not line.strip():
            continue
        else:                                   # a loose line under a heading: its own entry
            flush()
            cur = [line]
    flush()
    h = "\n".join(header).strip()
    return (h + "\n" if h else HEADER), cats, entries


def _read() -> tuple[str, list[dict], list[dict]]:
    try:
        return parse(main_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return HEADER, [], []
    except OSError:
        log.exception("couldn't read %s", main_file())
        return HEADER, [], []


def categories() -> list[dict]:
    """The 7 built-in sections, then the user's own (headings they added by hand)."""
    _h, cats, _e = _read()
    out = [{"id": k, "label": label, "own": False, "titled": t} for k, label, t in SECTIONS]
    out += [{**c, "titled": False} for c in cats if c["own"]]
    return out


def load() -> list[dict]:
    return _read()[2]


def _line(e: dict) -> str:
    text = (e.get("text") or "").strip()
    first, *rest = text.split("\n") if text else [""]
    s = f"- **{e['title']}**: {first}" if e.get("title") else f"- {first}"
    return s.rstrip() + "".join("\n  " + r.strip() for r in rest if r.strip())


def where_lines() -> list[str]:
    s = _last_scan
    proj, skills = s.get("projects") or [], s.get("skills") or []
    mapped = sum(1 for p in proj if p.get("map"))
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(s["ts"])) if s.get("ts") else "not yet"
    return [f"- **Projects** ({len(proj)}, {mapped} with a Folder structure.md): `projects.md`. Folder: `{PROJECTS_DIR}`",
            f"- **AI skills** ({len(skills)}): `skills.md` (name, what it does, where its SKILL.md is). The user's "
            f"own library of skills, for any AI: `skills/` in this folder (one folder per skill, its `SKILL.md` first)",
            "- **Conversations with Jarvis**: the last 60 days, on this PC (Sanad's MCP tool `sanad_brain_search`, "
            "or /admin → Brain)",
            f"- **Last scan**: {when}"] + [ln for ln in [_github_line()] if ln]


def _github_line() -> str:
    try:
        from jarvis import github_account
        return github_account.where_line()
    except Exception:
        log.exception("GitHub line failed")
        return ""


def render(header: str, entries: list[dict], own: list[dict] | None = None) -> str:
    out = [header.rstrip(), ""]
    cats = [(k, label) for k, label, _t in SECTIONS] + [(c["id"], c["label"]) for c in (own or [])]
    n = 0
    for n, (k, label) in enumerate(cats, 1):
        out.append(f"## {n}. {label}")
        out += [_line(e) for e in entries if e["kind"] == k]
        out.append("")
    out.append(f"## {n + 1}. {WHERE}")
    out += where_lines()
    return "\n".join(out).rstrip() + "\n"


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write(entries: list[dict], reason: str = "") -> list[dict]:
    with _lock:
        header, cats, _old = _read()
        own = [c for c in cats if c["own"]]
        known = {k for k, _l, _t in SECTIONS} | {c["id"] for c in own}
        for e in entries:                       # an entry in a category that's gone: Notes
            if e["kind"] not in known:
                e["kind"] = "note"
        if reason and main_file().exists():
            backup(reason)
        _atomic(main_file(), render(header, entries[:MAX_ENTRIES], own))
        return load()


def ensure() -> None:
    """The folder and its main file exist (an empty Me the first time)."""
    if not main_file().exists():
        with _lock:
            if not main_file().exists():
                _atomic(main_file(), render(HEADER, []))


# ===================================================================== backups
def backup(reason: str = "change") -> str | None:
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()                      # milliseconds: several changes in one second still sort in order
        name = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"{int(now * 1000) % 1000:03d}-{_slug(reason)}.md"
        (BACKUP_DIR / name).write_bytes(main_file().read_bytes())
        rows = sorted(BACKUP_DIR.glob("*.md"))
        for old in rows[:-MAX_BACKUPS]:
            old.unlink(missing_ok=True)
        return name
    except OSError:
        log.exception("Me backup failed")
        return None


def backups() -> list[dict]:
    rows = []
    for p in sorted(BACKUP_DIR.glob("*.md"), reverse=True) if BACKUP_DIR.is_dir() else []:
        m = re.match(r"^(\d{8}-\d{6})\d{0,3}-(.+)\.md$", p.name)
        if not m:
            continue
        try:
            n = len(parse(p.read_text(encoding="utf-8"))[2])
        except OSError:
            continue
        rows.append({"name": p.name, "ts": time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S")),
                     "reason": m.group(2), "entries": n})
    return rows


def restore(name: str = "") -> str:
    rows = backups()
    if not rows:
        return "I have no earlier copy of what I know about you."
    row = next((r for r in rows if r["name"] == name), None) if name else rows[0]
    if not row:
        return "I couldn't find that copy."
    with _lock:
        if main_file().exists():
            backup("before-restore")
        _atomic(main_file(), (BACKUP_DIR / row["name"]).read_text(encoding="utf-8"))
    when = time.strftime("%d %b %I:%M %p", time.localtime(row["ts"]))
    return f"Restored what I knew about you on {when} ({row['entries']} things)."


# ===================================================================== remember / forget
_RULE = re.compile(r"^(?:always|never|from now on|don't|do not|please always|please never)\b|"
                   r"\bthe user wants you to\b|\b(?:call|address) (?:the user|them)\b", re.I)
_ME = re.compile(r"\bthe user(?:'s| is)? (?:name|age|birthday|born|lives|lives in|from|nationality|city|language|"
                 r"is \d+)\b|\bthe user's (?:name|birthday|city|age|phone|email|address)\b", re.I)
_WORK = re.compile(r"\b(?:works? (?:as|at|for)|worked|job|studies|studied|school|university|college|degree|"
                   r"course|certificat\w*|good at|knows? (?:how|python|java)|skilled|experience (?:in|with)|"
                   r"engineer|developer|designer)\b", re.I)
_PERSON = re.compile(r"\bthe user's (?:wife|husband|brother|sister|mother|father|mom|mum|dad|son|daughter|friend|"
                     r"best friend|boss|cousin|uncle|aunt|grandmother|grandfather|kid|kids|children|family|"
                     r"partner|colleague|teacher|neighbou?r)\b", re.I)
_PREF = re.compile(r"\b(?:prefers?|likes?|loves?|hates?|dislikes?|enjoys?|favou?rite|plays|usually|every "
                   r"(?:day|morning|night|week))\b", re.I)


def kind_of(kind) -> str:
    """A kind the model or the page said -> a category id ("" = unknown)."""
    k = str(kind or "").strip().lower()
    if not k:
        return ""
    if k in KINDS:
        return k
    if k in KIND_ALIASES:
        return KIND_ALIASES[k]
    for c in categories():
        if k in (c["id"], c["label"].lower()):
            return c["id"]
    return ""


def label_of(kind: str) -> str:
    return next((c["label"] for c in categories() if c["id"] == kind), kind)


def guess_kind(text: str) -> str:
    if _RULE.search(text):
        return "rule"
    if _PERSON.search(text):
        return "person"
    if _ME.search(text):
        return "me"
    if _WORK.search(text):
        return "work"
    if _PREF.search(text):
        return "preference"
    return "note"


def _clean(text: str, n: int = ENTRY_CHARS) -> str:
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in str(text or "").replace("\r", "").split("\n")]
    s = "\n".join(ln for ln in lines if ln)
    return s[:n].rstrip()


_SUBJECT = re.compile(r"^the user's ([a-z ]{2,30}?) (?:is|are|was)\b", re.I)


def subject(text: str) -> str:
    m = _SUBJECT.match(text.strip())
    return m.group(1).lower() if m else ""


def remember(text: str, kind: str = "", title: str = "", learned: bool = False) -> tuple[dict | None, str]:
    """Add a fact. Returns (entry, what happened: "added" | "updated" | "known" | ""). A titled entry with a known
    title gets its text replaced; "The user's city is Jeddah" replaces "The user's city is Riyadh"."""
    text, title = _clean(text), _clean(title, 80).replace("\n", " ")
    if not text:
        return None, ""
    kind = kind_of(kind) or guess_kind(text)
    with _lock:
        entries = load()
        for e in entries:
            if e["text"].lower() == text.lower() and (not title or e["title"].lower() == title.lower()):
                return e, "known"
        old = None
        if title:
            old = next((e for e in entries if e["title"].lower() == title.lower() and e["kind"] == kind), None)
        elif subject(text):
            old = next((e for e in entries if not e["title"] and subject(e["text"]) == subject(text)), None)
        new = {"id": _eid(kind, title, text), "kind": kind, "title": title, "text": text}
        if old:
            new["kind"] = old["kind"] if kind == "note" else kind
            entries = [new if e is old else e for e in entries]
            how = "updated"
        else:
            entries.append(new)
            how = "added"
        _write(entries, "update" if how == "updated" else "")
    log.info("me: %s %s %s", how, kind, (title or text)[:80])
    return new, how


def edit(eid: str, text: str | None = None, title: str | None = None, kind: str | None = None) -> dict | None:
    with _lock:
        entries = load()
        e = next((x for x in entries if x["id"] == eid), None)
        if not e:
            return None
        if text is not None:
            e["text"] = _clean(text)
        if title is not None:
            e["title"] = _clean(title, 80).replace("\n", " ")
        if kind is not None and kind_of(kind):
            e["kind"] = kind_of(kind)
        if not e["text"]:
            return None
        _write(entries, "edit")
        return next((x for x in load() if x["text"] == e["text"] and x["kind"] == e["kind"]), e)


def delete(eid: str) -> dict | None:
    with _lock:
        entries = load()
        gone = next((x for x in entries if x["id"] == eid), None)
        if gone:
            _write([x for x in entries if x["id"] != eid], "forget")
        return gone


def _words(s: str) -> set[str]:
    return set(re.findall(r"\w{3,}", (s or "").lower())) - {"that", "the", "about", "user", "their", "this"}


def forget(text: str) -> str:
    entries = load()
    if not entries:
        return "I don't remember anything about you yet."
    q = third_person(text).lower()
    words = _words(text)
    scored = []
    for e in entries:
        hay = (e["title"] + " " + e["text"]).lower()
        overlap = len(words & _words(hay)) + (2 if e["title"] and e["title"].lower() in text.lower() else 0)
        scored.append((overlap + difflib.SequenceMatcher(None, q, e["text"].lower()).ratio(), e))
    score, best = max(scored, key=lambda x: x[0])
    if score < 1.0 or not delete(best["id"]):
        return "I couldn't find that in what I know about you."
    return "Forgotten: " + (f'"{best["title"]}" from {label_of(best["kind"])}' if best["title"] else best["text"])


def forget_all() -> str:
    with _lock:
        n = len(load())
        if n:
            _write([], "before-forget-all")
    return (f"I forgot all {n} things I knew about you. If that was a mistake, say: restore your brain."
            if n else "I didn't know anything about you yet.")


def _person(text: str) -> str:
    """'my car is a Camry' -> 'The user's car is a Camry.'"""
    t = text.strip().rstrip(".!")
    t = re.sub(r"^i am\b|^i'm\b", "The user is", t, flags=re.I)
    t = re.sub(r"^i\b", "The user", t, flags=re.I)
    t = re.sub(r"^my\b", "The user's", t, flags=re.I)
    t = re.sub(r"\bmy\b", "their", t, flags=re.I)
    t = re.sub(r"\bme\b", "them", t, flags=re.I)
    t = re.sub(r"^The user (live|work|like|love|hate|prefer|play|want|need|study|use|have|drive|own)\b",
               lambda m: "The user " + {"have": "has", "study": "studies"}.get(m.group(1), m.group(1) + "s"), t)
    return t[:1].upper() + t[1:] + "."


def third_person(text: str) -> str:
    out = []
    for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        if re.match(r"^(?:i|i'm|i am|my)\b", s, re.I):
            s = _person(s)
        out.append(s)
    return " ".join(out)


def _you(s: str) -> str:
    return re.sub(r"\bThe user\b", "You", re.sub(r"\bThe user is\b", "You are", re.sub(r"\bThe user's", "Your", s)))


def add_said(text: str) -> str:
    """Voice: "remember that my car is a Camry"."""
    fact = _person(text)
    before = next((e for e in load() if subject(e["text"]) and subject(e["text"]) == subject(fact)), None)
    e, how = remember(fact)
    if how == "known":
        return "I already know that."
    if how == "updated" and before and before["text"].lower() != fact.lower():
        return "Okay, updated. Before, I had: " + _you(before["text"])
    return "Okay, I'll remember that."


def add_fact(fact: str) -> bool:
    """A fact already in the third person (learn.py). False if it was known."""
    return remember(fact or "")[1] in ("added", "updated")


# ===================================================================== words + search
_STOP = set("""a an the and or but of to in on at for from by with about into over under is are was were be been
being am do does did done have has had i me my mine myself you your yours we our us it its this that these those
there here what which who whom whose when where why how can could would should will shall may might must please
jarvis hey okay ok tell know say said show give get got some any all just also than then them they their theirs he
she him her his hers not no yes up down out off again more most very really much many one thing things user users
remember recall memory brain open close play start stop set turn run launch go use want need put make let lets
pause resume switch click press type search find look project projects""".split())
SAME_WORD = {"mic": "microphone", "mics": "microphone", "cam": "camera", "webcam": "camera", "pc": "computer",
             "bro": "brother", "sis": "sister", "mom": "mother", "mum": "mother", "mama": "mother", "dad": "father",
             "baba": "father", "uni": "university", "college": "university", "vid": "video", "pic": "picture",
             "photo": "picture", "job": "work", "repo": "github", "repos": "github", "kid": "child",
             "kids": "child", "son": "child", "daughter": "child"}


def _stem(w: str) -> str:
    w = w[:-2] if w.endswith("'s") else w
    for suf in ("ies", "ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf) and not w.endswith(("ss", "us", "is")):
            return w[:-len(suf)] + ("y" if suf == "ies" else "")
    return w


def terms(s: str) -> list[str]:
    """'What are my brothers' names?' -> ['brother', 'name'] (stemmed, no filler words; Arabic words stay)."""
    out = []
    for w in re.findall(r"[\w']+", (s or "").lower()):
        w = w.strip("'")
        if len(w) > 1 and w not in _STOP:
            w = _stem(SAME_WORD.get(w, w))
            if w not in out:
                out.append(w)
    return out


def _hay_terms(s: str) -> set[str]:
    return set(terms(s))


def _score(qterms: list[str], hay: set[str], title: set[str]) -> float:
    score = 0.0
    for w in qterms:
        if w in title:
            score += 3
        elif w in hay:
            score += 2
        elif len(w) >= 5 and any(h.startswith(w[:5]) or difflib.SequenceMatcher(None, w, h).ratio() >= 0.85
                                 for h in hay if len(h) >= 4):
            score += 1
    return score


def _docs() -> list[dict]:
    """Everything searchable: Me entries, projects, AI skills (from the last scan)."""
    docs = [{"type": "me", "label": label_of(e["kind"]), "title": e["title"], "text": e["text"]} for e in load()]
    for p in _last_scan.get("projects") or []:
        docs.append({"type": "project", "label": "Project", "title": p["name"],
                     "text": project_line(p, short=True) + f" Folder: {p['path']}"})
    for s in _last_scan.get("skills") or []:
        docs.append({"type": "skill", "label": "AI skill", "title": s["name"], "text": s.get("description", "")})
    from jarvis import github_account                               # GitHub repos (only while the account is connected)
    for r in github_account.repos_cached():
        docs.append({"type": "github", "label": "GitHub repo", "title": r["name"],
                     "text": (r["description"] + " " if r["description"] else "") + r["url"]})
    return docs


def rank(query: str, docs: list[dict] | None = None) -> list[tuple[float, dict]]:
    q = terms(query)
    if not q:
        return []
    rows = []
    for d in docs if docs is not None else _docs():
        title = _hay_terms(d["title"])
        s = _score(q, _hay_terms(d["title"] + " " + d["text"] + " " + d["label"]), title)
        if s:
            rows.append((s, d))
    rows.sort(key=lambda r: -r[0])
    top = rows[0][0] if rows else 0
    return [r for r in rows if r[0] >= max(1.0, top * 0.5)]


def _doc_text(d: dict, n: int = 400) -> str:
    t = d["text"].replace("\n", "; ")
    t = t if len(t) <= n else t[:n - 1].rstrip() + "…"
    return (f"{d['label']}: {d['title']}: {t}" if d["title"] else f"{d['label']}: {t}")


def search(query: str, limit: int = 8) -> str:
    """The `memory recall` tool: what the Me folder knows about these words."""
    rows = rank(query)[:limit]
    if not rows:
        return f"I have nothing about '{query}' in what I know about you." if query.strip() else recall()
    return "\n".join("- " + _doc_text(d) for _s, d in rows)


_LIST_ASK = re.compile(r"\b(what|which|how many|list|all|every|show)\b.*\b(skills|projects)\b", re.I)


def relevant_hint(text: str, limit: int = 4) -> str:
    """What rides with one question (every brain): the best matches, short. "" = nothing.
    "What AI skills do I have" / "list my projects" gets no skill/project lines: the hint holds 4 at most, and the
    local model answered "you have two skills" from it (28 real) instead of calling ai_skills / memory."""
    out, used = [], 0
    ask = _LIST_ASK.search(text or "")
    skip = {ask.group(2).lower().rstrip("s")} if ask else set()
    for _s, d in rank(text)[:limit]:
        if d["type"] == "me" and d["label"] in ("About me", "Rules for AIs"):
            continue                              # already in every prompt
        if d["type"] in skip:
            continue
        line = _doc_text(d, 220)
        if used + len(line) > HINT_CHARS:
            break
        out.append(line)
        used += len(line)
    return " | ".join(out)


def recall() -> str:
    entries = load()
    if not entries:
        return "I don't know anything about you yet. Say: remember that, and then the thing."
    parts = []
    for c in categories():
        rows = [e for e in entries if e["kind"] == c["id"]]
        if rows:
            items = [e["title"] or _you(e["text"]) for e in rows[:6]]
            parts.append(f"{c['label']}: " + "; ".join(items) + ("…" if len(rows) > 6 else "") + ".")
    return " ".join(parts)


def summary() -> str:
    entries = load()
    used = [f"{c['label']} ({n})" for c in categories() if (n := sum(1 for e in entries if e["kind"] == c["id"]))]
    s = _last_scan
    tail = f" Plus {len(s.get('projects') or [])} projects and {len(s.get('skills') or [])} AI skills."
    return (f"I know {len(entries)} things about you: " + ", ".join(used) + "." if used
            else "I don't know anything about you yet.") + tail


def for_prompt(budget: int = PROMPT_CHARS) -> str:
    """The block in every system prompt: About me + Rules in full, then the rest newest-first while it fits, then
    the project names (Jarvis calls memory recall for the details)."""
    entries = load()
    out, used = [], 0

    def add(line: str) -> bool:
        nonlocal used
        if used + len(line) > budget:
            return False
        out.append(line)
        used += len(line) + 1
        return True

    for k in ("me", "rule"):
        for e in entries:
            if e["kind"] == k:
                add(f"- {label_of(k)}: " + (f"{e['title']}: " if e["title"] else "") + e["text"].replace("\n", "; "))
    rest = [e for e in entries if e["kind"] not in ("me", "rule")]
    left = []
    for e in reversed(rest):
        if e["kind"] == "skill":                  # taught steps: the name only, recall reads them
            line = f"- {label_of('skill')}: {e['title'] or e['text'][:60]}"
        else:
            line = f"- {label_of(e['kind'])}: " + (f"{e['title']}: " if e["title"] else "") + e["text"][:200]
        if not add(line.replace("\n", "; ")):
            left.append(e["title"] or e["text"][:40])
    names = [p["name"] for p in _last_scan.get("projects") or []]
    if names:
        add("- Projects (memory recall <name> for one): " + ", ".join(names[:40]))
    if left:
        add("- Also known (memory recall): " + ", ".join(left[:20]))
    return "\n".join(out)


# ===================================================================== voice
REMEMBER = re.compile(r"^(?:please )?(?:remember|note|keep in mind|don't forget)(?: that| this:?)?\s+(.{3,240})$")
RECALL = re.compile(r"^(?:what do you (?:remember|know)(?: about me)?|what have you remembered|"
                    r"what(?:'s| is) in your (?:memory|brain)|tell me what you remember)$")
FORGET_ALL = re.compile(r"^(?:forget|clear|erase|delete) (?:everything|all)(?: you (?:remember|know))?(?: about me)?$|"
                        r"^clear your memory$")
RESTORE = re.compile(r"^(?:restore|undo|bring back|recover)(?: your| my| the)? (?:brain|memory)(?: backup)?$|"
                     r"^undo (?:the )?(?:forget|forgetting)(?: everything| all)?$|^bring back (?:your|my) memory$")
FORGET = re.compile(r"^(?:forget|don't remember)(?: that| about| the fact that)?\s+(.{3,200})$")
RESCAN = re.compile(r"^(?:re-?scan|scan|refresh|update)(?: again)?(?: my)? (?:projects|skills|ai skills|brain|"
                    r"galaxy|projects and skills)(?: again)?$")


def quick(t: str, raw: str = "") -> str | None:
    """Voice commands. t: lower case, no punctuation, no "hey jarvis"; raw: as heard (keeps names' capitals)."""
    if RECALL.match(t):
        return recall()
    if FORGET_ALL.match(t):
        return forget_all()
    if RESTORE.match(t):
        return restore()
    if RESCAN.match(t):
        r = scan(force=True)
        return f"Scanned: {len(r['projects'])} projects and {len(r['skills'])} AI skills."
    m = FORGET.match(t)
    if m:
        return forget(m.group(1))
    m = REMEMBER.match(t)
    if m and not re.match(r"^(?:me|to)\b", m.group(1)):     # "remind me…" is a timer; "remember to…" goes to the LLM
        r = re.sub(r"^\W*(?:hey |ok |okay )?(?:jarvis\W+)?(?:please |can you |could you )?", "", raw or "", flags=re.I)
        mr = re.match(REMEMBER.pattern, r.strip().rstrip(".!?"), re.I) if r else None
        return add_said(mr.group(1) if mr else m.group(1))
    return None


# ===================================================================== the scan (projects + AI skills)
LANG = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript",
        ".tsx": "TypeScript", ".html": "HTML", ".css": "CSS", ".kt": "Kotlin", ".java": "Java", ".cs": "C#",
        ".cpp": "C++", ".cc": "C++", ".c": "C", ".h": "C/C++", ".rs": "Rust", ".go": "Go", ".swift": "Swift",
        ".dart": "Dart", ".ps1": "PowerShell", ".sh": "Shell", ".lua": "Lua", ".gd": "GDScript", ".php": "PHP",
        ".rb": "Ruby", ".blend": "Blender", ".psd": "Photoshop", ".ai": "Illustrator", ".fig": "Figma",
        ".mp4": "Video", ".mov": "Video", ".prproj": "Premiere", ".drp": "DaVinci Resolve", ".aep": "After Effects",
        ".uproject": "Unreal", ".unity": "Unity", ".ipynb": "Jupyter", ".md": "Markdown"}
_FIELD = re.compile(r"^\s*-\s*\*\*([^*:]+):\*\*\s*(.*)$")
FIELDS = {"name": "name", "type": "type", "one-line idea": "idea", "goal (what \"done\" looks like)": "goal",
          "tools / tech": "tech", "stage": "stage", "next step": "next", "last session": "last"}


def _blank(v: str) -> bool:
    v = v.strip()
    return (not v or (v.startswith("(") and v.endswith(")")) or v.startswith("YYYY-")
            or v == "idea / planning / building / reviewing / done")


def read_map(text: str) -> dict:
    """The filled fields of a project's Folder structure.md (blank template fields are left out)."""
    out = {}
    for line in text.splitlines():
        m = _FIELD.match(line)
        if m:
            key = FIELDS.get(m.group(1).strip().lower())
            if key and key not in out and not _blank(m.group(2)):
                out[key] = re.sub(r"\s+", " ", m.group(2)).strip()[:300]
    return out


def readme_summary(text: str, limit: int = 240) -> str:
    """The first real paragraph of a README (no headings, badges, images, HTML or code)."""
    import html
    text = re.sub(r"```.*?```", "", text or "", flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for para in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in para.splitlines()]
        lines = [ln for ln in lines if ln and not ln.startswith(("#", "|", "![", "[![", "<", ">", "---", "==="))]
        s = " ".join(lines)
        s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"[*_`]{1,3}", "", s)
        s = " ".join(html.unescape(s).split()).lstrip("·•-–—:| ")
        if len(s) >= 30 and len(s.split()) >= 6 and not s.lower().startswith(("table of contents", "license")):
            return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"
    return ""


def git_remote(folder: Path) -> str:
    """origin's URL from .git/config, with any user:token@ removed (never written anywhere)."""
    try:
        text = (folder / ".git" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r'\[remote "origin"\][^\[]*?\burl\s*=\s*(\S+)', text)
    if not m:
        return ""
    url = re.sub(r"//[^/@\s]+@", "//", m.group(1))
    url = re.sub(r"^git@([^:]+):", r"https://\1/", url)
    return re.sub(r"\.git$", "", url)


def _walk(folder: Path, depth: int = 3, limit: int = 4000) -> tuple[dict[str, int], float]:
    """(language -> file count, newest mtime) of a project, shallow and capped."""
    langs: dict[str, int] = {}
    newest, seen = 0.0, 0
    stack = [(folder, 0)]
    while stack and seen < limit:
        d, lvl = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if seen >= limit:
                        break
                    if e.name.startswith(".") and e.name != ".claude":
                        continue
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            if lvl < depth and e.name.lower() not in SKIP_DIRS:
                                stack.append((Path(e.path), lvl + 1))
                            continue
                        seen += 1
                        st = e.stat()
                        newest = max(newest, st.st_mtime)
                        lang = LANG.get(os.path.splitext(e.name)[1].lower())
                        if lang:
                            langs[lang] = langs.get(lang, 0) + 1
                    except OSError:
                        continue
        except OSError:
            continue
    return langs, newest


def scan_project(folder: Path) -> dict:
    p = {"name": folder.name, "path": str(folder), "map": (folder / MAIN).is_file(), "fields": {}, "readme": "",
         "remote": git_remote(folder), "ai": [n for n in ("CLAUDE.md", "AGENTS.md") if (folder / n).is_file()]}
    if p["map"]:
        try:
            p["fields"] = read_map((folder / MAIN).read_text(encoding="utf-8", errors="replace")[:60000])
        except OSError:
            pass
    for name in ("README.md", "readme.md", "README.txt", "README"):
        f = folder / name
        if f.is_file():
            try:
                p["readme"] = readme_summary(f.read_text(encoding="utf-8", errors="replace")[:40000])
            except OSError:
                pass
            p["readme_file"] = name
            break
    langs, newest = _walk(folder)
    code = sorted(((n, lang) for lang, n in langs.items() if lang != "Markdown"), reverse=True)
    p["tech"] = [lang for _n, lang in code[:4]]
    p["changed"] = newest
    return p


def project_line(p: dict, short: bool = False) -> str:
    f = p.get("fields") or {}
    what = f.get("idea") or p.get("readme") or ""
    bits = [what.rstrip(".:") + "." if what else ""]
    if f.get("type"):
        bits.append(f"Type: {f['type']}.")
    if f.get("stage"):
        bits.append(f"Stage: {f['stage']}.")
    if not short and f.get("next"):
        bits.append(f"Next: {f['next']}.")
    tech = f.get("tech") or ", ".join(p.get("tech") or [])
    if tech:
        bits.append(f"Tech: {tech}.")
    if p.get("changed"):
        bits.append("Changed " + time.strftime("%Y-%m-%d", time.localtime(p["changed"])) + ".")
    if not short:
        if p.get("remote"):
            bits.append(f"Git: {p['remote']}.")
        if p.get("skills"):
            bits.append("Its AI skills: " + ", ".join(p["skills"]) + ".")
    return " ".join(b for b in bits if b) or "No description yet."


def projects_md(projects: list[dict]) -> str:
    out = ["# Projects", "",
           "> Rebuilt by Sanad's scan (don't edit here: edit the project's own `Folder structure.md`). One line per",
           "> project. **map** = it has a `Folder structure.md`: read that first. No map = read its README.", ""]
    for p in projects:
        tag = "map" if p["map"] else "no map yet"
        out.append(f"- **{p['name']}** ({tag}): {project_line(p)} `{p['path']}`")
    return "\n".join(out) + "\n"


def _where_label(w: dict) -> str:
    return w.get("label") or w.get("root") or ""


def skills_md(skills: list[dict]) -> str:
    out = ["# AI skills", "",
           "> Rebuilt by Sanad's scan. One line per skill: what it does, then where its folder is (open `SKILL.md`",
           "> there). In Claude Code, call it by name (`/name`).", ""]
    general = [s for s in skills if not s.get("only_project")]
    proj = [s for s in skills if s.get("only_project")]
    for title, rows in (("General (in your AI profiles)", general), ("Inside a project", proj)):
        if not rows:
            continue
        out += [f"## {title}", ""]
        for s in rows:
            where = s.get("where") or []
            first = where[0]["path"] if where else ""
            also = sorted({_where_label(w) for w in where})
            desc = re.sub(r"\s+", " ", s.get("description") or "").strip()
            desc = desc if len(desc) <= 220 else desc[:219].rstrip() + "…"
            out.append(f"- **{s['name']}**: {desc} `{first}`" + (f" (in: {', '.join(also)})" if also else ""))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def scan(force: bool = False) -> dict:
    """Read every project and AI skill (files only, free) and rewrite projects.md, skills.md and section 8.
    Returns {ts, projects, skills}. Not forced: reuses a scan newer than SCAN_EVERY."""
    global _last_scan
    if not force and _last_scan["ts"] and time.time() - _last_scan["ts"] < SCAN_EVERY:
        return _last_scan
    with _scan_lock:
        from aitools import aiskills
        try:
            aiskills.sync()        # the AIs that use the skills library get the library's hand edits too
        except Exception:
            log.exception("Skills library sync failed")
        try:
            skills = aiskills.scan()
        except Exception:
            log.exception("AI skills scan failed")
            skills = []
        by_project: dict[str, list[str]] = {}
        for s in skills:
            roots = [w.get("root", "") for w in s.get("where") or []]
            s["only_project"] = bool(roots) and all(r.startswith("project:") for r in roots)
            for r in roots:
                if r.startswith("project:"):
                    by_project.setdefault(r.split(":", 1)[1].lower(), []).append(s["name"])
        projects = []
        root = Path(PROJECTS_DIR)
        if root.is_dir():
            for d in sorted(root.iterdir(), key=lambda x: x.name.lower()):
                try:
                    if d.name.startswith(".") or d.is_symlink() or not d.is_dir():
                        continue
                    p = scan_project(d)
                except OSError:
                    continue
                p["skills"] = sorted(set(by_project.get(d.name.lower(), [])))
                projects.append(p)
        _last_scan = {"ts": time.time(), "projects": projects, "skills": skills}
        try:
            ensure()
            _atomic(DIR / "projects.md", projects_md(projects))
            _atomic(DIR / "skills.md", skills_md(skills))
            with _lock:
                header, cats, entries = _read()
                text = render(header, entries, [c for c in cats if c["own"]])
                if text != main_file().read_text(encoding="utf-8"):
                    _atomic(main_file(), text)
        except OSError:
            log.exception("couldn't write the Me folder")
        log.info("me: scanned %d projects, %d AI skills", len(projects), len(skills))
        return _last_scan


def find_project(name: str) -> dict | None:
    q = (name or "").strip().lower()
    if not q:
        return None
    rows = _last_scan.get("projects") or []
    exact = next((p for p in rows if p["name"].lower() == q), None)
    if exact:
        return exact
    close = difflib.get_close_matches(q, [p["name"].lower() for p in rows], n=1, cutoff=0.7)
    if close:
        return next(p for p in rows if p["name"].lower() == close[0])
    return next((p for p in rows if q in p["name"].lower()), None)


def project_info(name: str) -> str:
    """The `memory project` tool: one project's line + its map's main fields."""
    if not _last_scan["ts"]:
        scan()
    p = find_project(name)
    if not p:
        names = ", ".join(p["name"] for p in (_last_scan.get("projects") or [])[:40])
        return f"I don't see a project called '{name}'. Your projects: {names}." if names else \
            "I don't see any projects yet."
    s = f"{p['name']}: {project_line(p)} Folder: {p['path']}."
    if not p["map"]:
        s += " It has no Folder structure.md yet."
    return s


def projects_text() -> str:
    if not _last_scan["ts"]:
        scan()
    rows = _last_scan.get("projects") or []
    if not rows:
        return "I don't see any projects yet."
    return f"{len(rows)} projects: " + "; ".join(
        p["name"] + (f" ({(p.get('fields') or {}).get('idea') or p.get('readme') or ''})"[:90] if
                     (p.get('fields') or {}).get('idea') or p.get('readme') else "") for p in rows) + "."


def readable(path: str) -> Path | None:
    """A file the Brain page may show: a project's map / README / CLAUDE.md or a skill's SKILL.md from the last scan
    (never any other path)."""
    try:
        want = Path(path).resolve()
    except (OSError, ValueError):
        return None
    allowed = set()
    for p in _last_scan.get("projects") or []:
        base = Path(p["path"])
        for n in (MAIN, p.get("readme_file") or "", "CLAUDE.md", "AGENTS.md"):
            if n:
                allowed.add((base / n).resolve())
    for s in _last_scan.get("skills") or []:
        for w in s.get("where") or []:
            allowed.add((Path(w["path"]) / "SKILL.md").resolve())
    for n in (MAIN, "projects.md", "skills.md", "github.md"):
        allowed.add((DIR / n).resolve())
    return want if want in allowed and want.is_file() else None


def openable(path: str) -> Path | None:
    """A folder the Brain page may open: a project, a skill folder or the Me folder (from the last scan)."""
    try:
        want = Path(path).resolve()
    except (OSError, ValueError):
        return None
    allowed = {DIR.resolve(), (DIR / "skills").resolve()} | {Path(p["path"]).resolve()
                                                             for p in _last_scan.get("projects") or []}
    for s in _last_scan.get("skills") or []:
        allowed |= {Path(w["path"]).resolve() for w in s.get("where") or []}
    return want if want in allowed and want.exists() else None


# ===================================================================== the galaxy (/admin → Brain)
def _mentions(text: str, names: list[tuple[str, str]]) -> list[str]:
    low = (text or "").lower()
    return [key for name, key in names if len(name) >= 4 and re.search(r"\b" + re.escape(name) + r"\b", low)]


def galaxy() -> dict:
    """Stars for the Brain page. Star: id, c (constellation), g (group inside it), title, text, meta, keys (shared
    keys = cross links), path (a folder), file (a readable file)."""
    from jarvis import journal
    from jarvis import reminders
    from jarvis import tasklist
    if not _last_scan["ts"]:
        scan()
    s = _last_scan
    pnames = [(p["name"].lower(), "p:" + p["name"].lower()) for p in s["projects"]]
    snames = [(k["name"].lower(), "s:" + k["name"].lower()) for k in s["skills"]]
    stars = []
    for e in load():
        stars.append({"id": "m:" + e["id"], "c": "me", "g": e["kind"], "title": e["title"] or e["text"][:60],
                      "text": e["text"], "meta": label_of(e["kind"]), "eid": e["id"], "kind": e["kind"],
                      "keys": _mentions(e["title"] + " " + e["text"], pnames + snames)})
    for p in s["projects"]:
        f = p.get("fields") or {}
        file = str(Path(p["path"]) / MAIN) if p["map"] else (str(Path(p["path"]) / p["readme_file"])
                                                             if p.get("readme_file") else "")
        stars.append({"id": "p:" + p["name"], "c": "projects", "g": "map" if p["map"] else "nomap",
                      "title": p["name"], "text": project_line(p), "path": p["path"], "file": file,
                      "meta": ("Has a map" if p["map"] else "No map yet") + (f" · {f['stage']}" if f.get("stage") else ""),
                      "keys": ["p:" + p["name"].lower()] + ["s:" + n.lower() for n in p.get("skills") or []]})
    for k in s["skills"]:
        where = k.get("where") or []
        roots = sorted({_where_label(w) for w in where})
        stars.append({"id": "s:" + k["id"], "c": "skills", "g": (where[0].get("root") if where else "") or "skills",
                      "title": k["name"], "text": k.get("description") or "", "meta": "In: " + ", ".join(roots),
                      "path": where[0]["path"] if where else "",
                      "file": str(Path(where[0]["path"]) / "SKILL.md") if where else "",
                      "lib": any(w.get("root") == "library" for w in where),
                      "copy": "/" + k["name"], "keys": ["s:" + k["name"].lower()] + [
                          "p:" + w["root"].split(":", 1)[1].lower() for w in where
                          if str(w.get("root", "")).startswith("project:")]})
    try:
        chats = journal.recent("", 160)
    except Exception:
        chats = []
    for r in chats:
        day = time.strftime("%Y-%m-%d", time.localtime(r["ts"]))
        stars.append({"id": f"c:{r['ts']}", "c": "chats", "g": day, "title": "You: " + r["said"][:60],
                      "text": f"You: {r['said']}\nJarvis: {r['reply']}",
                      "meta": time.strftime("%a %d %b, %I:%M %p", time.localtime(r["ts"])),
                      "keys": _mentions(r["said"] + " " + r["reply"], pnames + snames)})
    try:
        for r in reminders.load():
            stars.append({"id": f"r:{r.get('id')}", "c": "plans", "g": "reminders", "title": r.get("label") or "Reminder",
                          "text": reminders.when(r["at"], bool(r.get("daily"))), "meta": "Reminder" +
                          (" · every day" if r.get("daily") else ""), "keys": []})
    except Exception:
        log.debug("galaxy reminders", exc_info=True)
    try:
        for i, t in enumerate(tasklist_rows(tasklist), 1):
            stars.append({"id": f"t:{i}", "c": "plans", "g": "tasks", "title": t, "text": t, "meta": f"Task {i}",
                          "keys": _mentions(t, pnames)})
    except Exception:
        log.debug("galaxy tasks", exc_info=True)
    return {"stars": stars, "scanned": s["ts"], "folder": str(DIR), "projects_dir": str(PROJECTS_DIR),
            "categories": categories(),
            "counts": {"me": sum(1 for x in stars if x["c"] == "me"), "projects": len(s["projects"]),
                       "mapped": sum(1 for p in s["projects"] if p["map"]), "skills": len(s["skills"]),
                       "chats": len(chats)}}


def tasklist_rows(tasklist) -> list[str]:
    from contextlib import closing
    with closing(tasklist._db()) as conn:
        return [r[0] for r in conn.execute("SELECT title FROM tasks ORDER BY id").fetchall()]
