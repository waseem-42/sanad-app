"""Jarvis's Brain: everything he knows about the user, sorted into categories (ideas from Mila's brain,
github.com/Faris372/Mila; no Mila code copied: categories, a prompt budget with an index, and recall for the rest).

memory.json: {"categories": [custom categories], "entries": [{"id", "kind", "title", "text", "ts", "learned"?,
"path"?, "source"?}]}. `kind` is the category id. The old format (a bare list of entries, kind guessed from the text)
still loads and is rewritten as the new one on the next save.

Categories: the built-in ones (BUILTIN: about me, rules, projects, my skills, work & education, taught skills,
people, likes & habits, notes) plus the user's / Jarvis's own (add_category: "Health", "Games", "Car"…). Each has a
prompt policy, i.e. how much of it rides in EVERY system prompt (for_prompt, ~PROMPT_CHARS):
  always  - every entry in full (about me, rules)
  summary - title + a short line (projects)
  names   - titles only (my skills, work, taught skills, and new titled categories)
  recent  - the newest compete for what's left of the budget (people, likes, notes, new untitled categories)
  recall  - only listed by name
Whatever doesn't fit is listed by name ("Also remembered") so Jarvis knows it exists and calls memory recall.

The Box (brainbox.py) is where the user drops anything (a CV, notes, files); Jarvis files it into these categories.
Voice: "remember that …" / "what do you remember" / "forget that …"; the model's `memory` tool does the rest.
Admin → Brain shows and edits all of it.
"""
import difflib
import json
import logging
import re
import threading
import time
from pathlib import Path
from uuid import NAMESPACE_OID, uuid4, uuid5

from config import MEMORY_BACKUP_DIR, MEMORY_FILE

log = logging.getLogger("memory")

FILE = MEMORY_FILE
BACKUP_DIR = MEMORY_BACKUP_DIR
MAX_BACKUPS = 40                # copies kept (one a day + one before every big change)
MAX_FACTS = 600                 # a runaway guard, not a feature limit (only part of it goes into the prompt)
MAX_CATEGORIES = 30             # the user's / Jarvis's own categories
FACT_CHARS = 240                # one fact in an untitled category
LONG_CHARS = 1500               # a titled entry: a skill's steps, a project, a job
PROMPT_CHARS = 1800             # the Brain block in every system prompt (the local model has 16k tokens)
POLICIES = ("always", "summary", "names", "recent", "recall")
PROJECTS_ROOT: Path | None = None   # find_projects reads this folder; None = agent_runner.DEFAULT_CWD (tests set it)
_lock = threading.RLock()

# id, label, titled, prompt policy, what goes in it (for the editor and for Jarvis when he files things)
BUILTIN = [
    ("me", "About me", False, "always", "Who the user is: name, age, city, nationality, languages, contact, job title."),
    ("rule", "Rules", False, "always", "How Jarvis must behave: 'always …', 'never …', 'from now on …'."),
    ("project", "Projects", True, "summary", "The user's projects: title = the project's name, text = what it is, "
                                             "its tech and its status."),
    ("ability", "My skills", True, "names", "What the user is good at: programming languages, tools, software, "
                                            "crafts, languages spoken. Title = the skill, text = level / years / details."),
    ("work", "Work & education", True, "names", "Jobs, internships, studies, courses, certificates, awards. Title like "
                                                "'Network engineer at STC (2019-2022)', text = what they did there."),
    ("skill", "Taught skills", True, "names", "Step lists the user taught Jarvis to do on request (title = name, "
                                              "text = the steps). Not the user's own abilities."),
    ("person", "People", True, "recent", "People in the user's life: title = the name, text = who they are."),
    ("preference", "Likes & habits", False, "recent", "What the user likes, dislikes and how they do things."),
    ("note", "Notes", False, "recent", "Anything that fits nowhere else."),
]
KINDS = {c[0]: (c[1], c[2]) for c in BUILTIN}      # built-in id -> (label, titled)
KIND_ALIASES = {"identity": "me", "about": "me", "about me": "me", "profile": "me", "rules": "rule",
                "instruction": "rule", "projects": "project", "skills": "skill", "procedure": "skill",
                "howto": "skill", "how-to": "skill", "taught skill": "skill", "my skill": "ability",
                "my skills": "ability", "abilities": "ability", "expertise": "ability", "experience": "work",
                "education": "work", "job": "work", "jobs": "work", "cv": "work", "resume": "work",
                "people": "person", "relationship": "person", "relationships": "person", "like": "preference",
                "likes": "preference", "preferences": "preference", "habit": "preference", "notes": "note",
                "fact": "note"}

REMEMBER = re.compile(r"^(?:please )?(?:remember|note|keep in mind|don't forget)(?: that| this:?)?\s+(.{3,240})$")
RECALL = re.compile(r"^(?:what do you (?:remember|know)(?: about me)?|what have you remembered|"
                    r"what(?:'s| is) in your (?:memory|brain)|tell me what you remember)$")
FORGET_ALL = re.compile(r"^(?:forget|clear|erase|delete) (?:everything|all)(?: you (?:remember|know))?(?: about me)?$|"
                        r"^clear your memory$")
RESTORE = re.compile(r"^(?:restore|undo|bring back|recover)(?: your| my| the)? (?:brain|memory)(?: backup)?$|"
                     r"^undo (?:the )?(?:forget|forgetting)(?: everything| all)?$|^bring back (?:your|my) memory$")
