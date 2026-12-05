"""The user's own voice commands (admin → My commands): a phrase -> steps that run at once, no AI.

commands.json: [{"id", "name", "phrases": ["movie time", "play * on youtube"], "steps": [{"action", "args"}],
                 "reply": "", "enabled": true}]
A "*" in a phrase catches any words; "{}" in a step's text puts them there ("play * on youtube" ->
open_url "https://www.youtube.com/results?search_query={}"). Whisper's small mistakes still match (fuzzy, 2+ words).
"""
import difflib
import json
import logging
import re
import threading

from config import COMMANDS_FILE

log = logging.getLogger("commands")

FILE = COMMANDS_FILE
FUZZY = 0.86            # how close a sentence must be to a phrase (0-1) when it isn't word for word
_lock = threading.Lock()
_cache: tuple[float, list[dict]] | None = None

# step actions the hub runs itself (everything else goes to actions.py / main.special_action)
HUB_STEPS = {"wait", "say", "jarvis", "button", "command"}

EXAMPLES = [
    {"id": "movie-time", "name": "Movie time", "phrases": ["movie time", "let's watch a movie"],
     "steps": [{"action": "media", "args": {"key": "volume_up", "times": 5}},
               {"action": "open_app", "args": {"name": "Stremio"}}],
     "reply": "Enjoy the movie.", "enabled": False},
    {"id": "yt", "name": "YouTube search", "phrases": ["play * on youtube", "youtube *"],
     "steps": [{"action": "open_url", "args": {"url": "https://www.youtube.com/results?search_query={}"}}],
     "reply": "Searching YouTube for {}.", "enabled": False},
]


def norm(t: str) -> str:
    """Same cleaning as main.norm_phrase: lower case, no punctuation, no "hey jarvis / please"."""
    t = re.sub(r"[^\w\s'*]", " ", (t or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(hey |ok |okay )?(jarvis )?(please |can you |could you )?", "", t)
    return re.sub(r"\s+(please|for me|now|jarvis)$", "", t).strip()


def load() -> list[dict]:
    global _cache
    try:
        mtime = FILE.stat().st_mtime
    except OSError:
        return []
    with _lock:
        if _cache and _cache[0] == mtime:
            return _cache[1]
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            log.exception("commands.json is broken; ignoring it")
            data = []
        _cache = (mtime, [c for c in data if isinstance(c, dict)])
        return _cache[1]


def save(cmds: list[dict]) -> list[dict]:
    clean = []
    seen = set()
    for c in cmds:
        phrases = [p.strip() for p in c.get("phrases") or [] if str(p).strip()]
        steps = [{"action": str(s.get("action") or ""), "args": s.get("args") or {}}
                 for s in c.get("steps") or [] if s.get("action")]
        cid = re.sub(r"[^a-z0-9-]", "", str(c.get("id") or "").lower()) or \
            re.sub(r"[^a-z0-9]+", "-", (c.get("name") or (phrases[:1] or ["cmd"])[0]).lower()).strip("-")[:30] or "cmd"
        base, n = cid, 2
        while cid in seen:
            cid, n = f"{base}-{n}", n + 1
        seen.add(cid)
        clean.append({"id": cid, "name": str(c.get("name") or (phrases[:1] or [cid])[0])[:60],
                      "phrases": phrases[:20], "steps": steps[:20], "reply": str(c.get("reply") or "")[:300],
                      "enabled": c.get("enabled", True) is not False})
    with _lock:
        FILE.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    return clean


def _pattern(phrase: str) -> re.Pattern | None:
    p = norm(phrase)
    if "*" not in p:
        return None
    # Keep the spaces around a standalone * so "play * on youtube" can't match "playground on youtube".
    return re.compile("^" + "(.+?)".join(re.escape(part) for part in p.split("*")) + "$")


def match(text: str, cmds: list[dict] | None = None) -> tuple[dict, str, str] | None:
    """(command, caught words for "*", how: exact | words | close) for what was said, or None."""
    t = norm(text)
    if not t:
        return None
    cmds = [c for c in (load() if cmds is None else cmds) if c.get("enabled", True)]
    for c in cmds:                                   # word for word
        for p in c.get("phrases") or []:
            if "*" not in p and norm(p) == t:
                return c, "", "exact"
    for c in cmds:                                   # "play * on youtube"
        for p in c.get("phrases") or []:
            pat = _pattern(p)
            m = pat.match(t) if pat else None
            if m and m.group(1).strip():
                return c, m.group(1).strip(), "words"
    best, score = None, FUZZY                         # Whisper's small slips ("movie dime")
    for c in cmds:
        for p in c.get("phrases") or []:
            q = norm(p)
            if "*" in q or len(q.split()) < 2:
                continue
            r = difflib.SequenceMatcher(None, q, t).ratio()
            if r >= score:
                best, score = c, r
    return (best, "", "close") if best else None


def fill(value, caught: str):
    """Puts the words caught by "*" where a step says {}."""
    if isinstance(value, str):
        return value.replace("{}", caught)
    if isinstance(value, dict):
        return {k: fill(v, caught) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, caught) for v in value]
    return value


def summary_for_llm(cmds: list[dict] | None = None) -> str:
    """One line per command, for the brain's run_command tool."""
    out = []
    for c in (load() if cmds is None else cmds):
        if c.get("enabled", True) and c.get("phrases"):
            out.append(f'"{c["name"]}" (said as: ' + " / ".join(c["phrases"][:3]) + ")")
    return "; ".join(out)
