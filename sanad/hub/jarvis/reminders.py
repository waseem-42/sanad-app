"""Reminders at a clock time ("remind me at 5 to call my dad", "wake me up at 6 am", "remind me every day at 9 ...").

Timers ("remind me in 10 minutes") stay in the hub (ui_timers.py); these are for a time of day, and they live in
sanad/data/reminders.json so a hub restart or a PC reboot doesn't lose them. The hub checks them every few seconds
(loops.reminders_loop); one that was missed while the PC was off is still said when the hub comes back, if it
is less than MISSED_KEEP_H hours late.
"""
import json
import logging
import re
import threading
from datetime import datetime, timedelta

from config import REMINDERS_FILE

log = logging.getLogger("sanad")
FILE = REMINDERS_FILE
MISSED_KEEP_H = 12
_lock = threading.Lock()

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
HOURS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12}
MINUTES = {"oh five": 5, "o five": 5, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25,
           "thirty": 30, "thirty five": 35, "forty": 40, "forty five": 45, "fifty": 50, "fifty five": 55}
_HW = "|".join(sorted(HOURS, key=len, reverse=True))
_MW = "|".join(sorted(map(re.escape, MINUTES), key=len, reverse=True))

# what makes a sentence a clock-time reminder (it must also hold a time, see parse)
TRIGGER = re.compile(r"^(?:remind me|wake me(?: up)?|(?:set|make|create|add|give me|put|i need|i want)(?: me)? "
                     r"(?:a |an )?(?:reminder|alarm)|(?:a |an )?(?:reminder|alarm))\b")
LIST = re.compile(r"^(?:(?:list|show|read|tell me)(?: me)? (?:all )?(?:my |the )?(?:reminders|alarms)|"
                  r"what(?:'s| is| are) my (?:reminders?|alarms?)|(?:tell me |show me )?what (?:reminders?|alarms?) "
                  r"(?:do )?i have|"
                  r"do i have any (?:reminders|alarms)|my (?:reminders|alarms))$")
CANCEL_ALL = re.compile(r"^(?:cancel|delete|remove|clear|stop)(?: all)?(?: of)?(?: the| my)? (?:reminders|alarms)$")
CANCEL_ONE = re.compile(r"^(?:cancel|delete|remove|stop)(?: the| my)? (?:reminder|alarm)(?: (?:to|about|for|that) (.+))?$")
# "Rename the reminder to English learning." / "rename the reminder about X to Y"
RENAME = re.compile(r"^(?:rename|re name|change the name of)(?: the| my)? (?:reminder|alarm)(?: (?:about|for) (.+?))?"
                    r" (?:to|as) (.+)$")

# "at 5", "at 5:30 pm", "for 6 am", "at five thirty", "at half past five", "at noon", "at 17:00"
_TIME = (r"(?:(?:at|for|by) )?(?:"
         r"(?P<noon>noon|midday|midnight)|"
         r"(?P<qh>half past|quarter past|quarter to) (?P<qhh>\d{1,2}|" + _HW + r")|"
         r"(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?|"
         r"(?P<hw>" + _HW + r")(?: (?P<mw>" + _MW + r"))?"
         r")(?: o'?clock)?(?: ?(?P<ap>am|pm))?")
TIME_RE = re.compile(r"\b" + _TIME + r"\b")
DAY_RE = re.compile(r"\b(?:(?P<daily>every ?day|daily|every (?:morning|evening|night))|"
                    r"(?P<tom>tomorrow(?: (?:morning|afternoon|evening|night))?)|"
                    r"(?P<today>today|tonight|this (?:morning|afternoon|evening))|"
                    r"(?:on |this |next )?(?P<wd>" + "|".join(WEEKDAYS) + r"))\b")
PART_RE = re.compile(r"\b(?:in the (?P<p1>morning|afternoon|evening)|at (?P<p2>night))\b")


def now() -> datetime:                   # tests replace this
    return datetime.now()


def _norm(raw: str) -> str:
    t = raw.lower().replace("’", "'")
    t = re.sub(r"\b([ap])\.? ?m\b\.?", r"\1m", t)          # "p.m." / "p. m." / "p m" -> "pm"
    t = re.sub(r"(\d)\s*([ap]m)\b", r"\1 \2", t)            # "5pm" -> "5 pm"
    t = re.sub(r"[^\w\s':.]", " ", t)
    t = re.sub(r"(?<!\d)[.:]|[.:](?!\d)", " ", t)           # keep "5:30" / "5.30", drop other dots and colons
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:(?:hey|ok|okay) )?(?:jarvis )?(?:please |can you |could you )?", "", t)
    return re.sub(r" (?:please|jarvis)$", "", t).strip()


def _you(label: str) -> str:
    """'call my dad' -> 'call your dad': Jarvis says it back to the user."""
    swap = {"my": "your", "i": "you", "me": "you", "i'm": "you're", "myself": "yourself", "mine": "yours", "am": "are"}
    return " ".join(swap.get(w, w) for w in label.split())