FORGET = re.compile(r"^(?:forget|don't remember)(?: that| about| the fact that)?\s+(.{3,200})$")

_RULE = re.compile(r"^(?:always|never|from now on|don't|do not|please always|please never)\b|"
                   r"\bthe user wants you to\b|\b(?:call|address) (?:the user|them)\b", re.I)
_ME = re.compile(r"\bthe user(?:'s| is)? (?:name|age|birthday|born|lives|lives in|from|job|works as|work|"
                 r"is \d+|nationality|city|language|studies|school|university)\b|\bthe user's (?:name|birthday|"
                 r"job|city|age|phone|email|address)\b", re.I)
_PERSON = re.compile(r"\bthe user's (?:wife|husband|brother|sister|mother|father|mom|mum|dad|son|daughter|friend|"
                     r"best friend|boss|cousin|uncle|aunt|grandmother|grandfather|kid|kids|children|family|"
                     r"partner|colleague|teacher|neighbou?r)\b", re.I)
_PROJECT = re.compile(r"\bproject\b|\bthe user is (?:building|making|developing|working on)\b", re.I)
_PREF = re.compile(r"\b(?:prefers?|likes?|loves?|hates?|dislikes?|enjoys?|favou?rite|plays|usually|every "
                   r"(?:day|morning|night|week))\b", re.I)


# ------------------------------------------------------------ the file
def _read() -> tuple[list[dict], list]:
    """(custom categories, raw entries) from memory.json; ([], []) when missing or broken."""
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return [], []
    if isinstance(data, list):                       # the first format: a bare list of entries
        return [], data
    if isinstance(data, dict):
        cats = data.get("categories")
        ents = data.get("entries")
        return ([c for c in cats if isinstance(c, dict)] if isinstance(cats, list) else [],
                ents if isinstance(ents, list) else [])
    return [], []


def _write(custom: list[dict], entries: list[dict]) -> None:
    """Every write keeps the Brain safe first: one copy a day, and one before a change that drops several entries
    (forget everything, a category removed, a big edit). Restore with restore() / "restore your brain"."""
    try:
        old = len(_read()[1]) if FILE.exists() else 0
        if old and old - len(entries) >= 3:
            backup("before-big-change")
        elif old and not _backed_up_today():
            backup("daily")
    except Exception:
        log.debug("brain backup failed", exc_info=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"categories": custom, "entries": entries}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(FILE)


# ------------------------------------------------------------ backups (2026-12-05)
_BACKUP_NAME = re.compile(r"^(\d{8}-\d{6})-([a-z-]+)\.json$")


def _by_age() -> list[Path]:
    """Backups oldest first (by when they were written: two in the same second keep their order)."""
    try:
        return sorted(BACKUP_DIR.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    except OSError:
        return []


def _backed_up_today() -> bool:
    day = time.strftime("%Y%m%d")
    try:
        return any(p.name.startswith(day) for p in BACKUP_DIR.glob("*.json"))
    except OSError:
        return False


def backup(reason: str = "manual") -> str | None:
    """Copy memory.json into brain_backups/ (name = time + reason). None when there's nothing to copy or the newest
    copy is the same. Keeps the newest MAX_BACKUPS."""
    with _lock:
        try:
            raw = FILE.read_bytes()
        except OSError:
            return None
        if len(raw) < 30:
            return None
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        olds = _by_age()
        if olds and olds[-1].read_bytes() == raw:
            return None
        reason = re.sub(r"[^a-z]+", "-", reason.lower()).strip("-")[:30] or "manual"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name, n = f"{stamp}-{reason}.json", 0
        while (BACKUP_DIR / name).exists():
            n += 1
            name = f"{stamp}-{reason}-{'x' * n}.json"
        (BACKUP_DIR / name).write_bytes(raw)
        for p in _by_age()[:-MAX_BACKUPS]:
            try:
                p.unlink()
            except OSError:
                pass
        log.info("brain backup: %s", name)
        return name


def backups() -> list[dict]:
    """Newest first: {name, ts, reason, entries}."""
    out = []
    try:
        files = _by_age()[::-1]
    except OSError:
        return []
    for p in files:
        m = _BACKUP_NAME.match(p.name)
        if not m:
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            n = len(data.get("entries") or []) if isinstance(data, dict) else len(data)
        except Exception:
            continue
        ts = time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))
        out.append({"name": p.name, "ts": ts, "reason": re.sub(r"-x+$", "", m.group(2)), "entries": n})
    return out


def restore(name: str = "") -> str:
    """Put a backup back ("" = the newest one that differs from now). The current Brain is backed up first, so a
    restore can be undone the same way."""
    with _lock:
        rows = backups()
        try:
            now = FILE.read_bytes() if FILE.exists() else b""
        except OSError:
            now = b""
        if name:
            pick = next((r for r in rows if r["name"] == name), None)
        else:
            pick = next((r for r in rows if (BACKUP_DIR / r["name"]).read_bytes() != now), None)
        if not pick:
            return "I can't find that backup." if name else "I have no earlier copy of my Brain to go back to."
        try:
            data = json.loads((BACKUP_DIR / pick["name"]).read_text(encoding="utf-8"))
        except Exception:
            return "That backup is damaged; I left my Brain as it is."
        backup("before-restore")
        cats, ents = (data.get("categories") or [], data.get("entries") or []) if isinstance(data, dict) else ([], data)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"categories": cats, "entries": ents}, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(FILE)
        when = time.strftime("%d %B, %I:%M %p", time.localtime(pick["ts"])).lstrip("0")
        log.info("brain restored from %s", pick["name"])
        return (f"Restored my Brain from {when}: {pick['entries']} things. "
                "What I had a moment ago is kept as a backup too.")


