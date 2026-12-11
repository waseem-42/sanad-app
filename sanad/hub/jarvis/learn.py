"""Jarvis learns lasting facts about the user by himself (idea and prompt from OpenJarvis's memory extractor).

After a conversation with the brain (not quick commands), the exchange waits in a small queue. When Jarvis has been
quiet for a while, one model call reads the queued exchanges and returns facts like "The user plays Deadlock with
friends on weekends". Then, by settings["memory"]["learn"]:
  "ask"  (default) the fact waits for the user: Keep / Skip on the phone, in /admin → Jarvis → Memory, or by voice
         ("keep what you learned" / "skip what you learned")
  "auto" it goes straight into the Me folder (me.py) (the phone shows "Learned: …"); the user said "learn on your own"
  "off"  nothing is queued
Skipped facts are remembered (memory_learn.json "rejected") so the same thing isn't offered again.

The model call: the local model only when it is already loaded and the GPU is not busy (the user games while
using Jarvis), else one short Claude Haiku call, else it waits for a later round. Never blocks an answer.
"""
import difflib
import json
import logging
import re
import secrets
import threading
import time

from jarvis import me
from config import LEARN_FILE, atomic_write_json, read_json

log = logging.getLogger("learn")

FILE = LEARN_FILE
MODES = ("off", "ask", "auto")
IDLE_S = 90               # Jarvis quiet this long → read the queue
MAX_QUEUE = 20
QUEUE_TTL = 3 * 3600      # exchanges older than this are dropped unread
BATCH = 8
MAX_PENDING = 20
MAX_REJECTED = 200
_lock = threading.Lock()

# a fact about the user needs the user talking about themselves
FIRST_PERSON = re.compile(r"\b(i|i'm|im|i've|i'd|i'll|my|me|mine|myself|we|our|us)\b|"
                          r"أنا|انا|عندي|احب|أحب|ابي|أبي|اخوي|أخوي|اختي|أختي|بيتي|شغلي|دوامي|ولدي|بنتي|زوجتي|امي|أمي|ابوي|أبوي",
                          re.I)

PROMPT = (
    "You read exchanges between a user and Jarvis, their voice assistant, and extract durable, long-term facts "
    "about the user. A good fact is stable over time and useful later: preferences, identity, family and friends, "
    "work, school, hobbies, games they play, routines, goals, ongoing projects, their devices, constraints. "
    "Ignore: commands and one-off requests (open X, play Y, set a timer), general-knowledge questions, small talk, "
    "anything Jarvis said, and anything that sounds like other people talking in the room or on a call. "
    "The user's words are speech-to-text and may be misheard: if a fact is unclear or a guess, leave it out. "
    "Never repeat a fact that is already known (listed below). "
    "Write each fact in English, in the third person, starting with \"The user\", under 150 characters. "
    "Respond with ONLY a JSON array of strings, e.g. [\"The user's brother is called Omar.\"]. "
    "If there is nothing worth remembering, respond with []."
)

_queue: list[tuple[float, str, str]] = []
_last_exchange = 0.0
_settings = None          # callable -> settings dict (server sets it); tests leave it None
_save_settings = None
_on_change = None         # callable(), any thread: the waiting list or the mode changed (phone + /admin refresh)


def configure(get_settings, save_settings, on_change=None) -> None:
    global _settings, _save_settings, _on_change
    _settings, _save_settings, _on_change = get_settings, save_settings, on_change


def _changed() -> None:
    if _on_change:
        try:
            _on_change()
        except Exception:
            log.debug("on_change failed", exc_info=True)


def mode() -> str:
    try:
        m = (_settings() if _settings else {}).get("memory", {}).get("learn", "ask")
    except Exception:
        m = "ask"
    return m if m in MODES else "ask"


def set_mode(m: str) -> None:
    if m not in MODES or not _settings:
        return
    s = _settings()
    s.setdefault("memory", {})["learn"] = m
    if _save_settings:
        _save_settings(s)
    if m == "off":
        _queue.clear()
    _changed()


# ------------------------------------------------------------------ state file
def _load() -> dict:
    data = read_json(FILE, {}, dict)            # damaged = <name>.bad + a logged error
    try:
        return {"pending": [p for p in data.get("pending") or [] if isinstance(p, dict) and p.get("text")],
                "rejected": [str(r) for r in data.get("rejected") or []]}
    except TypeError:                           # "pending" / "rejected" not lists
        log.error("%s: unexpected contents, ignoring them", FILE.name)
        return {"pending": [], "rejected": []}


def _save(data: dict) -> None:
    data = {"pending": data["pending"][-MAX_PENDING:], "rejected": data["rejected"][-MAX_REJECTED:]}
    with _lock:
        atomic_write_json(FILE, data, indent=2, ensure_ascii=False)


def pending() -> list[dict]:
    return _load()["pending"]


# ------------------------------------------------------------------ queue
def note(said: str, reply: str) -> bool:
    """Called after every brain answer. True when the exchange was queued for learning."""
    global _last_exchange
    _last_exchange = time.time()
    said = (said or "").strip()
    if mode() == "off" or len(said.split()) < 4 or not FIRST_PERSON.search(said):
        return False
    now = time.time()
    _queue[:] = [q for q in _queue if now - q[0] < QUEUE_TTL][-(MAX_QUEUE - 1):]
    _queue.append((now, said[:600], (reply or "")[:400]))
    return True


def ready(now: float | None = None) -> bool:
    now = now or time.time()
    return bool(_queue) and mode() != "off" and now - _last_exchange >= IDLE_S


def take_batch() -> list[tuple[float, str, str]]:
    batch = _queue[:BATCH]
    del _queue[:BATCH]
    return batch