def _hour24(h: int, ap: str | None) -> int:
    if ap == "am":
        return 0 if h == 12 else h
    if ap == "pm":
        return h if h == 12 else h + 12
    return h


def resolve(hour: int, minute: int, day: str = "", ap: str | None = None, base: datetime | None = None) -> datetime:
    """A clock time -> the next datetime it means. hour is 0-23, or 1-12 when ap is None and it could be either
    (then the soonest of AM/PM after now, or on a named day 7-11 = morning, 12-6 = afternoon)."""
    base = base or now()
    day = (day or "").lower()
    if ap is None and 1 <= hour <= 12:
        cands = [hour % 12, hour % 12 + 12]
    else:
        cands = [_hour24(hour, ap) % 24]
    if day in ("", "today"):
        options = []
        for h in cands:
            dt = base.replace(hour=h, minute=minute, second=0, microsecond=0)
            if dt <= base:
                dt += timedelta(days=1)
            options.append(dt)
        return min(options)
    if len(cands) == 2:
        cands = [cands[0] if 7 <= hour <= 11 else cands[1]]
    h = cands[0]
    if day == "tomorrow":
        d = base.date() + timedelta(days=1)
    elif day in WEEKDAYS:
        ahead = (WEEKDAYS.index(day) - base.weekday()) % 7
        d = base.date() + timedelta(days=ahead)
        if ahead == 0 and base.replace(hour=h, minute=minute, second=0, microsecond=0) <= base:
            d += timedelta(days=7)
    else:
        d = datetime.fromisoformat(day).date()          # "2026-11-23"
    return datetime(d.year, d.month, d.day, h, minute)


def parse(raw: str, base: datetime | None = None) -> dict | None:
    """'remind me at 5 to call my dad' -> {"time": "17:00", "day": "2026-11-22", "label": "call your dad",
    "daily": False}. None when it isn't a clock-time reminder ("remind me in 10 minutes" is a timer)."""
    t = _norm(raw)
    trig = TRIGGER.match(t)
    if not trig:
        return None
    rest = t[trig.end():]
    if re.match(r"^ (?:in|after) \S", rest) and not re.search(r"\bat \d|\bat (?:" + _HW + r")\b", rest):
        return None                                         # "remind me in 20 minutes": a timer
    base = base or now()
    tm = None
    for m in TIME_RE.finditer(rest):
        word = m.group(0)
        # a bare number with no "at"/"am"/"pm"/":" isn't a time ("remind me to buy 2 eggs")
        alarm = re.search(r"\b(?:alarm|wake|reminder)\b", t)      # "an alarm for 6": "for" is fine there
        if m.group("h") and not (word.startswith(("at ", "by ")) or m.group("ap") or m.group("m")
                                 or (alarm and word.startswith("for "))):
            continue
        if m.group("hw") and not (word.startswith(("at ", "by ")) or m.group("ap")):
            continue
        if m.group("qh") and not word.startswith(("at ", "by ")) and not alarm:
            continue
        tm = m
        break
    if not tm:
        return None
    ap = tm.group("ap")
    if tm.group("noon"):
        hour, minute, ap = (0, 0, "am") if tm.group("noon") == "midnight" else (12, 0, "pm")
    elif tm.group("qh"):
        hh = tm.group("qhh")
        hour = int(hh) if hh.isdigit() else HOURS[hh]
        q = tm.group("qh")
        minute = 30 if q.startswith("half") else 15 if q == "quarter past" else 45
        if q == "quarter to":
            hour = hour - 1 if hour > 1 else 12
    elif tm.group("h"):
        hour, minute = int(tm.group("h")), int(tm.group("m") or 0)
    else:
        hour, minute = HOURS[tm.group("hw")], MINUTES.get(tm.group("mw") or "", 0)
    if hour > 23 or minute > 59 or (ap and not 1 <= hour <= 12):
        return None
    if hour > 12:
        ap = None
    span = [rest[:tm.start()], rest[tm.end():]]
    rest = " ".join(span)

    daym = DAY_RE.search(rest)
    daily, day = False, ""
    hint = ""
    if daym:
        if daym.group("daily"):
            daily = True
            hint = "morning" if "morning" in daym.group(0) else "evening" if re.search("evening|night", daym.group(0)) else ""
        elif daym.group("tom"):
            day, hint = "tomorrow", daym.group("tom")[9:]
        elif daym.group("today"):
            hint = "evening" if daym.group("today") == "tonight" else daym.group("today")[5:]
        else:
            day = daym.group("wd")
        rest = rest[:daym.start()] + " " + rest[daym.end():]
    pm = PART_RE.search(rest)
    if pm:
        hint = pm.group("p1") or pm.group("p2")
        rest = rest[:pm.start()] + " " + rest[pm.end():]
    if not hint and t.startswith("wake"):
        hint = "morning"
    if ap is None and 1 <= hour <= 12 and hint:
        ap = "am" if hint == "morning" else "pm"
        if hint == "night" and hour == 12:
            ap = "am"

    at = resolve(hour, minute, day, ap, base)
    label = re.sub(r"\s+", " ", rest).strip()
    label = re.sub(r"^(?:(?:to|about|that|for|of|so) )+", "", label)
    label = re.sub(r" (?:to|that|for|about)$", "", label).strip()
    if label in ("me", "it", "up"):
        label = ""
    if not label and t.startswith("wake"):
        label = "wake up"
    return {"time": f"{at.hour:02d}:{at.minute:02d}", "day": at.date().isoformat(), "label": _you(label)[:80],
            "daily": daily}