# ------------------------------------------------------------ categories
def _slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-")[:32]
    return s or "c" + uuid4().hex[:6]


def _norm_cat(c: dict) -> dict | None:
    label = re.sub(r"\s+", " ", str(c.get("label") or "")).strip()[:40]
    cid = str(c.get("id") or "").strip().lower()[:40] or _slug(label)
    if not label or cid in KINDS:
        return None
    titled = bool(c.get("titled", True))
    prompt = c.get("prompt") if c.get("prompt") in POLICIES else ("names" if titled else "recent")
    return {"id": cid, "label": label, "titled": titled, "prompt": prompt,
            "help": re.sub(r"\s+", " ", str(c.get("help") or "")).strip()[:200]}


def categories() -> list[dict]:
    """Every category, built-in first: {id, label, titled, prompt, help, builtin}."""
    with _lock:
        custom = [c for c in map(_norm_cat, _read()[0]) if c]
    out = [{"id": i, "label": lab, "titled": t, "prompt": p, "help": h, "builtin": True} for i, lab, t, p, h in BUILTIN]
    seen = set(KINDS)
    for c in custom:
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append({**c, "builtin": False})
    return out


def _cat_map() -> dict[str, dict]:
    return {c["id"]: c for c in categories()}


def kind_of(kind, cats: dict | None = None) -> str:
    """A category id from an id, an alias or a label ("Work & education" -> work); "" if there's none."""
    cats = cats if cats is not None else _cat_map()
    k = re.sub(r"\s+", " ", str(kind or "")).strip().lower()
    if not k:
        return ""
    k = KIND_ALIASES.get(k, k)
    if k in cats:
        return k
    for c in cats.values():
        if c["label"].lower() == k or _slug(c["label"]) == _slug(k):
            return c["id"]
    return ""


def label_of(kind: str) -> str:
    c = _cat_map().get(kind)
    return c["label"] if c else kind


def add_category(label: str, titled: bool = True, prompt: str = "", help: str = "") -> tuple[dict | None, bool]:
    """Make a category (or find the one with that name). Returns (category, created)."""
    label = re.sub(r"\s+", " ", str(label or "")).strip()[:40]
    if not label:
        return None, False
    with _lock:
        cats = _cat_map()
        found = kind_of(label, cats)
        if found:
            return cats[found], False
        custom, entries = _read()
        if len(custom) >= MAX_CATEGORIES:
            return None, False
        cid = _slug(label)
        while cid in cats:
            cid = cid[:28] + "-" + uuid4().hex[:3]
        cat = _norm_cat({"id": cid, "label": label, "titled": titled, "prompt": prompt, "help": help})
        _write(custom + [cat], entries)
        log.info("new brain category: %s", label)
        return {**cat, "builtin": False}, True


def edit_category(cid: str, **changes) -> dict | None:
    """Rename / re-describe / change the prompt policy of the user's own category (not a built-in one)."""
    with _lock:
        custom, entries = _read()
        for i, c in enumerate(custom):
            if str(c.get("id")) == cid:
                new = _norm_cat({**c, **{k: v for k, v in changes.items() if v is not None}, "id": cid})
                if not new:
                    return None
                custom[i] = new
                _write(custom, entries)
                return {**new, "builtin": False}
    return None


def remove_category(cid: str) -> tuple[bool, int]:
    """Delete the user's own category; its entries move to Notes. Returns (removed, entries moved)."""
    with _lock:
        custom, entries = _read()
        left = [c for c in custom if str(c.get("id")) != cid]
        if len(left) == len(custom):
            return False, 0
        moved = 0
        for e in entries:
            if isinstance(e, dict) and e.get("kind") == cid:
                e["kind"] = "note"
                if e.get("title"):
                    e["text"] = f'{e["title"]}: {e.get("text") or ""}'.strip(": ")
                    e["title"] = ""
                moved += 1
        _write(left, entries)
        return True, moved


# ------------------------------------------------------------ entries
def guess_kind(text: str) -> str:
    """'The user's sister is Sara.' -> person. Used for voice facts, learned facts and old entries."""
    t = text or ""
    for kind, rx in (("rule", _RULE), ("person", _PERSON), ("me", _ME), ("project", _PROJECT),
                     ("preference", _PREF)):
        if rx.search(t):
            return kind
    return "note"


def _clean(text: str, n: int = FACT_CHARS) -> str:
    t = str(text or "").replace("\r\n", "\n")
    t = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:n].rstrip()


def _norm(f: dict, now: float = 0, cats: dict | None = None) -> dict | None:
    if not isinstance(f, dict):
        return None
    cats = cats if cats is not None else _cat_map()
    kind = kind_of(f.get("kind"), cats) or guess_kind(str(f.get("text") or ""))
    long = cats[kind]["titled"]
    text = _clean(f.get("text") or "", LONG_CHARS if long else FACT_CHARS)
    title = _clean(f.get("title") or "", 80).replace("\n", " ") if long else ""
    if not long and f.get("title") and not text.lower().startswith(str(f["title"]).lower()):
        text = _clean(f'{f["title"]}: {text}', FACT_CHARS)        # moved into an untitled category: keep the name
    if not text and not title:
        return None
    out = {"id": str(f.get("id") or uuid5(NAMESPACE_OID, text or title)), "kind": kind, "title": title,
           "text": text, "ts": f.get("ts") or now}
    if f.get("learned"):
        out["learned"] = True
    if kind == "project" and f.get("path"):
        out["path"] = _clean(f["path"], 260).replace("\n", " ")
    if f.get("source"):
        out["source"] = str(f["source"])[:40]
    return out