def put_back(batch: list) -> None:
    _queue[:0] = batch
    del _queue[MAX_QUEUE:]


def build_prompt(batch: list) -> tuple[str, str]:
    """(system, user) messages for the extraction call."""
    known = [f["text"] for f in me.load()] + [p["text"] for p in pending()]
    system = PROMPT + ("\nAlready known: " + " ".join(known[-40:]) if known else "")
    lines = []
    for _, said, reply in batch:
        lines.append(f"User: {said}")
        if reply:
            lines.append(f"Jarvis: {reply}")
    return system, "\n".join(lines)


# ------------------------------------------------------------------ parsing (pure)
def parse(content: str) -> list[str]:
    """Model output -> clean, deduped facts. Never raises."""
    if not content or not content.strip():
        return []
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
    raw: list = []
    m = re.search(r"\[.*\]", content, re.S)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                raw = parsed
        except ValueError:
            pass
    if not raw and not m:
        raw = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln) for ln in content.splitlines() if ln.strip()]
    out, seen = [], set()
    for item in raw:
        fact = re.sub(r"\s+", " ", str(item)).strip().strip("\"'").strip()
        if not fact or fact.lower() in ("[]", "none", "n/a", "null"):
            continue
        if not re.match(r"the user\b", fact, re.I):      # not about the user (or the model ignored the format)
            continue
        fact = fact[:1].upper() + fact[1:]
        if not fact.endswith((".", "!", "?")):
            fact += "."
        if len(fact) > 200 or fact.lower() in seen:
            continue
        seen.add(fact.lower())
        out.append(fact)
    return out[:6]


def _similar(a: str, b: str) -> bool:
    a, b = a.lower().rstrip("."), b.lower().rstrip(".")
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.82


def offer(facts: list[str]) -> list[dict]:
    """New facts from the model -> pending (mode ask) or memory (mode auto). Returns the new items."""
    if not facts:
        return []
    data = _load()
    known = [f["text"] for f in me.load()] + [p["text"] for p in data["pending"]] + data["rejected"]
    new = []
    for f in facts:
        if any(_similar(f, k) for k in known):
            continue
        known.append(f)
        new.append({"id": secrets.token_hex(4), "text": f, "ts": time.time()})
    if not new:
        return []
    if mode() == "auto":
        for item in new:
            me.add_fact(item["text"])
            log.info("learned (saved): %s", item["text"])
    else:
        data["pending"] += new
        _save(data)
        for item in new:
            log.info("learned (waiting for the user): %s", item["text"])
    _changed()
    return new


def decide(fid: str, keep: bool) -> int:
    """Keep / skip one waiting fact (fid "all" = every one). Returns how many were handled."""
    data = _load()
    hit = [p for p in data["pending"] if fid == "all" or p["id"] == fid]
    if not hit:
        return 0
    for p in hit:
        if keep:
            me.add_fact(p["text"])
        else:
            data["rejected"].append(p["text"])
        log.info("learned fact %s: %s", "kept" if keep else "skipped", p["text"])
    data["pending"] = [p for p in data["pending"] if p not in hit]
    _save(data)
    _changed()
    return len(hit)


# ------------------------------------------------------------------ voice
LEARN_AUTO = re.compile(r"^(?:you can |go ahead and )?(?:learn|save|remember|keep) (?:things |stuff |what you learn |facts )?"
                        r"(?:on your own|by yourself|yourself|without asking(?: me)?|automatically)$|"
                        r"^(?:don't|do not|no need to) ask (?:me )?(?:before|first|to keep|to save)\b.*$")
LEARN_ASK = re.compile(r"^ask (?:me )?(?:first|before (?:you )?(?:remember|save|keep|learn)\w*\b.*)$")
LEARN_OFF = re.compile(r"^(?:stop learning|don't learn(?: anything)?(?: about me)?|turn off learning|"
                       r"stop learning about me)$")
LEARN_LIST = re.compile(r"^what (?:did|have) you (?:learn|learned|learnt)(?: about me)?(?: today| lately)?$")
LEARN_KEEP = re.compile(r"^(?:keep|save|accept) (?:what|everything|all) (?:you(?:'ve)? )?(?:learned|learnt|learn)$")
LEARN_SKIP = re.compile(r"^(?:skip|forget|reject|drop) (?:what|everything|all) (?:you(?:'ve)? )?(?:learned|learnt|learn)$")


def quick(t: str) -> str | None:
    """t: lower case, no punctuation, no "hey jarvis" (brain.quick's normal form)."""
    if LEARN_AUTO.match(t):
        set_mode("auto")
        return "Okay. When I learn something about you, I'll keep it without asking."
    if LEARN_ASK.match(t):
        set_mode("ask")
        return "Okay. I'll ask you on the phone before I keep anything I learn."
    if LEARN_OFF.match(t):
        set_mode("off")
        return "Okay, I've stopped learning about you. I still remember what you tell me to."
    items = pending()
    if LEARN_LIST.match(t):
        if not items:
            return "Nothing new is waiting." if mode() != "off" else "Learning is off."
        def to_you(s: str) -> str:              # "The user's car" -> "Your car" (longest form first)
            for a, b in ((r"^The user's\b", "Your"), (r"^The user is\b", "You are"), (r"^The user\b", "You")):
                s, n = re.subn(a, b, s)
                if n:
                    break
            return s
        return "I noticed: " + " ".join(to_you(p["text"]) for p in items[:4]) + " Keep them?"
    if LEARN_KEEP.match(t):
        n = decide("all", True)
        return f"Kept {n} thing{'s' if n != 1 else ''}." if n else "Nothing is waiting."
    if LEARN_SKIP.match(t):
        n = decide("all", False)
        return f"Skipped {n}." if n else "Nothing is waiting."
    return None
