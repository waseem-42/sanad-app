"""Jarvis's diary of conversations (2026-12-05): what the user asked and what he answered, kept 60 days on this PC
(sanad/journal.jsonl, gitignored + the GitHub guard), so "what did we talk about yesterday", "what did I ask you
this morning" and "when did I ask you about the router" have an answer. The short-term memory (Brain._memory) only
spans a few minutes.

Only real exchanges: background talk Jarvis didn't catch and typing mode are not kept. The same text is in
hub.log already; this is the searchable, tidy copy. settings.memory.journal = False turns it off; "clear our
conversation history" empties it.
"""
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta

from config import JOURNAL_FILE

log = logging.getLogger("journal")

FILE = JOURNAL_FILE
KEEP_DAYS = 60
MAX_LINES = 20000
_lock = threading.Lock()
_get_settings = None
_written = 0

ASK = re.compile(r"^(?:what|which things?) (?:did|have) (?:we|i) (?:talk(?:ed)? about|discuss(?:ed)?|ask(?:ed)? you"
                 r"(?: about| to do)?|say|said)(?: (today|yesterday|earlier|this morning|this afternoon|this evening|"
                 r"tonight|last night|before))?$|^what did i (?:ask|tell) you (today|yesterday|earlier|this morning|"
                 r"this afternoon|this evening|last night)$")
# "when did I ask you about the router" / "did we talk about Deadlock last week": a topic in the diary, answered in
# code so every brain gets it right (Groq said "I'm not sure when you asked" without looking, eval 2026-12-05)
TOPIC = re.compile(r"^(?:when|what day|what time) did (?:i|we) (?:ask you about|talk about|discuss|mention|say "
                   r"anything about)\s+(.+?)$|^(?:did|have) (?:we|i) (?:ever )?(?:talk(?:ed)? about|discuss(?:ed)?|"
                   r"mention(?:ed)?|ask(?:ed)? you about)\s+(.+?)(?:\s+(today|yesterday|last week|this week|before|"
                   r"earlier))?$")
SPAN_WORDS = {"last week": "7 days", "this week": "7 days", "before": "", "earlier": "today"}
CLEAR = re.compile(r"^(?:clear|delete|erase|forget) (?:our|my|the) (?:conversation|chat)(?:s| history| log)?(?: history)?$")


def configure(get_settings) -> None:
    global _get_settings
    _get_settings = get_settings


def enabled() -> bool:
    try:
        return (_get_settings() if _get_settings else {}).get("memory", {}).get("journal", True) is not False
    except Exception:
        return True


def add(said: str, reply: str, route: str = "") -> None:
    """One exchange. Never raises (a full disk must not break an answer)."""
    global _written
    said, reply = (said or "").strip(), (reply or "").strip()
    if not enabled() or not said or not reply:
        return
    row = {"ts": round(time.time(), 1), "said": said[:600], "reply": reply[:800], "route": route[:12]}
    try:
        with _lock:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            with FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            _written += 1
            if _written % 200 == 1:
                _prune()
    except OSError as e:
        log.info("couldn't write the journal: %s", e)


def _rows() -> list[dict]:
    try:
        lines = FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            r = json.loads(ln)
            if isinstance(r, dict) and r.get("said"):
                out.append(r)
        except ValueError:
            continue
    return out


def _prune() -> None:
    """Drops what's older than KEEP_DAYS (and anything over MAX_LINES). Caller holds _lock."""
    rows = _rows()
    cut = time.time() - KEEP_DAYS * 86400
    keep = [r for r in rows if r.get("ts", 0) >= cut][-MAX_LINES:]
    if len(keep) != len(rows):
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep), encoding="utf-8")
        tmp.replace(FILE)


def clear() -> str:
    with _lock:
        n = len(_rows())
        try:
            FILE.unlink()
        except OSError:
            pass
    return f"Cleared our conversation history ({n} exchanges)." if n else "There was no conversation history."


def _span(when: str, now: datetime | None = None) -> tuple[float, float, str]:
    """'yesterday' -> (start ts, end ts, 'yesterday'). '' = the last 3 days."""
    now = now or datetime.now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    w = (when or "").lower().strip()
    if w in ("yesterday", "last night"):
        y = day - timedelta(days=1)
        a, b = (y, day) if w == "yesterday" else (y.replace(hour=18), day + timedelta(hours=4))
        return a.timestamp(), b.timestamp(), w
    if w in ("today", "earlier", "before"):
        return day.timestamp(), now.timestamp() + 1, "today"
    parts = {"this morning": (4, 12), "this afternoon": (12, 18), "this evening": (17, 24), "tonight": (17, 24)}
    if w in parts:
        h0, h1 = parts[w]
        return (day + timedelta(hours=h0)).timestamp(), (day + timedelta(hours=h1)).timestamp(), w
    m = re.match(r"^(\d{4}-\d{2}-\d{2})$", w)
    if m:
        d = datetime.strptime(m.group(1), "%Y-%m-%d")
        return d.timestamp(), (d + timedelta(days=1)).timestamp(), d.strftime("%A %d %B")
    m = re.match(r"^(?:last |past )?(\d+) days?$", w)
    if m:
        return (day - timedelta(days=int(m.group(1)))).timestamp(), now.timestamp() + 1, f"the last {m.group(1)} days"
    return (day - timedelta(days=3)).timestamp(), now.timestamp() + 1, "the last few days"