def load() -> list[dict]:
    with _lock:
        cats = _cat_map()
        return [f for f in (_norm(e, 0, cats) for e in _read()[1]) if f]


def _key(f: dict, cats: dict) -> tuple:
    """Two entries are the same thing: a titled category by its title, the rest by text."""
    if cats.get(f["kind"], {}).get("titled") and f["title"]:
        return f["kind"], f["title"].lower()
    return "text", f["text"].lower()


def save(facts: list[dict]) -> list[dict]:
    with _lock:
        cats = _cat_map()
        out, seen, now = [], set(), time.time()
        for raw in facts:
            f = _norm(raw, now, cats)
            if f and _key(f, cats) not in seen:
                seen.add(_key(f, cats))
                out.append(f)
        out = out[-MAX_FACTS:]
        _write([c for c in map(_norm_cat, _read()[0]) if c], out)
        return out


def upsert(entry: dict) -> tuple[list[dict], dict | None]:
    """Add or change one entry (from /admin, the model or the Box). Same id, or same category + title, replaces it.
    Changing an entry's category keeps its id."""
    with _lock:
        cats = _cat_map()
        new = _norm({**entry, "id": entry.get("id") or str(uuid4()), "ts": time.time()}, 0, cats)
        if not new:
            return load(), None
        facts = load()
        for i, f in enumerate(facts):
            if f["id"] == new["id"] or _key(f, cats) == _key(new, cats):
                new["id"] = f["id"]
                if f.get("source") and not new.get("source"):
                    new["source"] = f["source"]
                facts[i] = new
                break
        else:
            facts.append(new)
        return save(facts), new


def import_brain(data) -> tuple[int | None, int, int]:
    """Merge an exported Brain (/admin → Brain → Export, or a raw memory.json) into this one: the user's categories
    by name, entries by id or category + title / text. Nothing here is deleted; a backup is made first.
    Returns (added, updated, categories made); added None = no entries in it."""
    cats_in, ents = ((data.get("categories") or [], data.get("entries")) if isinstance(data, dict) else ([], data))
    if not isinstance(ents, list) or not any(isinstance(e, dict) for e in ents):
        return None, 0, 0
    with _lock:
        backup("before-import")
        made = 0
        for c in cats_in if isinstance(cats_in, list) else []:
            if isinstance(c, dict) and c.get("label") and not c.get("builtin"):
                made += add_category(str(c["label"]), c.get("titled") is not False, str(c.get("prompt") or ""),
                                     str(c.get("help") or ""))[1]
        cats = _cat_map()
        facts = load()
        index = {f["id"]: i for i, f in enumerate(facts)}
        keys = {_key(f, cats): i for i, f in enumerate(facts)}
        added = updated = 0
        for raw in ents[:MAX_FACTS]:
            f = _norm(raw, time.time(), cats) if isinstance(raw, dict) else None
            if not f:
                continue
            i = index.get(f["id"], keys.get(_key(f, cats)))
            if i is None:
                facts.append(f)
                index[f["id"]] = keys[_key(f, cats)] = len(facts) - 1
                added += 1
            elif (facts[i]["text"], facts[i]["title"], facts[i]["kind"]) != (f["text"], f["title"], f["kind"]):
                facts[i] = {**f, "id": facts[i]["id"]}
                updated += 1
        save(facts)
        log.info("brain import: %d added, %d updated, %d categories", added, updated, made)
        return added, updated, made


def find_same(entry: dict) -> dict | None:
    """The saved entry an upsert of `entry` would replace (same id, or same category + title / text)."""
    with _lock:
        cats = _cat_map()
        new = _norm({**entry, "id": entry.get("id") or "-"}, 0, cats)
        if not new:
            return None
        return next((f for f in load() if f["id"] == new["id"] or _key(f, cats) == _key(new, cats)), None)


# One value at a time (2026-12-05): "The user lives in Jeddah" replaces "The user lives in Riyadh" instead of both
# riding in the prompt and contradicting each other. Family, friends, likes can have many values: not here.
_ONE = re.compile(
    r"^the user's (favou?rite [a-z ]{2,30}?|car|job|job title|city|age|birthday|phone number|phone|email|"
    r"email address|address|name|full name|nickname|nationality|employer|company|school|university|major|religion|"
    r"timezone|time zone|gpu|cpu|pc|laptop|phone model|main language|native language|height|weight|blood type|"
    r"wife|husband|partner|wife's name|husband's name) (?:is|are|was)\b|"
    r"^the user (lives in|lives at|works at|works as|works for|is from|was born in|was born on|studies at|"
    r"drives|is (?:a )?\d+[- ]years?[- ]old\b|is \d+\b)", re.I)
_SUBJECT_SAME = {"phone": "phone number", "email address": "email", "time zone": "timezone", "company": "employer",
                 "works for": "works at", "lives at": "lives in", "wife's name": "wife", "husband's name": "husband"}


def subject(text: str) -> str:
    """'The user lives in Riyadh.' -> 'lives in'; '' for facts that can have many values."""
    m = _ONE.match((text or "").strip())
    if not m:
        return ""
    key = (m.group(1) or m.group(2) or "").lower()
    key = "age" if re.match(r"^is (?:a )?\d", key) else key
    return _SUBJECT_SAME.get(key, key)