# ------------------------------------------------------------ storage
def load() -> list[dict]:
    try:
        items = json.loads(FILE.read_text(encoding="utf-8"))
        return [r for r in items if isinstance(r, dict) and "at" in r]
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.exception("reminders.json unreadable")
        return []


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(items, key=lambda r: r["at"]), indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)


def add(at: datetime, label: str = "", daily: bool = False) -> dict:
    with _lock:
        items = load()
        r = {"id": max([x.get("id", 0) for x in items] + [0]) + 1, "at": at.timestamp(), "label": label.strip()[:80],
             "daily": bool(daily)}
        items.append(r)
        _save(items)
    return r


def upcoming() -> list[dict]:
    return sorted(load(), key=lambda r: r["at"])


def _has_words(items: list[dict], words: str) -> list[dict]:
    want = set(re.findall(r"\w+", _you(words.lower()))) - {"the", "a", "an", "to", "my", "your"}
    return [r for r in items if want and want <= set(re.findall(r"\w+", r.get("label", "").lower()))]


def matching(words: str) -> list[dict]:
    """The reminders whose label has all these words."""
    return _has_words(upcoming(), words)


def update(rid: int, at: datetime | None = None, label: str | None = None, daily: bool | None = None) -> dict | None:
    """Change one reminder in place (same id): new time, new label, daily on/off. None = it's gone."""
    with _lock:
        items = load()
        r = next((x for x in items if x.get("id") == rid), None)
        if r is None:
            return None
        if at is not None:
            r["at"] = at.timestamp()
        if label is not None:
            r["label"] = label.strip()[:80]
        if daily is not None:
            r["daily"] = bool(daily)
        _save(items)
    return r


def remove(rid: int | None = None, words: str = "") -> list[dict]:
    """Remove one by id, the ones whose label has these words, or all (no id, no words). Returns what went."""
    with _lock:
        items = load()
        if rid is not None:
            gone = [r for r in items if r.get("id") == rid]
        elif words:
            gone = _has_words(items, words)
        else:
            gone = list(items)
        if gone:
            _save([r for r in items if r not in gone])
    return gone


def pop_due(ts: float) -> list[dict]:
    """Reminders whose time has come. One-off ones are removed, daily ones move to their next day."""
    with _lock:
        items = load()
        due = [r for r in items if r["at"] <= ts]
        if not due:
            return []
        keep = [r for r in items if r["at"] > ts]
        for r in due:
            if r.get("daily"):
                nxt = datetime.fromtimestamp(r["at"])
                while nxt.timestamp() <= ts:
                    nxt += timedelta(days=1)
                keep.append({**r, "at": nxt.timestamp()})
        _save(keep)
    return due


# ------------------------------------------------------------ words
def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")


def when(at: float, daily: bool = False, base: datetime | None = None) -> str:
    """'at 5 PM' / 'tomorrow at 9 AM' / 'on Friday at 8:30 PM' / 'every day at 9 AM'."""
    dt, base = datetime.fromtimestamp(at), base or now()
    if daily:
        return f"every day at {clock(dt)}"
    days = (dt.date() - base.date()).days
    if days == 0:
        return f"at {clock(dt)}"
    if days == 1:
        return f"tomorrow at {clock(dt)}"
    if days < 7:
        return f"on {dt.strftime('%A')} at {clock(dt)}"
    return f"on {dt.strftime('%A')} {dt.day} {dt.strftime('%B')} at {clock(dt)}"


def set_text(r: dict) -> str:
    return f"Okay, I'll remind you {when(r['at'], r.get('daily'))}" + (f": {r['label']}." if r["label"] else ".")


def list_text() -> str:
    items = upcoming()
    if not items:
        return "You have no reminders."
    parts = [when(r["at"], r.get("daily")) + (f", {r['label']}" if r.get("label") else "") for r in items[:6]]
    head = "You have one reminder: " if len(items) == 1 else f"You have {len(items)} reminders: "
    return head + "; ".join(parts) + "." + (" And more in the admin page." if len(items) > 6 else "")


def due_text(r: dict, ts: float) -> str:
    late = ts - r["at"]
    lab = r.get("label") or ""
    if late > 120:                                       # the PC was off or the hub was down
        return f"Missed reminder from {clock(datetime.fromtimestamp(r['at']))}" + (f": {lab}." if lab else ".")
    if lab == "wake up":
        return "Good morning. Time to wake up."
    return f"Reminder: {lab}." if lab else "This is your reminder."


def panel_list() -> list:
    """[[label, epoch_ms, daily]] for the phone panel and /admin."""
    return [[r.get("label", ""), int(r["at"] * 1000), bool(r.get("daily")), r.get("id")] for r in upcoming()]