WHEN_WORDS = re.compile(r"^(?:today|yesterday|earlier|before|last night|this (?:morning|afternoon|evening)|tonight|"
                        r"\d{4}-\d{2}-\d{2}|(?:last |past )?\d+ days?)$", re.I)


def search(query: str = "", when: str = "", limit: int = 8) -> str:
    """The `memory history` tool and the voice question: exchanges in a time span and/or matching words, newest
    last, each "9:14 PM: you asked …; I said …". The words of the question count like memory.rank (stemmed, fuzzy)."""
    import memory
    q = (query or "").strip()
    if not when and WHEN_WORDS.match(q):
        q, when = "", q
    a, b, label = _span(when)
    if q and not when:
        a = time.time() - KEEP_DAYS * 86400               # a topic: search everything kept
        label = "the last two months"
    rows = [r for r in _rows() if a <= r.get("ts", 0) < b]
    if q:
        words = memory.terms(q)
        if not words:
            q = ""
        else:
            def score(r):
                hay = set(memory.terms(r["said"] + " " + r["reply"]))
                return sum(1 for w in words if w in hay or any(h.startswith(w[:5]) for h in hay if len(w) >= 5))
            rows = [r for r in rows if score(r) >= max(1, (len(words) + 1) // 2)]
    if not rows:
        return f"I have nothing about '{q}' from {label}." if q else f"We didn't talk {('on ' if label[0].isupper() else '') + label}."
    rows = rows[-limit:]
    out = []
    for r in rows:
        t = datetime.fromtimestamp(r["ts"])
        when_s = t.strftime("%I:%M %p").lstrip("0") if t.date() == datetime.now().date() else \
            t.strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
        reply = r["reply"] if len(r["reply"]) <= 160 else r["reply"][:157].rstrip() + "…"
        out.append(f"{when_s}: you said \"{r['said'][:160]}\"; I said \"{reply}\"")
    head = f"From {label} ({len(rows)} shown):"
    return head + "\n" + "\n".join(out)


def recent(query: str = "", limit: int = 40) -> list[dict]:
    """For /admin: the newest exchanges (all 60 days), optionally only those matching words. Newest first."""
    import memory
    rows = _rows()
    words = memory.terms(query) if query.strip() else []
    if words:
        rows = [r for r in rows if set(words) & set(memory.terms(r["said"] + " " + r["reply"]))]
    return [{"ts": r["ts"], "said": r["said"], "reply": r["reply"], "route": r.get("route", "")}
            for r in reversed(rows[-limit:])]


def count() -> int:
    return len(_rows())


def quick(t: str) -> str | None:
    """Voice: "what did we talk about yesterday" / "what did I ask you this morning" / "clear our conversation
    history". t: lower case, no punctuation."""
    if CLEAR.match(t):
        return clear()
    m = TOPIC.match(t)
    if m:
        topic = re.sub(r"^(?:the|my|a|an)\s+", "", (m.group(1) or m.group(2) or "").strip())
        when = m.group(3) or ""
        when = SPAN_WORDS.get(when, when)
        found = search(topic, when, limit=3)
        if found.startswith("From "):
            lines = found.split("\n")[1:]
            return "Yes. " + " ".join(lines[-3:]) if t.startswith(("did", "have")) else " ".join(lines[-3:])
        said_when = {"7 days": " in the last week", "today": " today", "yesterday": " yesterday"}.get(when, "")
        return (f"I don't find {topic} in our conversations{said_when}."
                if t.startswith(("did", "have")) else f"I don't find a time you asked me about {topic}.")
    m = ASK.match(t)
    if not m:
        return None
    when = next((g for g in m.groups() if g), "today")
    rows = [r for r in _rows() if _span(when)[0] <= r.get("ts", 0) < _span(when)[1]]
    rows = [r for r in rows if not ASK.match(re.sub(r"[^\w\s']", "", r["said"].lower()).strip())]
    if not rows:
        return f"We didn't talk {when}." if when not in ("earlier", "before") else "We didn't talk earlier today."
    asks = [r["said"].rstrip(".?! ") for r in rows][-5:]
    n = len(rows)
    lead = f"{n} thing{'s' if n != 1 else ''} {when}" + (", the last ones" if n > 5 else "")
    return f"{lead}: " + "; ".join(f'"{a[:80]}"' for a in asks) + "."