def same_as(text: str, facts: list[dict]) -> dict | None:
    """The saved untitled fact this one updates: the same one-value subject, or nearly the same words."""
    key = subject(text)
    t = (text or "").lower().strip(" .")
    for f in reversed(facts):
        if f["title"]:
            continue
        if key and subject(f["text"]) == key:
            return f
        if difflib.SequenceMatcher(None, t, f["text"].lower().strip(" .")).ratio() >= 0.92:
            return f
    return None


def remember_fact(text: str, *, learned: bool = False, kind: str = "", title: str = "") -> tuple[list[dict], bool]:
    """Add a third-person fact (voice, learned or the model). A titled entry with a known title gets its text
    replaced; an untitled fact replaces the one it updates (same_as: "lives in Jeddah" for "lives in Riyadh").
    Returns (all entries, changed)."""
    text = _clean(text, LONG_CHARS)
    kind = kind_of(kind) or guess_kind(text)
    with _lock:
        facts = load()
        title_l = _clean(title, 80).lower()
        if not text or any(f["text"].lower() == text.lower() and (not title_l or f["title"].lower() == title_l)
                           for f in facts):
            return facts, False
        titled = _cat_map().get(kind, {}).get("titled")
        old = same_as(text, facts) if not title_l and not titled else None
        entry = {"kind": kind, "title": title, "text": text, "learned": learned}
        if old:
            entry["id"] = old["id"]
            if kind == "note" and old["kind"] != "note":
                entry["kind"] = old["kind"]          # a guess of "note" doesn't move it out of its category
            log.info("brain: updated %r -> %r", old["text"][:80], text[:80])
        facts, new = upsert(entry)
        return facts, bool(new)


def forget_id(fact_id: str) -> tuple[list[dict], bool]:
    with _lock:
        facts = load()
        remaining = [f for f in facts if f["id"] != fact_id]
        if len(remaining) == len(facts):
            return facts, False
        return save(remaining), True


def _person(text: str) -> str:
    """'my car is a Camry' -> 'The user's car is a Camry' (so the brain reads it right later)."""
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
    """'My name is Sam. I live in Riyadh.' -> 'The user's name is Sam. The user lives …' — only sentences that
    start with I / my (typed in /admin); "Always call me Sam" stays as it is."""
    out = []
    for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        if re.match(r"^(?:i|i'm|i am|my)\b", s, re.I):
            s = _person(s)             # also "I live" -> "The user lives"
        out.append(s)
    return " ".join(out)


def add(text: str) -> str:
    fact = _person(text)
    old = same_as(fact, load())
    if not remember_fact(fact)[1]:
        return "I already remember that."
    log.info("remembered: %s", fact)
    if old and subject(fact) and old["text"].lower().strip(" .") != fact.lower().strip(" ."):
        return "Okay, updated. Before, I had: " + _you(old["text"])
    return "Okay, I'll remember that."


def add_fact(fact: str) -> bool:
    """A fact already in the third person ("The user …", from learn.py). False if it was known."""
    return remember_fact(fact or "", learned=True)[1]


def _words(s: str) -> set[str]:
    return set(re.findall(r"\w{3,}", (s or "").lower())) - {"that", "the", "about", "user", "their", "this"}


def forget(text: str) -> str:
    facts = load()
    if not facts:
        return "I don't remember anything yet."
    q = _person(text).lower()
    words = _words(text)
    scored = []
    for f in facts:
        hay = (f["title"] + " " + f["text"]).lower()
        overlap = len(words & _words(hay)) + (2 if f["title"] and f["title"].lower() in text.lower() else 0)
        scored.append((overlap + difflib.SequenceMatcher(None, q, f["text"].lower()).ratio(), f))
    score, best = max(scored, key=lambda x: x[0])
    if score < 1.0:
        return "I couldn't find that in my memory."
    if not forget_id(best["id"])[1]:
        return "I couldn't find that in my memory."
    log.info("forgot: %s", best["title"] or best["text"])
    return "Forgotten: " + (f'"{best["title"]}" from {label_of(best["kind"])}' if best["title"] else best["text"])


def forget_all() -> str:
    with _lock:
        n = len(load())
        if n:
            backup("before-forget-all")
        save([])
    return (f"I forgot all {n} things I remembered. If that was a mistake, say: restore your brain."
            if n else "My memory was already empty.")


def _you(s: str) -> str:
    return re.sub(r"\bThe user\b", "You", re.sub(r"\bThe user is\b", "You are", re.sub(r"\bThe user's", "Your", s)))


def recall() -> str:
    facts = load()
    if not facts:
        return "I don't remember anything yet. Say: remember that, and then the thing."
    plain = [f for f in facts if not f["title"]]
    titled = [f for f in facts if f["title"]]
    parts = [_you(f["text"]) for f in plain[-5:]]
    for c in categories():
        names = [f["title"] for f in titled if f["kind"] == c["id"]]
        if names:
            parts.append(f'{c["label"]}: ' + ", ".join(names[:8]) + ("…" if len(names) > 8 else "") + ".")
    shown = min(5, len(plain)) + len(titled)
    more = f" And {len(facts) - shown} more on the Brain page." if len(facts) > shown else ""
    return " ".join(parts) + more


def summary() -> str:
    """'Your Brain has 3 categories with things in them: Projects (4), My skills (12) …' (the `categories` tool)."""
    facts = load()
    rows = [(c["label"], sum(1 for f in facts if f["kind"] == c["id"]), c["builtin"]) for c in categories()]
    used = [f"{lab} ({n})" for lab, n, _b in rows if n]
    empty_own = [lab for lab, n, b in rows if not n and not b]
    out = (f"My Brain has {len(facts)} things in {len(used)} categories: " + ", ".join(used) + ".") if used else \
        "My Brain is empty so far."
    if empty_own:
        out += " Empty categories you made: " + ", ".join(empty_own) + "."
    return out


# ------------------------------------------------------------ recall (search), after Mila's search_memory
# Ranking (2026-12-05): words are compared stemmed ("brothers" = "brother") and fuzzily ("discrod" = "discord",
# misheard speech), titles count most; brainvec.py adds the meaning ("my mic app" finds Safi) when Bionic's
# embedding model is there. The same ranking answers `memory recall` and picks what rides with each question
# (relevant_hint), so Jarvis knows it without a tool call.
_STOP = set("""a an the and or but of to in on at for from by with about into over under is are was were be been
being am do does did done have has had i me my mine myself you your yours we our us it its this that these those
there here what which who whom whose when where why how can could would should will shall may might must please
jarvis hey okay ok tell know say said show give get got some any all just also than then them they their theirs he
she him her his hers not no yes up down out off again more most very really much many one thing things user users
remember recall memory brain open close play start stop set turn run launch go use want need put make let lets
pause resume switch click press type search find look""".split())
SEM_Z = 2.75            # a meaning match alone counts when it stands this far above the rest (nomic: 2.8-3.5 real,
SEM_MIN = 0.58          #   <= 2.5 noise, measured on the user's Brain 2026-12-05) and its cosine is at least this
HINT_CHARS = 700        # what rides with one question (relevant_hint)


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
            w = _stem(w)
            if w not in out:
                out.append(w)
    return out


# short forms people say -> the word a Brain entry has (live 2026-12-05: "my mic app" didn't find "microphone")
SAME_WORD = {"mic": "microphone", "mics": "microphone", "cam": "camera", "webcam": "camera", "pc": "computer",
             "bro": "brother", "sis": "sister", "mom": "mother", "mum": "mother", "mama": "mother", "dad": "father",
             "baba": "father", "uni": "university", "college": "university", "vid": "video", "pic": "picture",
             "photo": "picture", "job": "work", "repo": "github", "repos": "github", "gf": "girlfriend",
             "bf": "boyfriend", "wifey": "wife", "hubby": "husband", "kid": "child", "kids": "child", "son": "child",
             "daughter": "child", "car": "car", "phd": "doctorate", "msc": "master", "bsc": "bachelor"}
# how to answer, not what about: left out of the meaning ("tell me about my mic app in one sentence" lost Safi)
ANSWER_STYLE = re.compile(r"\b(?:in (?:one|two|three|a few|\d+) (?:sentences?|words?|lines?)|in short|briefly|"
                          r"quickly|short(?:ly)?|please|for me|can you|could you|would you|tell me(?: about)?|"
                          r"explain(?: to me)?|real quick|in detail|in english|in arabic)\b", re.I)


def core_query(text: str) -> str:
    """'Tell me about my mic app in one sentence, please.' -> 'my mic app' (+ 'microphone'): what the meaning search
    embeds."""
    t = re.sub(r"\s+", " ", ANSWER_STYLE.sub(" ", text or "")).strip(" ,.!?")
    extra = [SAME_WORD[w] for w in re.findall(r"[a-z]+", t.lower()) if w in SAME_WORD and SAME_WORD[w] != w]
    return (t + (" (" + " ".join(dict.fromkeys(extra)) + ")" if extra else "")) or (text or "")


def _vocab_map(qterms: list[str], vocab: set[str]) -> dict[str, set[str]]:
    """Each query word -> the Brain's words it matches: itself, its usual long form (SAME_WORD), and close spellings
    for words of 4+ letters."""
    out = {}
    for q in qterms:
        near = {q} if q in vocab else set()
        if SAME_WORD.get(q) in vocab:
            near.add(SAME_WORD[q])
        if len(q) >= 4:
            near |= set(difflib.get_close_matches(q, [v for v in vocab if abs(len(v) - len(q)) <= 2], 3,
                                                  0.84 if len(q) >= 5 else 0.88))
        out[q] = near
    return out


def rank(query: str, facts: list[dict] | None = None, vec: dict[str, float] | None = None,
         cats: dict | None = None, loose: bool = False) -> list[tuple[float, dict, str]]:
    """Entries for a question, best first: (score, entry, why). why: "words" / "meaning" / "both". `vec`: entry id ->
    cosine from brainvec (None = words only). An entry needs a real word match, or a meaning match that stands out.
    loose: any word match counts (the user ASKED to look something up: `memory recall`)."""
    facts = load() if facts is None else facts
    if not facts:
        return []
    cats = cats if cats is not None else _cat_map()
    q = terms(query)
    fterms = {f["id"]: (set(terms(f["title"])), set(terms(f["text"]))) for f in facts}
    vocab = set().union(*(a | b for a, b in fterms.values())) if fterms else set()
    near = _vocab_map(q, vocab)
    title_l = (query or "").lower()
    z = {}
    if vec:
        vals = [vec[f["id"]] for f in facts if f["id"] in vec]
        if len(vals) >= 8:                      # a z-score needs a crowd to stand out from
            m = sum(vals) / len(vals)
            sd = (sum((x - m) ** 2 for x in vals) / len(vals)) ** 0.5 or 1.0
            z = {i: (c - m) / sd for i, c in vec.items()}
    out = []
    for f in facts:
        tt, xt = fterms[f["id"]]
        label = cats.get(f["kind"], {}).get("label", f["kind"]).lower()
        kw, hits = 0.0, 0
        for w in q:
            m = near.get(w) or set()
            exact = w in tt or w in xt
            if m & tt:
                kw += 6 if w in tt or len(tt) <= 2 else 4       # a short title is a name: misheard still counts
            if m & xt:
                kw += 3 if w in xt else 2
            if m & (tt | xt):
                hits += 1
            if w in label and not exact:
                kw += 1
        if f["title"] and len(f["title"]) >= 3 and re.search(r"\b" + re.escape(f["title"].lower()) + r"\b", title_l):
            kw += 8                             # the entry's whole name was said ("my project Safi")
        sem = z.get(f["id"], 0.0)
        strong_sem = sem >= SEM_Z and (vec or {}).get(f["id"], 0) >= SEM_MIN
        if kw >= 6 or hits >= 2 or strong_sem or (hits and sem >= SEM_Z - 0.25) or (loose and kw > 0):
            why = "both" if kw and strong_sem else ("meaning" if not kw else "words")
            out.append((kw + max(0.0, sem - 1.5) * 4, f, why))
    out.sort(key=lambda r: (-r[0], -(r[1].get("ts") or 0)))
    return out


def search(query: str, limit: int = 8, vec: dict[str, float] | None = None) -> str:
    """The `memory recall` tool: entries matching a keyword (or a category's name: "my skills", "work"), with a
    skill's full steps. Empty = a short list. vec: meaning scores from brainvec (optional)."""
    facts = load()
    cats = _cat_map()
    whole = kind_of(query, cats)
    if whole:                                   # "work", "my skills", "CV": the whole category
        rows = [(1, f) for f in facts if f["kind"] == whole]
        if not rows:
            return f"Nothing in {cats[whole]['label']} yet."
    else:
        if not terms(query):
            return recall()
        rows = [(s, f) for s, f, _w in rank(query, facts, vec, cats, loose=True)]
        if not rows:
            return f"Nothing in my memory about '{query}'."
    out, budget = [], 3000
    for _s, f in rows[:max(1, limit if not whole else 25)]:
        line = f"[{cats[f['kind']]['label']}] " + (f'{f["title"]}: ' if f["title"] else "") + f["text"] + \
               (f' (folder: {f["path"]})' if f.get("path") else "")
        if budget - len(line) < 0 and out:
            break
        out.append(line[:budget])
        budget -= len(line)
    more = f"\n(+{len(rows) - len(out)} more)" if len(rows) > len(out) else ""
    return "\n".join(out) + more


def relevant_hint(text: str, vec: dict[str, float] | None = None, limit: int = 4,
                  budget: int = HINT_CHARS) -> str:
    """What the Brain knows about this question, to go WITH it (like the manual hint): "" when nothing stands out.
    Entries already in every prompt in full (about me, rules) are left out. A small local model rarely calls
    `memory recall` by itself; with this it just knows ("what's my brother's name", "open my mic app's folder")."""
    facts = load()
    if not facts or len(terms(text)) == 0:
        return ""
    cats = _cat_map()
    rows = [(s, f) for s, f, _w in rank(text, facts, vec, cats)
            if cats.get(f["kind"], {}).get("prompt") != "always"]
    if not rows:
        return ""
    top = rows[0][0]
    out, used = [], 0
    for s, f in rows[:limit]:
        if s < top * 0.45:                      # far behind the best match: noise
            break
        line = (f'{f["title"]}: ' if f["title"] else "") + _first(f["text"], 260) + \
               (f' (folder: {f["path"]})' if f.get("path") else "")
        line = f"[{cats[f['kind']]['label']}] {line}"
        if used + len(line) > budget and out:
            break
        out.append(line[:budget])
        used += len(line)
    return " | ".join(out)


# ------------------------------------------------------------ the prompt block
def _first(text: str, n: int) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


_FILLER = re.compile(r"^A project in .+\.?$")       # find_projects' text when a folder has no README


def _fixed(cats: list[dict], by: dict, sumlen: int, many: int) -> tuple[list[str], list[str], list[dict]]:
    """for_prompt's lines for the always / summary / names categories, the index, and the pool for "recent"."""
    lines: list[str] = []
    index: list[str] = []
    pool: list[dict] = []
    for c in cats:
        items, pol = by[c["id"]], c["prompt"]
        if not items:
            continue
        if pol == "always":
            head = {"me": "About the user", "rule": "Rules the user set (ALWAYS follow)"}.get(c["id"], c["label"])
            lines.append(f"{head}: " + " ".join(
                (f["title"] + ": " if f["title"] else "") + _first(f["text"], 200) for f in items[-20:]))
        elif pol == "summary":
            def one(f):
                text = "" if _FILLER.match(f["text"] or "") or not sumlen else f["text"]
                return f["title"] + (": " + _first(text, sumlen).rstrip(".") if text else "")
            sep = "; " if sumlen else ", "
            lines.append(f'{c["label"]}: ' + sep.join(one(f) for f in items[-12:]) + ".")
            index += [f["title"] for f in items[:-12]]
        elif pol == "names":
            head = ("Skills the user taught you (when one is asked for, memory recall with its name for the steps, "
                    "then do them with your tools)") if c["id"] == "skill" else c["label"]
            if c["id"] == "skill":
                shown = items[-30:]                     # taught skills: every name, always
            else:                                       # the newest names within ~28 chars a name: short names all fit
                shown, room = [], many * 28
                for f in reversed(items[-30:]):
                    n = len(f["title"] or _first(f["text"], 40)) + 2
                    if shown and n > room:
                        break
                    shown.insert(0, f)
                    room -= n
            more = len(items) - len(shown)
            lines.append(f"{head}: " + ", ".join(f["title"] or _first(f["text"], 40) for f in shown)
                         + (f" (+{more} more: memory recall \"{c['label']}\")" if more else "") + ".")
        elif pol == "recent":
            pool += items
        else:
            index += [f["title"] or " ".join(f["text"].split()[:4]) for f in items]
    return lines, index, pool


def for_prompt(budget: int = PROMPT_CHARS) -> str:
    """The Brain block for the system prompt ("" when empty), by each category's policy (see the module doc). The
    remaining names go in an index, so Jarvis recalls them instead of saying he doesn't know (Mila's lesson)."""
    facts = load()
    if not facts:
        return ""
    cats = categories()
    by = {c["id"]: [f for f in facts if f["kind"] == c["id"]] for c in cats}
    # the fixed part shrinks until it leaves room in the budget (2026-12-05: the user's Brain made a 3.3k block,
    # ~850 tokens in every request; Groq's free plan has 8k a minute). The details come with each question anyway
    # (relevant_hint), so: project lines get shorter, then names only; long name lists show the newest few.
    for sumlen, many in ((90, 30), (45, 16), (0, 10), (0, 6)):
        lines, index, pool = _fixed(cats, by, sumlen, many)
        if sum(len(x) + 1 for x in lines) <= budget * 0.8:
            break
    used = sum(len(x) + 1 for x in lines)
    shown = []
    for f in sorted(pool, key=lambda f: f["ts"], reverse=True):
        line = (f["title"] + ": " if f["title"] else "") + _first(f["text"], 160)
        if used + len(line) + 1 <= budget:
            shown.append(line)
            used += len(line) + 1
        else:
            index.append(f["title"] or " ".join(f["text"].split()[:4]))
    if shown:
        lines.append("Also about the user: " + " ".join(s if s.endswith(".") else s + "." for s in shown))
    if index:
        names = ", ".join(index[:25]) + (f" (+{len(index) - 25} more)" if len(index) > 25 else "")
        lines.append("Also remembered (memory recall with a keyword or a category name before saying you don't "
                     "know): " + names + ".")
    return "\n".join(lines)


# ------------------------------------------------------------ projects from the projects folder
def _readme_line(folder: Path) -> str:
    """The first plain paragraph of a project's README / CLAUDE.md (no headings, badges, code or HTML)."""
    for name in ("README.md", "readme.md", "README.txt", "README", "CLAUDE.md", "AGENTS.md"):
        p = folder / name
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")[:6000] if p.is_file() else ""
        except OSError:
            raw = ""
        if not raw:
            continue
        raw = re.sub(r"^---\n.*?\n---\n", "", raw, flags=re.S)
        raw = re.sub(r"```.*?```", "", raw, flags=re.S)
        para: list[str] = []
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                if para:
                    break
                continue
            if s.startswith(("#", "<", "!", "[!", "|", ">", "-->", "<!--")) or re.match(r"^\[!\[", s):
                if para:
                    break
                continue
            para.append(s)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", " ".join(para))
        text = re.sub(r"[*_`]{1,3}", "", text).strip()
        if len(text) >= 12:
            return _first(text, 300)
    return ""


def find_projects(root: Path | None = None) -> tuple[list[dict], list[str]]:
    """Add each folder in the projects folder (config.PROJECTS_DIR) that the Brain doesn't know yet, with the
    first paragraph of its README as the description. Returns (all entries, names added)."""
    if root is None:
        from agent_runner import DEFAULT_CWD
        root = PROJECTS_ROOT or DEFAULT_CWD
    try:
        folders = sorted((p for p in Path(root).iterdir() if p.is_dir() and not p.name.startswith((".", "_"))),
                         key=lambda p: p.name.lower())
    except OSError:
        return load(), []
    known = {f["title"].lower() for f in load() if f["kind"] == "project"}
    added = []
    for p in folders:
        if p.name.lower() in known:
            continue
        upsert({"kind": "project", "title": p.name, "text": _readme_line(p) or f"A project in {p}.", "path": str(p)})
        added.append(p.name)
    if added:
        log.info("projects added to the brain: %s", ", ".join(added))
    return load(), added


def quick(t: str, raw: str = "") -> str | None:
    """Voice commands for the memory. t: lower case, no punctuation, no "hey jarvis"; raw: as heard (keeps the
    capital letters of names for the saved fact)."""
    if RECALL.match(t):
        return recall()
    if FORGET_ALL.match(t):
        return forget_all()
    if RESTORE.match(t):
        return restore()
    m = FORGET.match(t)
    if m:
        return forget(m.group(1))
    m = REMEMBER.match(t)
    if m and not re.match(r"^(?:me|to)\b", m.group(1)):     # "remind me…" is a timer; "remember to…" goes to the LLM
        r = re.sub(r"^\W*(?:hey |ok |okay )?(?:jarvis\W+)?(?:please |can you |could you )?", "", raw or "", flags=re.I)
        mr = re.match(REMEMBER.pattern, r.strip().rstrip(".!?"), re.I) if r else None
        return add(mr.group(1) if mr else m.group(1))
    return None
