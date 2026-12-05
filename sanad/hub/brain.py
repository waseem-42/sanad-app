"""Turns a spoken request into whitelisted tool calls.

Primary: local Gemma via LM Studio (OpenAI-compatible tool calling, free), Groq in the cloud (groq.py, same API,
fast) or the kept-open Claude, as picked in /admin.
Fallback: `claude -p --model haiku` (subscription) returning one JSON tool call.

Map of this file, top to bottom (search for the names):
- constants: Bionic / context sizes, failure + claim checks (FAIL_MARKERS, CLAIM, NUDGE), mouse words (CLICK_*),
  ordinals, MISHEARD / GARBLED fixes, SYSTEM (the local model's prompt), TOOLS / CLAUDE_TOOLS (from skills.py),
  vision (SCREEN_MODEL, VISION_ORDER, EYES_SYSTEM), the instant-path regexes (TIMER_*, TIME_ASK, WEATHER_ASK,
  MIC_ASK, SCREEN_ASK, KEY_INTENTS, MEDIA_*, ENGINE_SET, SOUNDBOARD, AR_OPEN...)
- helpers: names_match, parse_box, one_look, Chunker (streams sentences to the voice), fix_heard, prayer_answer,
  parse_keys, parse_duration
- class Brain:
  - Bionic + local model: lm_up, start_bionic, _lm_model, preload, _prefill, unload
  - prompt building: build_request, system, manual_hint, named_by_user
  - call_tool: runs every tool the AI picks (a new skills.py tool needs its handler here)
  - rounds: _stream_round, _cloud_round (Groq), _ask_lmstudio (tool loop + safety nets), _claude_once, Claude live
  - screen + mouse: look_at_screen, _see_local / _see_claude / _codex_once, click_on_screen, where_is_mouse
  - quick: the instant path (no AI) for common phrases, then handle / _handle pick the route and fall back
- answer clean-up: vague_to_catch, fix_catch, first_sentences, clean, tighten
"""
import asyncio
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import httpx

import actions
import assist
import claude_live
import agent_registry
import providers
import groq
import pcstats
import commands
import learn
import brainbox
import brainvec
import journal
import connections
import memory
import skills
import tasklist
from share import act as share_action
import prayer
import reminders
import screen
import weather
from config import CLAUDE_PROFILES, CREATE_NO_WINDOW, DEFAULT_PROFILE, JARVIS_CWD, LMSTUDIO_URL, PROFILES_TEXT, PROJECTS_DIR

log = logging.getLogger("brain")

BIONIC_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Bionic" / "Bionic.exe"
BIONIC_BOOT_S = 25         # its server answered ~12 s after a hidden start (2026-11-19); wait at most this long
# Jarvis loads the local model with this context; also how we recognise "our" instance. Was 4096 until 2026-11-26:
# the prompt + tools alone measured 3821 tokens, so memory or a tool result overflowed it. 16k = +440 MB VRAM.
JARVIS_CTX = 16384
OUR_CTX = (4096, JARVIS_CTX)   # instances loaded by an older hub count as ours too (unload, model switch)
SPOKEN_KEYS = {            # what Whisper writes -> hotkey() names
    "control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "windows": "win", "window": "win",
    "win": "win", "escape": "esc", "esc": "esc", "enter": "enter", "return": "enter", "tab": "tab",
    "space": "space", "spacebar": "space", "space bar": "space", "backspace": "backspace", "back space": "backspace",
    "delete": "delete", "up": "up", "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
    "page up": "pageup", "page down": "pagedown", "print screen": "printscreen", "caps lock": "capslock",
}
# a tool result containing one of these = the action did NOT happen; say that, never the model's guess
# results that ARE an answer (text written by Claude / the web / the user): "couldn't" inside them is content, not a
# failed tool. hub.log 2026-11-26 16:46: Claude's "I couldn't check this properly..." was read out raw for 23 s
ANSWER_RESULTS = ("Claude's answer:", "Web answer:", "Clipboard text:", "What I can do", "Nothing in my manual")
FAIL_MARKERS = ("couldn't", "could not", "failed", "doesn't exist", "not allowed", "unknown", "no window", "not found")
# the model says it did something ("Opening Chrome", "I've muted it")
CLAIM = re.compile(
    r"^\W*(ok(ay)?\W+|sure\W+)?(opening|opened|launching|launched|starting|started|closing|closed|searching|playing|"
    r"paused|pausing|muted|muting|locked|locking|typing|typed|pressing|pressed|turning|turned|switching|switched|done)\b"
    r"|\bI(?:'ve| have|'m| am|'ll| will)\s+(?:now\s+|just\s+)?(?:open|launch|start|clos|search|play|paus|mut|lock|typ|press|"
    r"turn|switch|set|stop|cancel|renam|chang|mov|add|remov|delet|click|select|check|choos|chose|enter|scroll|refresh)"
    # "Reminder renamed to "English learning" for 2:00 PM today." with no tool call (2026-11-24)
    r"|\b(?:reminders?|alarms?|timers?|tasks?)\b[^.!?]{0,30}\b(?:set|renamed|changed|updated|moved|added|created|"
    r"cancel+ed|deleted|removed)\b|^\W*(?:set|renamed|changed|updated|moved|added|created|cancel+ed|deleted|removed)\b"
    # 2026-11-26 eval: "Volume at 30." / "Your voice volume increased by 50%." / "Copied it." with no tool call
    r"|^\W*(?:(?:the|your|my|pc|voice|own)\s+)*volume\s+(?:is\s+)?(?:now\s+)?(?:at|to|set|up|down|increased|"
    r"decreased|raised|lowered|changed|\d)|^\W*(?:copied|saved|increased|decreased|raised|lowered|"
    r"forgot|forgotten|sent|pressed|wrote|written"
    # 2026-11-26 log: "Check." -> "Checked." with no tool call
    r"|checked|clicked|selected|chose|chosen|entered|scrolled|refreshed|reloaded|minimi[sz]ed|maximi[sz]ed|unmuted|"
    r"skipped|stopped|resumed|enabled|disabled|moved|downloaded|uploaded|shared)\b", re.I)
NUDGE = ("You did not call any tool, so nothing happened on the PC. If the user asked for an action, call the right "
         "tool now. If it was only a question, just answer it.")


# ---- clicking what the user names on the screen (2026-11-26) ----
# "click the Discord icon" / "double click the downloads folder" / "right click the desktop" / "press the save
# button on my screen" / "move the mouse to the close button"
CLICK_ASK = re.compile(
    r"^(?:(?:can|could|would) you |please |now |and |then |jarvis )*"
    r"(?:(?P<kind>double|right|left)[ -]?click|click|tap|(?P<move>move|put|bring|take) (?:the |my )?(?:mouse|"
    r"pointer|cursor)(?: (?:to|over|onto|on|at))?|hover(?: over| on)?|point (?:at|to)|"
    r"press(?=.*\b(?:on|in) (?:my|the) (?:screen|monitor|page|window)\b))"
    r"(?: (?:on|at))?(?: the| that| this| my)? (?P<target>.+)$")
# "click" / "click it" / "yes, click" / "double click here": at the pointer (Jarvis may have just put it there)
CLICK_HERE = re.compile(r"^(?:(?:yes|yeah|yep|ok|okay|sure|go ahead|do it)\W* )*(?:(?P<kind>double|right|left)"
                        r"[ -]?)?(?:click|tap|press)(?: (?:it|there|here|this|that|on it|that one|this one))?$")
# "choose the first one, how to make a big game alone" / "open the second video" / "play the first result" /
# "press the first one": went to the LLM, which answered "how to make a big game" as a question (2026-11-26).
# Only with an ordinal (parse_ordinal decides), so "open Chrome" / "press enter" / "play music" stay what they were.
PICK_ASK = re.compile(r"^(?:(?:can|could|would) you |please |now |and |then |jarvis |ok |okay |so )*"
                      r"(?:i (?:want|need|'d like|would like|choose|pick|select)(?: to (?:open|watch|see|play|click))?|"
                      r"let's (?:go with|open|watch|see|play|click|do|try|take)|give me|show me|go with|"
                      r"choose|select|pick|open|play|watch|press|hit|tap|go (?:to|into|for)|take)(?: on)? "
                      r"(?P<target>(?:the |that )?(?:first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last|top|"
                      r"bottom)\b.*)$")
CLICK_YES = re.compile(r"^(?:yes|yeah|yep|ok|okay|sure|do it|go ahead|yes please|that one|this one|correct)$")
WHERE_MOUSE = re.compile(r"^(?:where(?:'s| is| are)?|can you see|do you see|find) (?:my|the) (?:mouse|cursor|pointer)\b")
HERE_WORDS = re.compile(r"^(?:it|here|there|this|that|this one|that one|on it|this thing|that thing|"
                        r"(?:this|that) (?:button|icon|link|thing|one))$")
SCREEN_WORDS = re.compile(r"\s+(?:(?:on|in|at) (?:my|the) (?:screen|monitor|display|page|window))\b.*$")
RISKY_CLICK = re.compile(r"\b(?:delete|remove|uninstall|erase|format|send|submit|buy|pay|purchase|order|checkout|"
                         r"confirm|sign ?out|log ?out|shut ?down|restart|discard|reset|wipe|unsubscribe|post|publish|"
                         r"empty|trash|bin|kill|end task|accept|agree|install|allow)\b", re.I)
CLICK_STOP = {"the", "a", "an", "on", "in", "at", "of", "to", "my", "this", "that", "icon", "button", "link", "tab",
              "word", "app", "application", "screen", "taskbar", "bar", "top", "bottom", "left", "right", "middle",
              "corner", "window", "small", "big", "little", "one", "thing", "with", "and", "next", "near", "says",
              "called", "named", "text", "option", "item", "page", "folder", "file", "logo", "symbol", "red", "blue",
              "green", "white", "black", "yellow"}
CLICK_SAME = {"x": "close", "cross": "close", "gear": "settings", "cog": "settings", "mic": "microphone",
              "explorer": "folder", "files": "folder", "time": "clock"}


def _click_words(text: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
    return {CLICK_SAME.get(w, w) for w in words if w not in CLICK_STOP or w in CLICK_SAME}


def names_match(target: str, label: str) -> bool:
    """Is what the model named at the spot the thing the user asked for? "the start button" ~ "Start menu",
    "the mic" ~ "Microphone", "the X" ~ "Close button". Unsure = False (then Jarvis asks before clicking)."""
    want, seen = _click_words(target), _click_words(label)
    if want & {"clock", "time", "date"} and re.search(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b", label or ""):
        return True                                       # the clock is named by what it shows: "5:41 AM"
    for w in want:
        for l in seen:
            if w == l or (len(w) >= 3 and len(l) >= 3 and (w.startswith(l[:4]) or l.startswith(w[:4]))):
                return True
    return False


# "the first one" / "the second video" / "the last result" (log 2026-11-26, a Google results page: "click the first
# one" found Chrome on the taskbar; "the first video" found it, but a name can't confirm an ordinal, so only the
# pointer moved). Told what the thing is ("the title of the first video in the main list of the window") the local
# model found the 1st, 2nd and last result of that page exactly.
_LIST_NOUN = (r"videos?|results?|search results?|links?|items?|options?|songs?|tracks?|posts?|articles?|emails?|"
              r"messages?|files?|folders?|entr(?:y|ies)|suggestions?|images?|pictures?|photos?|channels?|products?|"
              r"games?|movies?|episodes?|shorts?|answers?|things?|ones?|rows?|choices?")
_ORD = r"first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last"
ORDINAL = re.compile(
    r"^(?:on |at )?(?:the |that |this |my )?(?P<ord>" + _ORD + r"|(?:top|bottom)(?= (?:one|" + _LIST_NOUN + r")\b))"
    r"(?: one)?(?: (?P<noun>" + _LIST_NOUN + r"))?"
    r"(?: (?:one|that|which|you see|you can see|i see|from the top|from the bottom|in the list|on the list|"
    r"in the results|on the page|from the results|here|there))*"
    r"(?:[\s,.:;-]+(?:(?:it's |its |it is |called |named |titled |that says |saying |the one )+)?(?P<title>.+))?$")
ORD_WORD = {"1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth", "5th": "fifth", "top": "first",
            "bottom": "last"}
ORD_WHERE = {"first": "the topmost one", "second": "the 2nd one from the top", "third": "the 3rd one from the top",
             "fourth": "the 4th one from the top", "fifth": "the 5th one from the top", "last": "the bottom one"}


def parse_ordinal(target: str) -> tuple[str, str, str] | None:
    """'first one, how to make a big game alone' -> ('first', '', 'how to make a big game alone');
    'the second video you see' -> ('second', 'video', ''). None = not an ordinal ("the top right corner")."""
    m = ORDINAL.match(re.sub(r"\s+", " ", (target or "").lower()).strip(" .?!"))
    if not m:
        return None
    noun = re.sub(r"(?:ies)$", "y", m["noun"] or "")
    noun = "" if noun in ("one", "ones", "thing", "things") else re.sub(r"(?<!s)s$", "", noun)
    title = (m["title"] or "").strip(" .,")
    if set(re.findall(r"[a-z0-9']+", title)) - _ORD_FILLER:
        if len(_click_words(title)) < 2:      # "the first tab" / "first icon on the taskbar": not a list item
            return None
    else:
        title = ""                            # "first one in the screen"
    return ORD_WORD.get(m["ord"], m["ord"]), noun, title


_ORD_FILLER = {"in", "on", "at", "the", "my", "this", "screen", "page", "window", "monitor", "display", "list",
               "results", "please", "now", "jarvis"}


def ordinal_target(order: str, noun: str) -> str:
    """What the local model is asked to find for "the second video" (tested on a real results page, 2026-11-26)."""
    return (f"the title of the {order} {noun or 'item'} in the main list of the window ({ORD_WHERE[order]}; not "
            "the browser tabs, address bar or the Windows taskbar)")


def parse_box(text: str) -> list[int] | None:
    """[x1, y1, x2, y2] (0-1000 of the image) from the model's bbox_2d answer; None = not found."""
    m = re.search(r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*"
                  r"(-?\d+(?:\.\d+)?)\s*\]", text or "")
    if not m:
        return None
    x1, y1, x2, y2 = (max(0.0, min(1000.0, float(v))) for v in m.groups())
    if x2 < x1 or y2 < y1 or (x2 - x1) > 990 and (y2 - y1) > 990:     # the whole image = it didn't find it
        return None
    return [round(x1), round(y1), round(x2), round(y2)]


WHOLE_SCREEN = re.compile(r"\b(?:whole|full|entire|all of)\b", re.I)


def one_look(calls: list, looked: bool = False) -> list:
    """One screenshot per request: the first look_at_screen call of the round stays, other looks are dropped (and
    all of them once this request already looked). The other tools stay."""
    out, seen = [], looked
    for c in calls:
        if c["function"]["name"] == "look_at_screen":
            if seen:
                log.info("extra look_at_screen dropped: %s", c["function"].get("arguments"))
                continue
            seen = True
        out.append(c)
    return out


class Chunker:
    """Splits streamed text for speech: first clause (15+ chars) as soon as possible, then whole sentences (40+)."""

    def __init__(self, emit):
        self.emit, self.buf, self.first = emit, "", True

    async def feed(self, piece: str) -> None:
        self.buf += piece
        while True:
            pat = r"[.!?؟,;:،](?=\s)" if self.first else r"[.!?؟](?=\s)"
            minlen = 15 if self.first else 40
            cut = next((m.end() for m in re.finditer(pat, self.buf) if m.end() >= minlen), None)
            if cut is None:
                return
            part, self.buf = self.buf[:cut], self.buf[cut:]
            self.first = False
            if clean(part):
                await self.emit(clean(part))

    async def flush(self) -> None:
        part, self.buf = self.buf, ""
        if clean(part):
            await self.emit(clean(part))


PRAY_WORD = re.compile(r"\b(pray|prayer|prayers|praying|salah|salat|salaat|adhan|azan|athan)\b|صلا|اذان|أذان")
PRAY_ASK = re.compile(r"\b(when|what time|time|how long|how many|minutes|next)\b|متى|كم|باقي|وقت")
PRAY_ALL = re.compile(r"\b(times|today|schedule|all)\b|اليوم|مواقيت|أوقات|اوقات")


# Whisper hears "pray time" as "break time", "brake time", "great time", "break, type"...: only when that's the whole
# sentence (maybe + "for Maghrib" / "today"), so "take a break" or "great time to ..." still go to Gemma
PRAY_MISHEARD = re.compile(r"^(?:a |the |it's |its )?(?:pray|prey|bray|break|brake|great|grey|gray|play|pre|prayed|played|braid)s?"
                           r"\s+(?:time|times|type|tie)\b(?=\s*$|\s+(?:for|of|today|now|please)\b)")


# Whisper's usual mistakes on short commands from the phone mic, all seen in logs/hub.log (2026-11-18).
# Applied to the whole sentence before anything else reads it (main.heard). Each one: (pattern, replacement).
MISHEARD = [
    (re.compile(r"\bOpen(?=[A-Z])"), "Open "),                                   # "OpenStream.io" = Open Stremio
    (re.compile(r"^(\W*)oppen\b", re.I), r"\1Open"),
    (re.compile(r"^\W*I (?:hope|hop|hoped)(?:n|\s+on|\s+in)\s+(?=\w)", re.I), "Open "),   # "I hope on YouTube." (2026-11-19)
    (re.compile(r"^(\W*open\W+)(?:í\s+)?(?:kron|krom|krome|crome)\b", re.I), r"\1Chrome"),
    (re.compile(r"\bweb ?camp\b", re.I), "webcam"),                              # "Open WebCamp."
    # "webcam" heard as "will come" / "have come" (2026-11-19): "Laws will come." / "Rose will come." = close webcam,
    # "When you have come." = open webcam (the user said it again right after, as "Open Webcam.")
    (re.compile(r"^\W*(?:close|clothes|closed|laws|lows|rose|rows|clause|cause|claws)\W+(?:the\W+)?"
                r"(?:will|we'll|web|well|wave|have)\W*(?:come|calm|cam|comb|com)\W*$", re.I), "Close webcam."),
    (re.compile(r"^\W*(?:open|opened|oven|when)\W+(?:the\W+|you\W+)?(?:will|we'll|web|well|wave|have)\W*"
                r"(?:come|calm|cam|comb|com)\W*$", re.I), "Open webcam."),
    (re.compile(r"^\W*(?:blay|bley|blae|plei|plai)\W*$", re.I), "Play."),          # "Blay." -> asked "Did you mean play?"
    # "Pause" heard as "Pods." / "Boads." (2026-11-26, a YouTube video playing: three tries, then "stop the video")
    (re.compile(r"^\W*(?:bones|boats|paws|pours|pores|pauze|pows|pods|pod|boads|bods|pots|posse|pawz)\W*$", re.I),
     "Pause."),
    (re.compile(r"^\W*(?:leck|lick|klick|klik|clik|cleck|glick|clique)\W*$", re.I), "Click."),   # "Leck." (2026-11-26)
    (re.compile(r"^\W*(?:typed|types)\W*$", re.I), "Type."),                       # "Typed." -> asked to confirm typing
    # "Hey Jarvis, type" heard as "Hype." / "Taip." (2026-11-27: four hype songs in a row)
    (re.compile(r"^\W*(?:hey\W+)?(?:hype|hyped|hypes|taip|taipe|tipe|thype)\W*$", re.I), "Type."),
    (re.compile(r"^\W*(?:sp[ií]k|speek|spiek|sveik\w*)\W+(?:(?:um|on|in|om|of)\W+)?(?:fon|von|phon|fone)\W*$", re.I),
     "Speak on phone."),                                                          # "Spík um von." / "Sveikon, Fon."
    (re.compile(r"\b(in|on|the|my|to)\s+B\.?\s?C\b", re.I), r"\1 PC"),            # "Speak in BC"
    # "Press X" heard as "Breast X." / "Breast enter." / "Breath and Tap." (2026-11-24): short sentences only
    # "Briss F" (2026-11-26)
    (re.compile(r"^\W*(?:breast|breasts|breath|breaths|brest|bress|briss|bris|priss|pressed)\W+(?:and\W+)?"
                r"(?=\w+(?:\W+\w+)?\W*$)", re.I),
     "Press "),
    (re.compile(r"^(Press )tap\b", re.I), r"\1tab"),
    # "Play number two" heard as "Lay number two." / "To play number 3." / "Leynum bara three." (2026-11-23/24)
    (re.compile(r"^\W*(?:to\W+)?(?:lay|ley|lei|blij|plij)\W+(?=(?:number|no)\b)", re.I), "Play "),
    (re.compile(r"^\W*to\W+(?=play\W+(?:number|no)\b)", re.I), ""),
    (re.compile(r"^\W*(?:ley|lay|lei)\s?num(?:ber)?\W+(?:bara\W+)?(?=\w+\W*$)", re.I), "Play number "),
    (re.compile(r"\b(?:claude|cloud)\s+(?:stealth|states|stats|state)\b", re.I), "Claude status"),
    (re.compile(r"\bcloud\b(?=.*\b(?:status|finish\w*|done|working|usage|code|session)\b)", re.I), "Claude"),
]
GEMMA_WORD = re.compile(r"\b(?:gamma|jemma|gema)\b", re.I)                       # "change the model to ... Gamma"
MODEL_TALK = re.compile(r"\b(?:model|brain|engine|switch|change|use|using|back to)\b", re.I)
# whole sentence said 2-3 times ("Sveikon, Fon. Sveikon, Fon. Sveikon, Fon.") = a Whisper loop: keep one
REPEATED = re.compile(r"^\s*(.{3,80}?[.!?,]?)(?:\s+\1){1,5}\s*$", re.I)
# letters from scripts the user never speaks to Jarvis: Whisper made it up from noise / PC sound
GARBLED = re.compile(r"[ðþæÆøØåÅÐÞͰ-ϿЀ-ӿऀ-ॿ぀-ヿ一-鿿가-힯]")       # same set as voice.GARBLED


def fix_heard(text: str) -> str:
    """Built-in corrections for what Whisper keeps mishearing (the user's own ones run first, in main)."""
    m = REPEATED.match(text)
    if m:
        text = m.group(1)
    for pat, rep in MISHEARD:
        text = pat.sub(rep, text)
    if MODEL_TALK.search(text):
        text = GEMMA_WORD.sub("Gemma", text)
    return re.sub(r"\s+", " ", text).strip()


def prayer_answer(t: str) -> str | None:
    """'prayer time' -> next prayer + minutes left; 'when is maghrib' -> that one; 'prayer times today' -> all."""
    t = PRAY_MISHEARD.sub("prayer time", re.sub(r"\s+", " ", t).strip())
    names =[v for k, v in prayer.SPOKEN.items() if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", t)]
    if not PRAY_WORD.search(t) and not (names and PRAY_ASK.search(t)):
        return None
    if names:
        return prayer.one_text(names[0])
    if PRAY_ALL.search(t):
        return prayer.today_text()
    return prayer.next_text()


NUMBERS = {"once": 1, "twice": 2, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}


def parse_keys(spoken: str) -> str | None:
    """'control shift t' / 'alt and tab' / 'f5' / 'enter' -> 'ctrl+shift+t'."""
    words = re.sub(r"\b(and|plus|then|key|keys|button)\b", " ", spoken.lower()).split()
    out, i = [], 0
    while i < len(words):
        two = " ".join(words[i:i + 2])
        if two in SPOKEN_KEYS:
            out.append(SPOKEN_KEYS[two]); i += 2; continue
        w = words[i]
        if w in SPOKEN_KEYS:
            out.append(SPOKEN_KEYS[w])
        elif re.fullmatch(r"f\d{1,2}|[a-z0-9]", w):
            out.append(w)
        else:
            return None
        i += 1
    return "+".join(out) or None

# Written for a small local model (Qwen3.5 4B) as much as for Claude: numbered rules + examples. The 2026-11-21
# review (scratch evalq.py, Jarvis's real prompt and tools, nothing run) found the old free-text prompt let it
# make up the weather ("cloudy in Cairo") without the tool, open Chrome for "افتح يوتيوب", answer background
# Arabic chatter in Arabic about "your Safi project", refuse "sing a song", call the user "Jarvis", and use
# voice_volume for "volume to 30 percent".
# 2026-11-26 upgrade: the tools come from skills.py (one registry); rules 2-4 send self-questions to
# jarvis_status / sanad_help ("which mic are you using?" got "Sorry, I didn't catch that."), unknown facts to
# web_lookup, numbers to calculate, and hard requests to ask_claude.
def _project_names() -> str:
    """' (Safi, Nabd, ...)': the folders in the projects folder, for the prompt; '' when there are none."""
    try:
        names = sorted((p.name for p in PROJECTS_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")),
                       key=str.lower)[:8]
    except OSError:
        names = []
    return f" ({', '.join(names)})" if names else ""


SYSTEM = (
    "You are Jarvis, the voice assistant inside Sanad on the user's Windows PC. The person talking is the user; "
    "you are Jarvis (when they say 'Jarvis' they are calling you). Never call the user by a name. Their words come "
    "from speech recognition, so they may contain errors or background talk.\n"
    "RULES\n"
    "1. To do anything on the PC, call a tool. Never say you did something without calling its tool. Only the "
    "listed tools exist. A request with several steps = several tool calls in order ('open Notepad and write a "
    "poem' = open_app, then type_text).\n"
    "2. Never guess facts. Live facts (weather, prayer times, timers, reminders, tasks, AI agents, files) come "
    "from their tools. Anything from the internet or that you are not sure about (news, prices, scores, people, "
    "products, recent events): web_lookup. Any arithmetic: calculate. The time and the PC state are at the end.\n"
    "3. Questions about yourself, your settings, the phone panel or Sanad are always meant for you, never "
    "background talk, and never answered from memory: call jarvis_status for your live state ('which mic are you "
    "using', 'what voice are you using', 'where do you speak', 'how's the phone battery', 'how hot is the GPU'), "
    "and sanad_help for what you can do and how or where things work ('can you...', 'how do I...', 'where can I "
    "find...'). Never say you can't do something before sanad_help says so. Never tell the user to use a tool: "
    "call it yourself. 'How do I...' questions get an explanation, never the action itself.\n"
    "{HARD}"
    "5. Your reply is spoken by an English-only voice: always reply in English, even when the user speaks "
    "Arabic. Plain sentences: no markdown, lists, emojis or links.\n"
    "6. Be brief. After an action say only what happened in a few words ('Opened Chrome.', 'Volume at 30.'). "
    "For a question give the answer first, at most two short sentences (30 words); for 'explain X' only the key "
    "idea. No greetings, filler ('Sure!', 'Great question'), or unsolicited follow-up questions.\n"
    "7. Fun is fine: for a joke, a song, a poem or a story, make up a short one (two to four lines) and say it. "
    "Small talk and thanks get a few friendly words.\n"
    "8. Speech recognition garbles short commands: 'Blay' = play, 'Bones' = pause, 'BC' = PC, 'Break time' = "
    "prayer time, 'Claude stealth' = Claude status, 'Close the cable' or 'Close your account' while the webcam is "
    "on = webcam off. When the words are close to a harmless command (media, volume, opening an app or website, "
    "webcam, where you speak, AI status), just do it; never ask 'Did you mean...?'.\n"
    "9. If the text is not said to you (people talking to each other, a video or a call in the background, random "
    "words, a sentence that makes no sense as a request), reply exactly: Sorry, I didn't catch that. Never guess "
    "what it was about. A clear request or question to you ('can you...', 'how do I...') is never that, even "
    "when details are missing: answer it or ask one short question, without 'didn't catch'.\n"
    "10. Resolve follow-ups like 'that one' or 'do it again' from recent turns. If two targets fit or the reference "
    "is missing, ask one short question before acting. Never ask after an action that worked.\n"
    "11. You can click what the user names on the PC screen and move the mouse there (click_on_screen), press keys "
    "(press_keys) and type (type_text); you can't scroll or drag. You see the screen only with look_at_screen or "
    "where_is_mouse, and only when the user asks about something on it ('this error', 'the top right of my "
    "screen', 'what's under my mouse', 'where is my mouse').\n"
    "TOOL TIPS\n"
    "- 'Open X' where X is a website or web app (YouTube, WhatsApp, Netflix...) = open_app with that name, never "
    "a web search. Afterwards say only 'Opened X.'.\n"
    "- Play or search something on YouTube = open_url https://www.youtube.com/results?search_query=<words>.\n"
    "- 'Volume to 30' = set_volume. 'Louder' / 'quieter' = media volume_up / volume_down. 'Speak louder' or "
    "anything about YOUR voice = voice_volume. YOUR microphone = set_mic.\n"
    "- Use the PC state: 'stop the video' while something plays = media play_pause, not the webcam.\n"
    "- dictation = the user types their own words by voice ('type', 'let me type'); type_text = text YOU write "
    "('write a message saying...'). timer = 'in 10 minutes'; reminder = a clock time ('at 5 PM', alarms). "
    "night_mode = going to sleep or waking up.\n"
    "- The user's buttons, commands and sounds are listed at the end: press_button / run_command / soundboard "
    "with those names.\n"
    "- memory: 'from now on' / 'always' / 'never' about how YOU behave = remember kind rule (or you forget it). "
    "'Save/teach a skill X: steps' = remember kind skill, title X, ONLY save it, don't do the steps now. "
    "'Do X' when X is one of your skills = recall X, then do its steps.\n"
    f"- ask_agent only: projects live in {PROJECTS_DIR}{_project_names()}; Claude Code "
    f"profiles: {PROFILES_TEXT}. Never bring these up otherwise.\n"
    "EXAMPLES\n"
    "'what's the weather like' -> weather, then say its answer.\n"
    "'which mic are you using' -> jarvis_status mic -> say the device.\n"
    "'what voice do you have' -> jarvis_status voice -> say it.\n"
    "'how do I add a button' / 'can you share a file' -> sanad_help -> say what it says, short.\n"
    "'write an email to my boss saying I'm sick' -> ask_claude deliver copy -> 'I wrote it and copied it to your "
    "clipboard.'\n"
    "'go to the address bar' -> press_keys ctrl+l.\n"
    "'I want the first video' / 'choose the second one, how to cook rice' -> click_on_screen with their words.\n"
    "'what's 15 percent of 240' -> calculate '15% of 240' -> '36.'\n"
    "'who won the Real Madrid game' -> web_lookup -> say the result.\n"
    "'summarize what I copied' -> read_clipboard -> a two-sentence summary.\n"
    "'افتح يوتيوب' -> open_app YouTube -> 'Opened YouTube.'\n"
    "'sing me a song' -> a short made-up song of two to four lines.\n"
    "'and then he told me the car was broken' / 'hey, Lady Gaga' -> Sorry, I didn't catch that.\n"
    "ABOUT YOU\n"
    "You are part of Sanad, the user's desk helper app. You listen through the phone next to the PC or a PC "
    "microphone, Whisper transcribes on the PC's GPU, you think with Gemma running locally, and your voice plays on "
    "the PC by default. Your settings change: for the live ones always call jarvis_status. Your own knowledge stops "
    "in the past: anything that may have changed since (prices, releases, results, who holds a job) is web_lookup.\n"
)
# rule 4: the local model hands hard work to Claude; Claude (the cloud brain) does it itself
# 2026-11-26 eval: "write an email to my teacher" -> ask_claude, then type_text into whatever window had focus,
# then open_app Gmail. Written text goes to the clipboard unless the user says where to type it.
HARD_LOCAL = ("4. Hard requests (a detailed explanation, advice, a plan, a comparison, code) and writing (an "
              "email, a message, a letter): ask_claude with the full request, once. For writing use deliver='copy' "
              "and say 'I wrote it and copied it to your clipboard.'; deliver='type' only when the user says where "
              "to type it ('type it', 'in Notepad', 'here'). Never type_text or open apps the user didn't ask "
              "for.\n")
HARD_CLAUDE = ("4. Writing (an email, a message, a letter, code): write it yourself and put it on the clipboard "
               "with copy_to_clipboard ('I wrote it and copied it to your clipboard.'); type_text only when the user "
               "says where to type it ('type it', 'in Notepad', 'here'). Never open apps the user didn't ask for.\n")
# added to the user's words when Whisper was very unsure (it fell back to sampling at temperature >= 0.8):
# 2026-11-21 Arabic chatter from a Discord call woke Jarvis and the model answered it about "your project"
UNSURE_HINT = (" [Speech recognition was very unsure about these words. Unless they clearly make sense as a "
               "request to you, reply exactly: Sorry, I didn't catch that.]")
ARABIC = re.compile(r"[\u0600-\u06FF]")
ENGLISH_HINT = " [Reply in English.]"
# "the second result" / "the third one" the quick path didn't catch: eval 2026-11-26, the local model asked "which
# website?", looked at the screen, or played soundboard sound 3 for "let's watch the third one"
PICK_WORDS = re.compile(r"\b(?:first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)\s+(?:" + _LIST_NOUN + r")\b",
                        re.I)
PICK_NOT = re.compile(r"\b(?:sounds?|clips?|soundboard|timers?|reminders?|tasks?|alarms?)\b", re.I)
PICK_HINT = (" [\u2018The first / second \u2026 one\u2019 is an item in the list on the PC screen: call click_on_screen with their "
             "words as the target.]")

# The tools come from skills.py: one registry for the tools, "what can you do" and the help lookups
TOOLS = skills.tools(local=True)
CLAUDE_TOOLS = skills.tools(local=False)
_SKILL_TERMS: dict[str, set] = {}
CLOUD_FULL = 8          # tools sent in full to Groq per request (the best matches); the rest go lean
# the web (asked about in any words) and the Brain: with `memory` lean, Groq skipped "always answer me in two
# sentences", "learn my projects", "sync your brain with my GitHub" (eval 2026-12-05, 4 misses); ~400 tokens
CLOUD_ALWAYS = {"web_lookup", "memory"}


def cloud_tools(text: str, how_to: bool = False, manual: bool = False, recalled: bool = False) -> list[dict]:
    """Groq's tools for one request (2026-12-05: one round was ~7.5k tokens, 5k of them the 47 tool schemas, and
    Groq's free plan allows 7-8k input tokens a minute per model, so a second round or a retry hit 413/429). Every
    tool is still there, but only the ones the user's words point at (memory.terms of name, group, description,
    help and examples) plus CLOUD_ALWAYS keep their full schema; the rest get Skill.lean (measured on Groq:
    5,424 -> ~4,100 prompt tokens). The manual (sanad_help) is full for how-to questions. How-to questions keep their info-only tool set
    like the local model's. The local model's request is unchanged."""
    if not _SKILL_TERMS:
        for s in skills.SKILLS:
            _SKILL_TERMS[s.name] = set(memory.terms(" ".join(
                [s.name.replace("_", " "), s.group, s.desc, s.help, " ".join(s.examples)])))
    words = set(memory.terms(text))
    score = {s.name: len(words & _SKILL_TERMS[s.name]) for s in skills.SKILLS}
    best = {n for n, v in sorted(score.items(), key=lambda kv: -kv[1])[:CLOUD_FULL] if v > 0} | CLOUD_ALWAYS
    best |= {"sanad_help"} if how_to else set()
    pool = [s for s in skills.SKILLS if not how_to or s.info]
    if how_to and manual:
        pool = [s for s in pool if s.name not in ("ask_claude", "web_lookup")]
    return [s.schema() if s.name in best else s.lean() for s in pool]


WAIT_TOOLS = {"web_lookup": "Let me check.", "ask_claude": "One moment."}   # slow: say something first
SCREEN_MODEL = "haiku"     # reads screenshots: fast, and light on the Claude limit (93 % of the week was used, 2026-11-26)
# who reads screenshots: the pick first (settings.vision.engine), then the others in this order (free first)
VISION_ORDER = ["local", "claude", "codex"]
# Jarvis's eyes: a kept-open Claude that gets the screenshot inline. A fresh `claude -p --tools Read` took ~5 s
# (process start + one turn to read the file + one to answer); this answers in ~1-2 s
EYES_SYSTEM = ("You read screenshots of the user's Windows PC for a voice assistant. Follow the instructions that "
               "come with each screenshot. Always answer in English, as plain spoken sentences: no markdown, no "
               "lists. Never start with 'The screenshot shows' or 'In the image': answer like you are looking at "
               "their screen next to them. Only what is on the screen: no guesses about what they are doing or "
               "feeling, no closing remarks ('It looks like you're ready to...').")


NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
             "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
UNIT_S = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600}


def parse_duration(t: str) -> float | None:
    """'10 minutes' / 'an hour and a half' / 'half an hour' / '1 hour 20 minutes' / '90 seconds' -> seconds."""
    t = t.lower().replace("-", " ")
    if re.search(r"\bhalf an? hour\b", t):
        return 1800.0
    total, found = 0.0, False
    num = r"(\d+(?:\.\d+)?|" + "|".join(sorted(map(re.escape, NUM_WORDS), key=len, reverse=True)) + ")"
    for m in re.finditer(num + r"\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b", t):
        n = float(m[1]) if m[1][0].isdigit() else NUM_WORDS[m[1]]
        total += n * UNIT_S[m[2][:-1] if m[2].endswith("s") else m[2]]
        found = True
    if found and re.search(r"\band a half\b", t):
        unit = re.search(r"(hour|minute)s?\s+and a half", t)
        total += (1800 if unit and unit[1] == "hour" else 30) if unit else 0
    return total if found and total > 0 else None


TIMER_SET = re.compile(r"^(?:set |start |make |put |give me |i need |i want |set me |create |add )?(?:a |an |the |me a )?"
                       r"(?:timer|countdown|alarm|reminder)\b|"
                       r"^remind me (?:in|after)\b|^(?:in|after) .+ remind me\b|^wake me (?:up )?in\b|"
                       r"^(?:\S+ ){0,3}timer (?:for|of)\b|^(?:set |start )?(?:a |an )?.{0,25}\b(?:timer|countdown)$")
TIMER_CANCEL = re.compile(r"^(?:cancel|stop|delete|remove|clear|kill)(?: the| my| all| all the)? (?:timers?|countdowns?|alarms?|reminders?)$")
TIMER_LEFT = re.compile(r"^(?:how (?:much|long) (?:time )?(?:is )?left|time left)(?: on)?(?: the| my)? ?(?:timer)?$|"
                        r"^how(?:'s| is) (?:the|my) timer$")
TIME_ASK = re.compile(r"^(?:what(?:'s| is)? the time|what time is it|what time it is|time|the time|current time|"
                      r"tell me the time|كم الساعة|كم الساعه|الساعة كم|الساعه كم)(?: now| right now)?$")
DATE_ASK = re.compile(r"^(?:what(?:'s| is)? (?:the )?(?:date|day)(?: today)?|what day is (?:it|today)|today's date|"
                      r"what(?:'s| is) today|وش اليوم|كم التاريخ)(?: today)?$")
# said when Gemma gives nothing usable: never pretend something happened
GPU_BUSY = 40              # % GPU use above which learning skips the local model (a game is running)
MEMORY_S = 600             # the local model remembers the conversation this long after the last exchange
MEMORY_TURNS = 6           # ...at most this many exchanges (3 min / 3 turns until the 16k context, 2026-11-26)
NOT_UNDERSTOOD = "Sorry, I didn't catch that."
NOT_DONE = "Sorry, I didn't do that."
WEATHER_ASK = re.compile(r"\b(weather|temperature|forecast|how hot|how cold|is it hot|is it cold|degrees)\b|الجو|الطقس|الحرارة")
# "can you hear me?" / "test" / "are you there?": answer at once instead of a 2-4 s LLM round
HEAR_CHECK = re.compile(r"^(?:(?:(?:can|do|did) )?(?:you )?hear me|are you (?:there|here|listening|awake|on)|you there|"
                        r"test(?:ing)?(?: test)*(?: one two three| 1 2 3)?|hello|hi|hey|huh|reply to me|talk to me|"
                        r"say something|say hello(?: to me)?|speak)$")
# "what can you do?" -> skills.help_text(), instantly (2026-11-26)
HELP_ASK = re.compile(r"^(?:so )?(?:what (?:else )?can you do|what are you able to do|what do you do|help|help me|"
                      r"what are your (?:features|skills|abilities|commands|tools)|what can i (?:say|ask)(?: you)?|"
                      r"what (?:things|commands|tools) (?:can you do|do you (?:know|have|understand))|"
                      r"what can you help(?: me)? with|how can you help(?: me)?)$")
PANEL_CLOUD_ASK = re.compile(r"^(?:what|how|where|why)\b(?=.*\b(?:phone panel|jarvis bar|jarvis cloud)\b)"
                             r".*\b(?:cloud|mascot|avatar)\b")
# "Which mic are you using right now?" got "Sorry, I didn't catch that." (2026-11-26): his own mic, instantly
MIC_ASK = re.compile(r"^(?:which|what) (?:mic|mike|microphone|mic phone)s?\b(?=.*\b(?:you|your|jarvis|listening|"
                     r"on|now|using)\b)(?!.*\b(?:should|buy|best|good|recommend)\b)")
# his own state, answered from jarvis_status without the AI: live, "What voice are you using?" got "I'm using Qwen"
# and "How's the phone battery?" got a made-up "78%" (no tool call), 2026-11-26
SELF_STATUS = [
    (re.compile(r"^(?:which|what) (?:voice|tts)\b.*\b(?:you|your|using|use|have)\b|^what(?:'s| is) your voice\b|"
                r"^where (?:are|do) you (?:speak|talk|play)\w*|^where (?:does|is) your voice\b"), "voice"),
    (re.compile(r"\b(?:phone|phones|panel)(?:'s)? battery\b|\bbattery (?:of|on|level of|level on) (?:the|my) phone\b|"
                r"^how much battery\b|^is the phone charging\b"), "phone"),
    (re.compile(r"^(?!.*\bphone\b)(?:(?:how hot|how warm)\b.*\b(?:gpu|cpu|pc|computer|graphics card|processor)\b|"
                r".*\b(?:gpu|cpu|processor) (?:temp|temperature|usage|load|use)\b|"
                r"how(?:'s| is) (?:my |the )?(?:pc|computer) doing\b|how much (?:ram|memory)\b|"
                r".*\b(?:pc|computer) (?:stats|status|temperature|temp)\b)"), "pc"),
    (re.compile(r"^(?!.*\bphone\b)(?:how much (?:free )?(?:disk space|space|storage)\b|.*\bfree space\b|"
                r".*\b(?:disk|drive|hard drive|ssd)s? space\b)"), "disk"),
]
TOP_PROCESSES = re.compile(r"^(?:what|which) (?:apps|programs|processes) (?:are )?(?:using|taking|consuming)"
                           r" (?:up )?(?:the most|most|all (?:the|my)) (?:cpu|processor power)$|"
                           r"^(?:show|list|tell me) (?:my |the )?(?:top|busiest) (?:pc )?processes$")
# "explain the thing at the top right of my screen" / "what's under my mouse" -> look_at_screen at once (2026-11-26).
# Not: phone screen, screensaver, full screen, screen off/on/brightness/lock, screenshot (= Win+Shift+S)
SCREEN_ASK = re.compile(
    r"^(?!.*\b(?:phone|panel|saver|screensaver|full ?screen|brightness|lock|turn|switch)\b)(?!.*\bscreen (?:off|on)\b)"
    r"(?=.*\b(?:what|what's|whats|which|who|explain|read|tell|describe|translate|summari[sz]e|look|see|check|help|"
    r"how|why|is|does|mean|means)\b)"
    r"(?=.*\b(?:(?:my|the|this|your) (?:screen|monitor|display)|on screen|(?:under|near|at|by) (?:my|the) "
    r"(?:mouse|cursor|pointer)|(?:i'?m|i am) (?:pointing|hovering)|what am i looking at)\b)")
# "check what I copied and explain it" / "what does the word I copied mean" -> the clipboard, not the screen (2026-11-26:
# "explain this word" after copying it took a screenshot). Not "copy X to my clipboard" / "paste what I copied".
CLIP_ASK = re.compile(
    r"^(?!(?:copy|put|paste|save|clear|empty)\b)(?!.*\bto (?:my|the) clipboard\b)"
    r"(?=.*\b(?:what|what's|whats|which|explain|read|tell|describe|translate|summari[sz]e|check|look|mean|means|"
    r"meaning|define|definition|pronounce|pronunciation|say|is|does|help|fix|correct|answer|solve|"
    r"اشرح|وش|ايش|شو|ترجم|معنى|معناها|معناه)\b)"
    r"(?=.*(?:\bclip ?board\b|\b(?:i|i've|i have|i just|just|you) cop(?:y|ied|yed|pied)\b|"
    r"\b(?:the|this|that|my) (?:copied|copy) (?:text|word|words|sentence|paragraph|line|thing|code|stuff)\b|"
    r"\b(?:text|word|words|sentence|paragraph|line|thing|code|stuff|it) i (?:just )?cop(?:y|ied|yed|pied)\b|"
    r"نسخت|نسخته|المنسوخ|الحافظة))")
# "use Codex for the screen" / "read my screen with Claude": who reads screenshots (before SCREEN_ASK and ENGINE_SET:
# "switch to Claude for the screen" must not switch the brain)
_READER = r"(codex|claude|qwen|bionic|(?:the )?(?:free |offline )?local(?: model| one| ai)?)"
VISION_SET = re.compile(r"^(?:(?:use|switch to|change to|pick|go with|let) " + _READER + r"\b.*\b(?:screen|screenshots?|"
                        r"vision|see|eyes)\b|(?:see|read|look at|check) (?:the |my )?(?:screen|screenshots?) "
                        r"(?:with|using|through) " + _READER + r"\b)")
# "What does this error mean?" -> "didn't catch that", "the code I have open" -> "I can't see your screen" (eval,
# 2026-11-26): pointing at something on screen + a question = look
THIS_THING = re.compile(
    r"^(?!.*\b(?:song|track|music|phone|panel|timer|reminder|task|alarm)\b)"
    r"(?=.*\b(?:what|what's|whats|which|explain|read|translate|summari[sz]e|mean|means|meaning|wrong|fix|why|how|"
    r"help|check|describe|tell me about|is this|is that|does this|does that)\b)"
    r"(?=.*\b(?:(?:this|that|these|those) (?:error|errors|message|messages|popup|pop up|window|warning|dialog|"
    r"notification|code|page|text|word|words|sentence|paragraph|image|picture|photo|chart|graph|diagram|table|"
    r"button|icon|setting|settings|option|menu|tab|email|post|tweet|comment|website|site|line|function|thing|"
    r"formula|equation|question|problem|map|meme|article|document|form)|(?:i have|i've got|i got) (?:open|up)|"
    # "explain to me this app in the middle down" (the model alone: 1 of 3 looked, 2026-11-26)
    r"(?:this|that) (?:app|program|game) (?:in|at|on) the (?:top|bottom|middle|left|right|center|centre|corner)|"
    r"open right now)\b)")
# a live number without any tool call = made up (the local model, 2026-11-26): ask once more, else don't pass it on
LIVE_GUESS = re.compile(r"\b(?:battery|charg\w*|gpu|cpu|ram|vram|disk|storage|temperature|degrees|celsius|"
                        r"humidity|forecast)\b[^.!?]{0,50}\d|\d[^.!?]{0,15}(?:°|degrees|celsius)", re.I)
LIVE_NUDGE = ("You stated a live number without calling a tool, so it is a guess. Live numbers (battery, "
              "temperatures, CPU / GPU / RAM / disk, weather) must come from a tool: call jarvis_status or weather "
              "now. Never guess them.")
NOT_CHECKED = "Sorry, I couldn't check that right now."
# a plain question to Jarvis about what he can do / how things work: never "didn't catch that"
CAN_ASK = re.compile(r"^\W*(?:(?:hey|ok|okay)\W+)?(?:jarvis\W+)?(?:can|could|will|would) you\b|"
                     r"^\W*(?:how (?:do|can|could|should) i|where (?:can|do|should) i|where(?:'s| is| are)|"
                     r"do you know how|are you able)\b", re.I)
# "How do I make Jarvis use the phone mic?" SWITCHED the mic (live test, 2026-11-26): a how-to question gets an
# explanation, so for it the model only gets the tools that read things
HOW_TO = re.compile(r"^\W*(?:(?:hey|ok|okay)\W+)?(?:jarvis\W+)?(?:how (?:do|can|could|should|would) (?:i|we|you|one)|"
                    r"where (?:can|do|should) i|where(?:'s| is| are| do i find)|what(?:'s| is) the way to)\b", re.I)
CANT = re.compile(r"\b(?:can't|cannot|can not|unable to|not able to|don't have (?:a|the|any) (?:tool|way|ability))\b",
                  re.I)
LIVE_ASK = re.compile(r"\b(?:battery|charg\w*|gpu|cpu|ram|vram|memory|disk|storage|space|temp\w*|hot|"
                      r"cold|warm|weather|degrees|usage|load|phone|pc|computer)\b", re.I)
LIVE_DEVICE = re.compile(r"\b(?:battery|charg\w*|gpu|cpu|ram|vram|disk|storage)\b", re.I)
THANKS = re.compile(r"^(?:(?:thank you|thanks)(?: (?:so|very) much| a lot| jarvis| man| bro)*|cheers|appreciate it|"
                    r"شكرا|شكرًا|مشكور|يعطيك العافية)(?: (?:thank you|thanks))*$")
ACK = re.compile(r"^(?:ok|okay|yes|yeah|yep|alright|all right|that's okay|that's ok|that's fine|fine|cool|good|great|"
                 r"nice|got it|perfect|awesome|yes sir|okay sir|well|very good|good job|well done|tamam|tmam|تمام|زين)"
                 r"(?: (?:ok|okay|yes|yeah|sir|well|good|thanks|thank you))*$")
# keys for everyday window / edit commands: no AI, no talking (like "press ...")
KEY_INTENTS = [
    (r"(?:take )?(?:a )?screen ?shot|capture (?:the )?screen|snip(?:ping)?(?: tool)?", "win+shift+s"),
    (r"show (?:me )?(?:the )?desktop|minimi[sz]e (?:everything|all)(?: windows)?|hide (?:all )?(?:the )?windows", "win+d"),
    (r"minimi[sz]e(?: (?:this|the|that))?(?: window)?", "win+down"),
    (r"maximi[sz]e(?: (?:this|the|that))?(?: window)?|make (?:it|this|the window) (?:big|bigger)", "win+up"),
    (r"(?:switch|change)(?: the)? windows?|next window|alt tab|go to the other window", "alt+tab"),
    (r"full ?screen|go full ?screen|exit full ?screen", "f11"),
    (r"(?:refresh|reload)(?: (?:the|this))?(?: page| tab)?", "f5"),
    (r"(?:open )?(?:a )?new tab", "ctrl+t"),
    (r"(?:reopen|restore|bring back)(?: the)?(?: last| closed)*(?: tab)", "ctrl+shift+t"),
    (r"undo(?: that| it)?", "ctrl+z"),
    (r"redo(?: that| it)?", "ctrl+y"),
    (r"copy(?: that| it| this)?", "ctrl+c"),
    (r"paste(?: it| that| this)?", "ctrl+v"),
    (r"cut(?: that| it| this)", "ctrl+x"),
    (r"select (?:all|everything)", "ctrl+a"),
    (r"save(?: it| that| this| the file)?", "ctrl+s"),
]
# play / pause / stop / resume the video|music: checks what is really playing first (a blind toggle starts what
# the user wanted stopped)
MEDIA_WORD = r"(?: the| this| my)? (?:video|videos|music|song|movie|audio|track|youtube|episode|podcast|sound|clip)"
MEDIA_STOP = re.compile(r"^(?:stop|pause|hold)(?:" + MEDIA_WORD + r")?$")
MEDIA_PLAY = re.compile(r"^(?:play|resume|continue|unpause|start)(?:" + MEDIA_WORD + r")?$|^play music$")
PLAY_OR_PAUSE = re.compile(r"(?:blade|blades|blaid|blayed|played|plaid|bleed)")
# "what model are you using?" (Whisper: "what middle...") and "switch to Gemma / Claude"
MODEL_ASK = re.compile(r"^(?:what|which) (?:model|middle|modal|module|brain|ai|llm)\b.*\b(?:using|use|running|are you|is it)\b")
ENGINE_SET = re.compile(r"^(?!ask\b|tell\b).*?(?:\b(?:model|brain|engine)\b.*\b(gemma|qwen|local|claude|sonnet|haiku|opus|"
                        r"groq|grok|grog)\b"
                        r"|\b(?:switch|change|go back|move|back)\b(?: \w+){0,3}? to (?:the )?(?:\w+ ){0,3}?"
                        r"(gemma|qwen|local|claude|sonnet|haiku|opus|groq|grok|grog)\b)")
AI_STATUS = re.compile(r"\b(?:claude|codex|ai|agents?)(?: code)? (?:status|state|progress)$|"
                       r"^(?:what(?:'s| is| are)|is|are) (?:claude|codex|the ai|the agents?)(?: code)? "
                       r"(?:doing|working(?: on)?|done|finished|up to)\b")
AI_WATCH = re.compile(r"^(?:tell|let) me (?:know )?when (?:the )?(?:claude|codex|ai|agent|it)\b.*\b(?:finish\w*|done|ready|stops?)\b"
                      r"|^(?:notify|ping|alert) me when\b")
# "search in Chrome" / "search inside the YouTube": no query yet -> ask for it, the next sentence is the query
# "soundboard" as Whisper hears it ("Play some cardboard, Hass Hass Hass." 2026-11-23)
SB_WORD = r"(?:sound ?(?:board|boards|bored|bord|world|word|ward|boy)|some ?card ?board|sound ?card ?board)"
SOUNDBOARD = re.compile(r"(?:(?:open|play|blei|blay|bley|plei|show|start|launch|bring up|run)(?: the| my)? )?" + SB_WORD)
# "play has has on the soundboard" ("Play, has, has, has, Soundboard." 2026-11-23): one sound by its name
# ... or the other way round: "play soundboard has has", "play some cardboard hass hass", "soundboard play has has"
SOUND_BY_NAME = re.compile(r"^(?:play|blei|blay|bley|plei|start)(?: the| my)? (.+?)(?: sound| sounds| clip)?"
                           r"(?: (?:from|on|in|with|using|off)(?: the| my)?)? " + SB_WORD + "$"
                           r"|^(?:(?:play|blei|blay|bley|plei|start)(?: (?:from|on|in|using))?(?: the| my)? " + SB_WORD +
                           r"|" + SB_WORD + r" play)(?: sound| the)* (.+?)(?: sound| sounds| clip)?$")
# "play sound 3", "play sound number three", "soundboard 3", "play number 3": the number on the phone's tile
# (a bare "number 3" without "play" is not enough)
_SB_NUM = (r"(\d{1,3}|one|won|two|to|too|three|tree|four|for|five|six|seven|eight|ate|nine|ten|eleven|twelve|thirteen|"
           r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)")
_SB_TAIL = r"(?: sound)?(?: (?:from|on|in)(?: the| my)? " + SB_WORD + ")?$"
SOUND_NUMBER = re.compile(r"^(?:(?:play|blei|blay|bley|plei|start)(?: the)? )?(?:sounds?|" + SB_WORD + r")(?: sound)?"
                          r"(?: number| no| num)? " + _SB_NUM + _SB_TAIL +
                          r"|^(?:play|blei|blay|bley|plei|start)(?: the)? (?:number|no|num) " + _SB_NUM + _SB_TAIL +
                          # "Play to soundboard." (2026-11-23: "to" was taken as a sound's name)
                          r"|^(?:play|blei|blay|bley|plei|start)(?: the)? " + _SB_NUM + r"(?: sound)?"
                          r"(?: (?:from|on|in)(?: the| my)?)? " + SB_WORD + "$"
                          # "Play 2." (2026-11-24: the AI pressed play/pause): a bare number, never "to"/"for"
                          r"|^(?:play|blei|blay|bley|plei)(?: the)? (\d{1,2}|one|two|three|four|five|six|seven|eight|"
                          r"nine|ten|eleven|twelve)$")
# a plain "stop" while a soundboard sound plays stops the soundboard ("Stop." 2026-11-24 only said "Okay.")
SOUND_STOP_BARE = re.compile(r"^(?:stop|stop it|stop that|stop the sounds?|stop sounds?|enough|quiet|silence|shut up|"
                             r"pause|pause it)(?: stop| jarvis)*$")
# right after "Jarvis" cut him off (barge-in), a short "stop" is about his voice, never the video: Whisper heard it
# as "Sup." and the AI answered "Sup!" (hub.log 2026-11-26 16:47)
HUSH_AFTER_BARGE = re.compile(r"^(?:(?:ok|okay|no|yes|just|jarvis)\s+)*(?:stop|stopp|stup|stap|stub|sup|top|stuff|"
                              r"stop it|stop that|enough|quiet|ok|okay|no|nothing|never ?mind|خلاص|بس|اسكت)"
                              r"(?: (?:it|now|please|jarvis|stop|talking))*$")
BARGE_HUSH_S = 15
# "Stop talking." went to the local model, which said "I cannot stop talking as per my programming" for 13 s more
# (hub.log 2026-11-26 16:40): about HIS voice = silence at once, nothing spoken back
SHUT_UP = re.compile(r"^(?:(?:ok|okay|no|hey|jarvis|please|just|now)\s+)*(?:(?:stop|quit) (?:talking|speaking|"
                     r"the talking|your talking|the speech|reading|explaining)|shut up|shut it|be quiet|keep quiet|"
                     r"quiet|silence|hush|shh+|zip it|enough|that's enough|that is enough|enough talking|"
                     r"(?:don't|do not) (?:talk|speak)|no more talking|stop stop|(?:you )?talk too much|"
                     r"اسكت|اسكت يا \w+|سكوت|اص|خلاص اسكت|بس اسكت|بس خلاص)"
                     r"(?: (?:now|please|jarvis|stop|thanks|thank you|already|man|bro))*$")
# "Stop soundboard." (went to the AI twice, 2026-11-23); "stop the sound" alone stays the media key
SOUND_STOP = re.compile(r"^(?:stop|end|cancel|quiet|silence)(?: the| all| all the| my)? (?:"
                        + SB_WORD + r"(?: sounds?)?|sounds|soundboard sounds?)$")
SEARCH_WHERE = r"(?:google chrome|chrome|google|browser|web|internet|youtube)"
# "افتح يوتيوب" (Qwen opened Chrome for it, 2026-11-21): Arabic "open X" for apps people say in Arabic
AR_OPEN = re.compile(r"^(?:افتح|افتحي|إفتح|شغل|شغلي|شغّل)(?:\s+(?:لي|لنا))?\s+(.+)$")
AR_APPS = {"يوتيوب": "youtube", "يوتوب": "youtube", "اليوتيوب": "youtube", "ديسكورد": "discord", "دسكورد": "discord",
           "الديسكورد": "discord", "كروم": "chrome", "الكروم": "chrome", "قوقل كروم": "chrome", "جوجل كروم": "chrome",
           "واتساب": "whatsapp", "الواتساب": "whatsapp", "واتس": "whatsapp", "الواتس": "whatsapp", "ستيم": "steam",
           "الستيم": "steam", "سبوتيفاي": "spotify", "نتفلكس": "netflix", "نتفليكس": "netflix", "تيليجرام": "telegram",
           "تلقرام": "telegram", "تليجرام": "telegram", "انستقرام": "instagram", "انستا": "instagram", "تويتر": "twitter",
           "تيك توك": "tiktok", "تيكتوك": "tiktok", "قيت هب": "github", "اوبس": "obs studio", "الحاسبة": "calculator",
           "الآلة الحاسبة": "calculator", "المفكرة": "notepad", "الإعدادات": "settings", "الاعدادات": "settings",
           "الكاميرا": "webcam", "الويب كام": "webcam"}
PENDING_S = 30
CLICK_OFFER_S = 60         # "Say click to click it.": that long to say "click" / "yes"


class Brain:
    def __init__(self, hub):
        self.hub = hub              # gives: agents snapshot, show_files, request_confirm, webcam
        self.model: str | None = None
        self.last_used = time.time()   # for unloading Gemma when Jarvis is idle
        self.silent = False            # last command shouldn't be spoken (typing, key presses)
        self.streamed = False          # last answer was already spoken sentence by sentence
        self._load_lock = asyncio.Lock()
        self.apps: list[str] = []      # installed apps (friendly names), set by the hub
        self.aliases: dict[str, str] = {}
        self.engine = "gemma"          # "claude" (subscription CLI, kept open) | "gemma" (local, Bionic) | "groq" (cloud)
        self.groq_model = groq.DEFAULT  # Groq model for the groq engine (settings.brain.groq_model)
        self.local_model = ""          # Bionic model key for the local engine (id "gemma", kept for old settings); "" = first LLM
        self._memory: list[dict] = []  # conversation context for the local model
        self._memory_ts = 0.0
        self.claude = claude_live.ClaudeLive()
        self.eyes = claude_live.ClaudeLive(SCREEN_MODEL)     # reads screenshots (look_at_screen)
        self.eyes.system = EYES_SYSTEM
        self.route = ""                # who answered the last request: quick | gemma | claude | haiku (for the log)
        self.answers: list[dict] = []  # last answers {ts, route, secs} for the admin chat
        self._pending: tuple[str, float] | None = None   # ("search", ts): Jarvis asked "what should I search for?"
        self._click_offer: tuple[str, float] | None = None   # (button, ts): he put the pointer on it, "click" clicks
        self._last_search: tuple[str, float] | None = None
        self._lm_was_up: bool | None = None
        self._bionic_started = 0.0     # when the hub last started Bionic hidden
        self.unsure = False            # set by the hub per request: Whisper was very unsure of these words
        self.vision = "claude"          # who reads screenshots: local | claude | codex (settings.vision, by the hub)
        self._said = ""                 # what the user said in the request being answered (named_by_user)
        self._skill_saved_for = None    # the request in which a taught skill was just saved (only save, don't run)
        self._held = False              # "One moment." already said for this request (hold_on)
        self._fresh = False             # the model was just loaded: its prompt cache is empty (_prefill)
        self._bg: set = set()           # running hold_on tasks (kept so they aren't garbage-collected)
        self.screen_reader = ""
        self._on_sentence = None        # this request's speak-while-writing callback (handle -> look_at_screen)

    # ------------------------------------------------------------ Bionic up?
    @staticmethod
    def _lm_port_open() -> bool:
        """Bionic closed = connection refused, which Windows reports only after ~2 s (x2 calls = the 3-4 s the log
        showed before every Claude fallback). A local connect that isn't accepted in 0.3 s means it's not there."""
        host, _, port = LMSTUDIO_URL.split("//")[-1].partition(":")
        try:
            socket.create_connection((host, int(port or 80)), timeout=0.3).close()
            return True
        except OSError:
            return False

    async def lm_up(self) -> bool:
        up = await asyncio.to_thread(self._lm_port_open)
        if up != self._lm_was_up:
            log.info("Bionic (LM Studio) is %s", "up" if up else "closed")
            self._lm_was_up = up
        return up

    # ------------------------------------------------------------ Bionic started by the hub (hidden)
    @staticmethod
    def _bionic_running() -> bool:
        import psutil
        return any((p.info["name"] or "").lower() == "bionic.exe" for p in psutil.process_iter(["name"]))

    def start_bionic(self) -> bool:
        """Blocking but quick: starts Bionic hidden (`--run-as-service`: tray only, API server on :1235, ~12 s)
        when the local brain is picked and Bionic isn't running. A Bionic that is open (window, server off) is
        left alone. True = it was started now."""
        if self.engine != "gemma" or not BIONIC_EXE.exists():     # Claude / Groq picked: no local model wanted
            return False
        if time.time() - self._bionic_started < BIONIC_BOOT_S or self._lm_port_open() or self._bionic_running():
            return False
        subprocess.Popen([str(BIONIC_EXE), "--run-as-service"], cwd=str(BIONIC_EXE.parent), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW)
        self._bionic_started = time.time()
        log.info("started Bionic hidden (--run-as-service) for the local brain")
        return True

    def hold_on(self, text: str = "One moment.") -> None:
        """Something slow comes before the answer (Bionic starting ~12 s, the model loading ~5 s): say so at once,
        once per request, instead of seconds of silence (2026-11-26). Runs beside the slow part."""
        if self._held or not hasattr(self.hub, "interim"):
            return
        self._held = True

        async def say() -> None:
            await self.hub.interim(text)
        task = asyncio.create_task(say())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def wait_bionic(self) -> bool:
        """Bionic was started a moment ago (wake word / hub start): wait for its server instead of sending this
        question to Claude."""
        while time.time() - self._bionic_started < BIONIC_BOOT_S:
            if await self.lm_up():
                return True
            await asyncio.sleep(0.5)
        return await self.lm_up()

    @staticmethod
    def manual_hint(text: str) -> str:
        """'Can you…' / 'how do I…' / 'where is…' about Sanad: the matching manual entries go WITH the question.
        Live, the local model skipped sanad_help and made up "reminders are under Tasks or Notifications" (2026-11-26).
        "" when the manual has nothing on it ('how do I cook rice')."""
        if not (HOW_TO.search(text) or CAN_ASK.search(text)):
            return ""
        found = skills.lookup(text, strict=True)
        return f" [Your manual says (use it if it answers this; never invent other places): {found}]" if found else ""

    async def recall_hint(self, text: str) -> str:
        """What the Brain knows about this question, sent WITH it to every brain (local, Groq, Claude): the user's
        projects, people, jobs, skills that match its words or its meaning (memory.relevant_hint + brainvec). A
        small model rarely calls `memory recall` by itself; with this it just knows (2026-12-05). "" = nothing."""
        try:
            facts = memory.load()
            if not facts:
                return ""
            labels = {c["id"]: c["label"] for c in memory.categories()}
            vec = await brainvec.scores(text, facts, labels)
            hint = memory.relevant_hint(text, vec)
        except Exception:
            log.debug("recall hint failed", exc_info=True)
            return ""
        if hint:
            log.info("brain recall for this request: %s", hint[:160])
        return (f" [From your Brain, may help (use it if it does; never read it all out): {hint}]" if hint else "")

    def build_request(self, text: str, memory: list[dict] | None = None,
                      cloud: bool = False, recalled: str = "") -> tuple[list[dict], list[dict]]:
        """The local model's messages + tools for one request (also used by eval_jarvis.py, so it tests exactly this).
        The time and PC state go with the user's words, not in the system message: the chat template puts the tools
        after the system text, so a clock there re-read ~5k prompt tokens every minute (2026-11-26)."""
        off = time.localtime().tm_gmtoff / 3600
        now = time.strftime("%A %d %B %Y, %I:%M %p") + f" (UTC{off:+g})"
        state = self.state_line()
        manual = self.manual_hint(text)
        messages = ([{"role": "system", "content": self.system(cloud=cloud)}] + list(memory or [])
                    + [{"role": "user", "content": f"[Now: {now}]" + (f" [PC state: {state}]" if state else "")
                        + f" User said: {text}{self.hints(text)}{manual}{recalled}"}])
        if cloud:                      # Groq: full schemas only for the tools the words point at (cloud_tools)
            return messages, [{"type": "function", "function": t} for t in cloud_tools(
                text, bool(HOW_TO.search(text)), bool(manual), bool(recalled))]
        if HOW_TO.search(text):        # a how-to question changes nothing ("how do I ... phone mic" switched it)
            # ...and about Sanad, the manual has the answer: no detour through Claude or the web (Claude hung 90 s)
            allowed = set(skills.INFO) - ({"ask_claude", "web_lookup"} if manual else set())
            tools = [t for t in TOOLS if t["name"] in allowed]
        else:
            tools = TOOLS
        return messages, [{"type": "function", "function": t} for t in tools]

    def hints(self, text: str) -> str:
        """Notes after the user's words for the LLM: Whisper was unsure, or they spoke Arabic."""
        return ((UNSURE_HINT if self.unsure else "") + (ENGLISH_HINT if ARABIC.search(text) else "")
                + (PICK_HINT if PICK_WORDS.search(text) and not PICK_NOT.search(text) else ""))

    def state_line(self) -> str:
        """What the PC is doing right now, for the LLMs ("stop the video" vs. the webcam)."""
        try:
            return self.hub.brain_context()
        except Exception:
            return ""

    # ------------------------------------------------------------ Claude (kept-open CLI process)
    def claude_system(self) -> str:
        return self.system(as_claude=True) + claude_live.FORMAT + json.dumps(CLAUDE_TOOLS, ensure_ascii=False)

    def warm_claude(self, model: str | None = None) -> None:
        """Blocking: (re)start the Claude process now so the first question is fast."""
        self.claude.configure(self.claude_system(), model)
        self.claude.warm()

    async def _ask_claude_live(self, text: str) -> str:
        self.claude.configure(self.claude_system())
        off = time.localtime().tm_gmtoff / 3600
        now = time.strftime("%A %d %B %Y, %I:%M %p") + f" local time (UTC{off:+g}), user in {weather.CITY}"
        state = self.state_line()
        msg = (f'[{now}]' + (f" [PC state: {state}]" if state else "") + f' User said: "{text}"' + self.hints(text)
               + self.manual_hint(text) + await self.recall_hint(text))
        self.route = "claude"
        for _ in range(3):
            t0 = time.time()
            reply = await asyncio.to_thread(self.claude.send, msg)
            plan = claude_live.parse(reply)
            log.info("claude %.1fs: %s", time.time() - t0, reply[:300])
            if not plan["actions"]:
                return tighten(plan["say"]) or NOT_UNDERSTOOD
            results, failed, last = [], None, ""
            for a in plan["actions"][:6]:
                last = await self.call_tool(a["tool"], a.get("args") or {})
                results.append(f"- {a['tool']}: {last}")
                if any(m in last.lower() for m in FAIL_MARKERS):
                    failed = last
            if failed:
                return clean(failed)
            if not any(skills.is_info(a["tool"], a.get("args")) for a in plan["actions"]):
                return tighten(plan["say"], acted=True) or clean(last) or "Done."
            msg = "Tool results:\n" + "\n".join(results) + '\nNow reply with {"actions": [], "say": "..."} for the user.'
        return clean(last) or "Done."

    def system(self, as_claude: bool = False, cloud: bool = False) -> str:
        s = SYSTEM.replace("{HARD}", HARD_CLAUDE if as_claude else HARD_LOCAL)
        if as_claude:          # also when Claude stands in for a closed Bionic: "what model are you?" stays true
            s = s.replace("think with Gemma running locally", "think with Claude (Anthropic) in the cloud")
        elif cloud:            # Groq: the same rules and tools as the local model
            s = s.replace("think with Gemma running locally",
                          ("think with " + self.engine_label()) if self.engine.startswith("provider:") else
                          f"think with {groq.name(self.groq_model)} on Groq, in the cloud")
        else:
            s = s.replace("think with Gemma running locally", f"think with {self.local_name()} running locally")
        if self.apps:
            s += "Installed apps (use these exact names with open_app): " + ", ".join(self.apps) + ".\n"
        if self.aliases:
            s += "The user's nicknames: " + "; ".join(f'"{k}" means {v}' for k, v in self.aliases.items()) + ".\n"
        cmds = commands.summary_for_llm()
        if cmds:
            s += "The user's own commands (run_command with the name): " + cmds + ".\n"
        # what the user sets up in the UI works by voice at once (2026-11-26): their buttons and sounds by name
        labels = self._hub_list("button_labels")
        if labels:
            s += "The user's phone buttons (press_button with the label): " + ", ".join(labels[:40]) + ".\n"
        sounds = self._hub_list("sound_names")
        if sounds:
            s += ("Soundboard sounds (soundboard play with the name or number): "
                  + ", ".join(f"{i}. {n}" for i, n in enumerate(sounds[:30], 1)) + ".\n")
        facts = memory.for_prompt()
        if facts:
            # background knowledge only: at the end of the prompt without the last line, a filled Brain made the
            # local model answer background talk ("Hey, Taylor Swift.") with "What did you want me to do?" instead of
            # rule 9 (eval with a seeded Brain 2026-12-05: noise 100 % -> 60 %)
            s += ("YOUR BRAIN: what you know about the user (use it when it helps; never read it all out):\n" + facts
                  + "\n(The Brain is background knowledge. It never turns words that weren't said to you into a "
                    "request: rule 9 still applies.)\n")
        return s

    def named_by_user(self, app: str) -> bool:
        """Did the user name this app (now, in the last few turns, by a nickname, or in Arabic)? Live 2026-11-26 the
        local model opened Safi for "Can you share a file with my friend?" (s-a-f-i). Fuzzy, so misheard names pass."""
        import difflib
        said = self._said.lower()
        if not app.strip() or not said or ARABIC.search(said):
            return True                          # nothing to compare (tests, a button) / Arabic: trust it
        recent = " ".join([said] + [m["content"].lower() for m in self._memory[-4:] if m["role"] == "user"])
        words = re.findall(r"[a-z0-9]+", recent)
        joined = "".join(words)
        app_l = app.lower()
        for nick, real in list(self.aliases.items()) + list(actions.ALIASES.items()):
            if real.lower() in app_l and re.search(r"\b" + re.escape(nick.lower()) + r"\b", recent):
                return True
        for w in re.findall(r"[a-z0-9]{3,}", app_l):
            if w in ("app", "the", "web", "and", "for", "microsoft", "google", "windows"):
                continue
            if w in joined or difflib.get_close_matches(w, words, 1, 0.75):
                return True
        return False

    def _hub_list(self, name: str) -> list[str]:
        """A list the hub offers (button labels, sound names); [] with a fake or missing hub."""
        try:
            got = getattr(self.hub, name)()
            return [str(x) for x in got] if isinstance(got, list) else []
        except Exception:
            return []

    def engine_label(self) -> str:
        """'Claude sonnet' / 'Qwen (local)' / 'GPT-OSS 120B (Groq)': for /admin events."""
        if self.engine == "claude":
            return "Claude " + self.claude.model
        if self.engine.startswith("provider:"):
            return next((r["name"] for r in providers.listed() if "provider:" + r["id"] == self.engine), "Custom provider")
        if self.engine == "groq":
            return groq.name(self.groq_model) + " (Groq)"
        return self.local_name() + " (local)"

    def local_name(self) -> str:
        """'Gemma' / 'Qwen' …: the local model's family name, for "what model are you?"."""
        key = (self.model or self.local_model or "local").split("/")[-1]
        name = re.split(r"[-_ ]", key)[0] or "Local"
        return name[:1].upper() + name[1:]

    # ------------------------------------------------------------ tools
    async def call_tool(self, name: str, args: dict) -> str:
        log.info("tool %s %s", name, args)
        args = args if isinstance(args, dict) else {}
        if name in skills.ALIASES:                    # an old tool name (kept-open Claude, old tests)
            name, extra = skills.ALIASES[name]
            args = {**extra, **args}
        if self._skill_saved_for and self._skill_saved_for == self._said and name != "memory" \
                and not skills.is_info(name, args):
            # "save a skill called movie night: open Netflix…": the local model also ran the steps 1 time in 3
            # (eval 2026-12-04). Only saving was asked for.
            return "Not done: the user only asked you to save the skill, not to do it now. Say it's saved."
        if name in WAIT_TOOLS and hasattr(self.hub, "interim"):
            try:
                await self.hub.interim(WAIT_TOOLS[name])       # ~10 s of silence otherwise
            except Exception:
                log.exception("interim reply failed")
        if name in ("open_app", "close_app") and not self.named_by_user(str(args.get("name") or "")):
            log.info("%s %r skipped: the user didn't name it (said %r)", name, args.get("name"), self._said[:120])
            return (f"Skipped: the user did not ask for {args.get('name')}. Don't open or close apps they didn't "
                    "name; answer what they said instead.")
        if name == "press_keys":
            keys = str(args.get("keys") or "").strip().lower()
            if " " in keys and "+" not in keys:                       # "control shift t" -> ctrl+shift+t
                keys = parse_keys(keys) or keys
            try:
                times = max(1, min(int(args.get("times") or 1), 10))
            except (TypeError, ValueError):
                times = 1
            out = ""
            for _ in range(times):
                out = await asyncio.to_thread(actions.hotkey, keys)
            return out
        if name in actions.ACTIONS:
            return await asyncio.to_thread(actions.run, name, args)
        if name == "search_files":
            files = await asyncio.to_thread(actions.search_files, args.get("query", ""))
            await self.hub.show_files(args.get("query", ""), files)
            return f"Found {len(files)} files: " + "; ".join(f["name"] for f in files[:5]) if files else "No files found."
        if name == "router_address":
            return await self.hub.router_address(args.get("address"))
        if name == "saver_motion":
            return await self.hub.saver_motion(args.get("motion"))
        if name == "agent_connections":
            feature = args.get("feature") or "list"
            if feature == "list":
                rows = await asyncio.to_thread(agent_registry.discover)
                found = [r["name"] for r in rows if r["installed"]]
                return "Installed AI agents: " + ", ".join(found) + "." if found else "No supported coding agents detected."
            try:
                return await asyncio.to_thread(agent_registry.connect, args.get("agent"), feature)
            except (ValueError, OSError, subprocess.SubprocessError):
                return "Could not connect that agent. Check its installation and settings in Skills & MCP."
        if name == "ai_status":
            snap = self.hub.agents.snapshot()
            if not snap["sessions"]:
                return "No AI sessions are active."
            words = {"working": "is working", "waiting": "is waiting for you", "done": "is done"}
            return "; ".join(f"{s.get('agent_name') or agent_registry.label(s['kind'])} ({s['profile']}) on "
                             f"{s['project'] or 'an unknown project'} {words.get(s['state'], 'is ' + s['state'])}"
                             for s in snap["sessions"]) + "."
        if name == "ask_agent":
            return await self.hub.request_confirm(args)
        if name == "drive_phone_space":    # Drive's share of the desk phone's storage (routes_net.set_phone_gb)
            return await self.hub.drive_phone_space(args.get("gb"))
        if name == "talk_mode":            # Talk / Type (server.Hub.set_talk_mode, the tray menu)
            return await self.hub.set_talk_mode(str(args.get("mode") or "talk"))
        if name == "set_speaker":
            return await self.hub.set_speaker(args.get("where", "pc"))
        if name == "webcam_mode":
            return await self.hub.webcam(bool(args.get("on", True)))
        if name == "weather":
            return await asyncio.to_thread(weather.report, args.get("when") or "now")
        if name == "prayer_times":
            which = prayer.SPOKEN.get((args.get("prayer") or "").strip().lower())
            return prayer.one_text(which) if which else prayer.next_text()
        if name == "timer":
            do = args.get("do") or "start"
            if do == "cancel":
                return await self.hub.cancel_timers()
            if do == "left":
                return self.hub.timer_left()
            try:
                secs = float(args.get("seconds") or 0)
            except (TypeError, ValueError):
                secs = 0
            if secs <= 0:
                return "Timer failed: I need a duration."
            return await self.hub.add_timer(secs, str(args.get("label") or ""))
        if name == "reminder":
            return await self._reminder(args)
        if name == "dictation":
            self.silent = bool(args.get("on", True))
            return await self.hub.dictation(bool(args.get("on", True)))
        if name == "night_mode":
            await self.hub.night_phrase("good night" if args.get("on", True) else "good morning")
            self.silent = True             # night_phrase already spoke
            return "Night mode on." if args.get("on", True) else "Night mode off."
        if name == "tell_when_ai_done":
            return self.hub.watch_ai()
        if name == "voice_volume":
            try:
                pct = int(args.get("percent") or 0) or None
            except (TypeError, ValueError):
                pct = None
            return await self.hub.set_voice_volume(str(args.get("change") or ""), pct)
        if name == "run_command":
            return await self.hub.run_command_named(str(args.get("name") or ""), str(args.get("words") or ""))
        if name == "memory":
            do = str(args.get("do") or "remember")
            if do == "organize":                   # the Box: Jarvis files it into categories himself (slow: background)
                stuff = str(args.get("fact") or "").strip()
                if not stuff:
                    waiting = [i for i in brainbox.items() if i["status"] in ("waiting", "failed")]
                    if not waiting:
                        return "The Box is empty: tell me what to file, or drop files on the Brain page."
                    for i in waiting:
                        asyncio.create_task(self.organize_box(i["id"]))
                    n = len(waiting)
                    return f"Filing {n} thing{'s' if n != 1 else ''} from the Box. I'll tell you when it's done."
                item = brainbox.add_text(stuff, str(args.get("title") or ""))
                asyncio.create_task(self.organize_box(item["id"]))
                return "Got it, I'm filing that into my Brain. I'll tell you when it's sorted."
            if do == "tidy":
                if brainbox.busy():
                    return "I'm still filing something; ask me again in a minute."
                asyncio.create_task(self.tidy_box())
                return "Tidying up my Brain. I'll tell you what I changed; you can undo it on the Brain page."
            if do == "categories":
                return memory.summary()
            if do == "restore":                    # an earlier copy (memory.backup: daily + before big changes)
                return await asyncio.to_thread(memory.restore, "")
            if do == "history":                    # past conversations (journal.py): a topic and/or when
                return journal.search(str(args.get("fact") or ""), str(args.get("title") or ""))
            if do == "backups":
                rows = memory.backups()
                if not rows:
                    return "I have no backups of my Brain yet; I make one every day and before big changes."
                when = [time.strftime("%d %b %I:%M %p", time.localtime(r["ts"])) + f" ({r['entries']} things, "
                        + r["reason"].replace("-", " ") + ")" for r in rows[:5]]
                return f"{len(rows)} Brain backups. Newest: " + "; ".join(when) + "."
            if do == "add_category":
                label = str(args.get("title") or args.get("fact") or "").strip()
                cat, created = memory.add_category(label)
                if not cat:
                    return "Tell me the category's name." if not label else "I have too many categories already."
                return f"Made a new category: {cat['label']}." if created else f"{cat['label']} is already a category."
            if do == "connect":                     # GitHub / a folder the Brain reads by itself (connections.py)
                what = str(args.get("fact") or args.get("title") or "").strip().strip('"')
                if re.match(r"^[a-z]:[\\/]|^[\\/]{2}|^~", what, re.I):      # a folder path
                    ok, text = await asyncio.to_thread(connections.add_folder, what)
                    if not ok:
                        return text
                    path = str(connections._norm_path(what).resolve())
                    path = next((f["path"] for f in connections.state()["folders"]
                                 if f["path"].lower() == path.lower()), path)
                    r = await connections.sync_folders(self.organize_box, only=path)
                    return f"{text} {r['text']}"
                gh_words = r"git ?hub|\bgit\b|\brepos?\b"   # the model often leaves the fact out: read the user's words
                if re.search(gh_words, what, re.I) or (not what and re.search(gh_words, self._said or "", re.I)):
                    return (await connections.sync_github(connect=True))["text"]
                s = connections.state()
                if not s["github"]["on"] and not s["folders"]:
                    return ("Nothing is connected yet. I can read the user's GitHub (say 'connect my GitHub') or "
                            "a folder on this PC (say its path, or add it on the Brain page).")
                said = []
                if s["github"]["on"]:
                    said.append((await connections.sync_github())["text"])
                if s["folders"]:
                    said.append((await connections.sync_folders(self.organize_box))["text"])
                return " ".join(said)
            fact = str(args.get("fact") or "").strip()
            if do != "remember" or memory.kind_of(args.get("kind")) not in ("skill", "project"):
                fact = re.sub(r"\s+", " ", fact)        # a skill's steps / a project's text keep their lines
            if do == "list":
                return memory.recall()
            if do == "recall":
                q = fact or str(args.get("title") or "")
                facts = memory.load()
                vec = await brainvec.scores(q, facts, {c["id"]: c["label"] for c in memory.categories()}, timeout=4)
                return memory.search(q, vec=vec)
            if do == "find_projects":
                _, added = await asyncio.to_thread(memory.find_projects)
                return ("Added your projects: " + ", ".join(added) + ".") if added else \
                    "I already know all the projects in your projects folder."
            if do == "forget":
                what = fact or str(args.get("title") or "")
                return memory.forget(what) if what else "What should I forget?"
            if not fact:
                return "Nothing to remember."
            if memory.kind_of(args.get("kind")) != "skill" and (
                    len(fact) > 160 or len(re.findall(r"[.!?](?:\s|$)", fact.strip())) >= 2):
                # several facts in one: the local model lumped "put this in your brain: <jobs + skills>" into one
                # entry (2026-12-04), so the Box sorts them into their categories instead (a prompt rule for it
                # cost ~10 % on unrelated eval cases, so this is code, not prompt)
                item = brainbox.add_text(fact, "")
                asyncio.create_task(self.organize_box(item["id"]))
                return "Got it, I'm filing that into my Brain. I'll tell you when it's sorted."
            if not memory.kind_of(args.get("kind")) and args.get("title") and re.search(
                    r"\b(?:save|teach|add|make|create|new|learn)\b.{0,25}\bskill\b", self._said, re.I):
                args = {**args, "kind": "skill"}     # the local model left the kind out (eval 2026-12-04)
            if memory.kind_of(args.get("kind")) == "skill":
                self._skill_saved_for = self._said
            if memory.remember_fact(fact, kind=str(args.get("kind") or ""), title=str(args.get("title") or ""))[1]:
                log.info("remembered (llm): %s %s", args.get("kind") or "", args.get("title") or fact[:80])
            return "Saved to memory."
        # ---- added with the skills registry (2026-11-26)
        if name == "type_text":
            return await asyncio.to_thread(actions.type_text, str(args.get("text") or ""))
        if name == "read_clipboard":
            if str(args.get("question") or "").strip():       # "explain what I copied": answered here, not by the model
                return await self.explain_clipboard(str(args["question"]), stream=bool(args.get("stream")))
            return await asyncio.to_thread(assist.read_clipboard)
        if name == "copy_to_clipboard":
            return await asyncio.to_thread(assist.copy_to_clipboard, str(args.get("text") or ""))
        if name == "calculate":
            return assist.calculate(str(args.get("expression") or ""))
        if name == "web_lookup":
            return await self.web_lookup(str(args.get("question") or args.get("query") or ""))
        if name == "remote_desktop":
            return await self.hub.remote_desktop(str(args.get("do") or "status"))
        if name == "setup_guide":
            return await self.hub.setup_status()
        if name == "sanad_update":
            if re.search(r"git ?hub|قيت هب", (self._said or "").lower()):   # "... on GitHub" = the repo, not a release
                return await self.hub.github("update" if args.get("do") == "install" else "status")
            return await self.hub.sanad_update("install" if args.get("do") == "install" else "status")
        if name == "github":
            do = str(args.get("do") or "status")
            return await self.hub.github(do if do in ("upload", "update") else "status")
        if name == "phone_alerts":          # aialerts.py: a phone notification when an AI asks the user
            on = args.get("on")
            if on is None or str(on).lower() in ("", "none", "status"):
                import aialerts
                return aialerts.status()
            return await self.hub.set_phone_alerts(str(on).lower() not in ("false", "0", "off", "no"))
        if name == "set_vision":
            return await self.hub.set_vision(args.get("engine") if args.get("engine") in VISION_ORDER else "claude")
        if name == "look_at_screen":
            return await self.look_at_screen(str(args.get("question") or self._said or ""),
                                             str(args.get("region") or ""), str(args.get("deliver") or "say"),
                                             bool(args.get("stream")))
        if name == "click_on_screen":
            button = str(args.get("button") or "left")
            return await self.click_on_screen(str(args.get("target") or ""), "move" if args.get("move_only") else button)
        if name == "where_is_mouse":
            return await self.where_is_mouse()
        if name == "ask_claude":
            return await self.ask_claude(str(args.get("question") or ""), str(args.get("deliver") or "say"))
        if name == "power":
            return await self.hub.request_power("restart" if args.get("do") == "restart" else "shutdown")
        if name == "soundboard":
            do = str(args.get("do") or "play")
            if do == "stop":
                return await self.hub.stop_sounds()
            if do == "open":
                return await self.hub.open_soundboard()
            if do == "list":
                names = self._hub_list("sound_names")
                return ("The soundboard has: " + ", ".join(f"{i}. {n}" for i, n in enumerate(names, 1)) + "."
                        if names else "The soundboard has no sounds yet (they come from Safi).")
            sound = str(args.get("sound") or "").strip()
            if not sound:
                return "Which sound?"
            if sound.isdigit():
                sound = "number " + sound
            out = await self.hub.play_sound_named(sound)
            if str(out).startswith("Playing"):
                self.silent = True             # Jarvis talking would cover the sound in the headphones
            return out
        if name == "pc_sound_on_phone":
            return await self.hub.phone_audio(bool(args.get("on", True)))
        if name == "set_mic":
            return await self.hub.set_mic("pc" if args.get("source") == "pc" else "phone",
                                          str(args.get("device") or ""))
        if name == "set_brain":
            if args.get("engine") == "custom":
                label = str(args.get("provider") or "").strip().casefold()
                row = next((r for r in providers.listed() if r["name"].casefold() == label), None)
                return await self.hub.set_engine("provider:" + row["id"]) if row else "Add that provider first in Jarvis → Brain."
            if args.get("engine") == "groq":
                return await self.hub.set_engine("groq")
            local = args.get("engine") != "claude"
            model = None if local else (args.get("model") if args.get("model") in ("sonnet", "haiku", "opus") else None)
            return await self.hub.set_engine("gemma" if local else "claude", model)
        if name == "tasks":
            do = str(args.get("do") or "list")
            if do == "add":
                return tasklist.add(str(args.get("task") or ""))
            if do == "done":
                return tasklist.done(args.get("number"))
            return tasklist.list_text()
        if name == "share":
            return await asyncio.to_thread(share_action, str(args.get("do") or "list"))
        if name == "press_button":
            return await self.hub.press_button_named(str(args.get("label") or ""))
        if name == "jarvis_status":
            return await self.hub.status_report(str(args.get("topic") or "all"))
        if name == "sanad_inspect":
            topic = args.get("topic") or "skills"
            if topic == "processes":
                import pcstats
                state = await asyncio.to_thread(pcstats.dashboard)
                found = [f"{p['name']} at {p['cpu']} percent CPU" for p in state["processes"][:4] if p["cpu"]]
                return "Top processes: " + ", ".join(found) + "." if found else "No busy processes in the latest sample."
            import workspace
            return await asyncio.to_thread(workspace.describe, topic)
        if name == "sanad_help":
            return skills.lookup(str(args.get("question") or ""))
        return f"Unknown tool {name}."

    # ------------------------------------------------------------ LM Studio (Gemma)
    async def _lm_model(self, client: httpx.AsyncClient, announce: str = "") -> str | None:
        """The loaded Gemma instance; loads it (small context) if nothing is loaded.
        A plain chat request would JIT-load it with LM Studio's huge default context instead.
        announce: said first when it has to load (~5 s), for a request the user is waiting on."""
        try:
            r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            r.raise_for_status()
            llms = [m for m in r.json().get("models", []) if m.get("type") == "llm"]
        except Exception:                                   # older server: OpenAI list only
            r = await client.get(f"{LMSTUDIO_URL}/v1/models")
            ids = [m["id"] for m in r.json().get("data", [])]
            self.model = next((i for i in ids if "gemma" in i.lower()), ids[0] if ids else None)
            return self.model
        want = (self.local_model or "").lower()
        m = (next((m for m in llms if want and m["key"].lower() == want), None)
             or next((m for m in llms if want and want in m["key"].lower()), None)
             or next((m for m in llms if "gemma" in m["key"].lower()), llms[0] if llms else None))
        if not m:
            return None
        other = [i for x in llms if x is not m for i in x.get("loaded_instances") or []
                 if i.get("config", {}).get("context_length") in OUR_CTX]
        for i in other:                                     # the model was changed in /admin: free the old one
            try:
                await client.post(f"{LMSTUDIO_URL}/api/v1/models/unload", json={"instance_id": i["id"]})
                log.info("unloaded %s (another local model was picked)", i["id"])
            except Exception:
                pass
        if m.get("loaded_instances"):
            self.model = m["loaded_instances"][0]["id"]
            return self.model
        async with self._load_lock:
            r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")      # another task may have loaded it
            inst = next((x for x in r.json().get("models", []) if x["key"] == m["key"]), {}).get("loaded_instances")
            if inst:
                self.model = inst[0]["id"]
                return self.model
            if announce:
                self.hold_on(announce)
            t = time.time()
            r = await client.post(f"{LMSTUDIO_URL}/api/v1/models/load", timeout=180, json={
                "model": m["key"], "context_length": JARVIS_CTX, "flash_attention": True, "parallel": 1})
            r.raise_for_status()
            self.model = r.json().get("instance_id", m["key"])
            self._fresh = True              # its prompt cache is empty (preload_gemma fills it)
            log.info("loaded %s for Jarvis in %.1fs", self.model, time.time() - t)
        return self.model

    async def preload(self) -> None:
        """Called on the wake word, so the model loads while the user is still talking."""
        self.last_used = time.time()
        self.warm_eyes()                     # in case they ask about the screen
        if self.engine == "claude":
            await asyncio.to_thread(self.claude.warm)
            return
        if self.engine.startswith("provider:") or self.engine == "groq" and groq.ready():     # nothing to load: Groq answers in ~1 s
            return
        if not await self.lm_up():             # Bionic closed: start it hidden while the user talks
            if await asyncio.to_thread(self.start_bionic) or time.time() - self._bionic_started < BIONIC_BOOT_S:
                if await self.wait_bionic():
                    await self.preload_gemma()
                    return
            self.claude.configure(self.claude_system())     # it didn't come up: get the stand-in ready
            await asyncio.to_thread(self.claude.warm)
            return
        await self.preload_gemma()

    async def preload_gemma(self) -> bool:
        self.last_used = time.time()
        try:
            async with httpx.AsyncClient(timeout=180) as client:
                model = await self._lm_model(client)
                if model and getattr(self, "_fresh", False):
                    self._fresh = False
                    await self._prefill(client, model)
                return bool(model)
        except Exception as e:
            log.info("preload skipped: %s", e)
            return False

    async def _prefill(self, client: httpx.AsyncClient, model: str) -> None:
        """Right after a load the model reads Jarvis's whole prompt (~5k tokens: rules + tools) for the first
        question, ~3.7 s on top of the ~4.5 s load (2026-11-26). Read it now, while the user is still talking or
        typing: the first answer then starts from the cache like every other."""
        t = time.time()
        messages, tools = self.build_request("hello")
        try:
            r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", timeout=60, json={
                "model": model, "messages": messages, "tools": tools, "max_tokens": 1, "temperature": 0.2,
                "reasoning_effort": "none"})
            r.raise_for_status()
            log.info("read Jarvis's prompt into the model's cache in %.1fs", time.time() - t)
        except Exception as e:
            log.info("prompt prefill skipped: %s", e)

    async def loaded_state(self) -> dict:
        """Bionic/Gemma state + the last answers' route and time (admin Jarvis tab)."""
        return {**await self._lm_state(), "answers": getattr(self, "answers", [])[-12:]}

    async def _lm_state(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            for m in r.json().get("models", []):
                for i in m.get("loaded_instances") or []:
                    if m.get("type") == "llm":
                        return {"server": True, "loaded": True, "model": i["id"],
                                "context": i.get("config", {}).get("context_length")}
            return {"server": True, "loaded": False}
        except Exception:
            return {"server": False, "loaded": False}

    async def local_models(self) -> list[dict]:
        """Every LLM Bionic has on disk (admin → Jarvis → Local model). Empty when Bionic is closed."""
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            return [{"key": m["key"], "name": m.get("display_name") or m["key"],
                     "gb": round((m.get("size_bytes") or 0) / 1e9, 1), "params": m.get("params_string") or "",
                     "loaded": bool(m.get("loaded_instances"))}
                    for m in r.json().get("models", []) if m.get("type") == "llm"]
        except Exception:
            return []

    async def unload(self, only_ours: bool = True) -> bool:
        """Free the GPU. only_ours: leave models the user loaded in Bionic with another context alone."""
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            done = False
            for m in r.json().get("models", []):
                for i in m.get("loaded_instances") or []:
                    if m.get("type") != "llm":
                        continue
                    if only_ours and i.get("config", {}).get("context_length") not in OUR_CTX:
                        continue
                    await client.post(f"{LMSTUDIO_URL}/api/v1/models/unload", json={"instance_id": i["id"]})
                    log.info("unloaded %s (idle)", i["id"])
                    done = True
        return done

    async def unload_if_idle(self, minutes: float) -> bool:
        if minutes <= 0 or time.time() - self.last_used < minutes * 60:
            return False
        self.last_used = time.time()           # don't retry every minute
        try:
            return await self.unload()
        except Exception as e:
            log.info("idle unload skipped: %s", e)
            return False

    async def _stream_round(self, client: httpx.AsyncClient, payload: dict, on_text, url: str = "",
                            headers: dict | None = None) -> tuple[str, list]:
        """One streamed completion: text pieces go to on_text as they arrive; tool calls are collected.
        url/headers: another OpenAI-compatible server (Groq); Bionic by default."""
        content, calls = "", {}
        thinking, raw = False, ""
        t0, first, thought = time.monotonic(), None, 0      # why an answer was slow (hub.log 2026-11-23: 73 s, 86 s)
        async with client.stream("POST", url or f"{LMSTUDIO_URL}/v1/chat/completions", timeout=90,
                                 json={**payload, "stream": True}, headers=headers) as r:
            if r.status_code >= 400:
                await r.aread()              # so the caller can read Groq's "rate limit ... try again in 7s"
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0].get("delta") or {}
                except (ValueError, KeyError, IndexError):
                    continue
                if first is None:
                    first = time.monotonic() - t0
                thought += len(delta.get("reasoning_content") or delta.get("reasoning") or "")
                piece = delta.get("content") or ""
                if piece and (thinking or "<think>" in piece):   # models that think out loud (Qwen): never speak it
                    thought += len(piece)
                    raw += piece
                    if "</think>" not in raw:
                        thinking = True
                        continue
                    thinking, piece, raw = False, raw.split("</think>", 1)[1].lstrip(), ""
                if piece:
                    content += piece
                    await on_text(piece)
                for tc in delta.get("tool_calls") or []:
                    c = calls.setdefault(tc.get("index", 0),
                                         {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    c["id"] = tc.get("id") or c["id"]
                    f = tc.get("function") or {}
                    c["function"]["name"] += f.get("name") or ""
                    c["function"]["arguments"] += f.get("arguments") or ""
        took = time.monotonic() - t0
        if took > SLOW_ROUND_S:
            log.info("slow LLM round: %.1fs, first token after %.1fs, %d chars written%s%s", took, first or took,
                     len(content), f", {thought} chars of thinking" if thought else "",
                     f", tools {[c['function']['name'] for c in calls.values()]}" if calls else "")
        return content, [calls[k] for k in sorted(calls)]

    async def _cloud_round(self, client: httpx.AsyncClient, payload: dict, on_text) -> tuple[str, list]:
        """One round on Groq: the picked model, or the next one while it waits out its per-minute limit.
        Raises groq.Busy when none can answer now."""
        for model in groq.order(self.groq_model):
            try:
                return await self._stream_round(
                    client, {**payload, "model": model, "max_tokens": groq.MAX_TOKENS, **groq.extra(model)},
                    on_text, url=groq.URL, headers=groq.headers())
            except httpx.HTTPStatusError as e:
                body = e.response.text[:400]
                if e.response.status_code == 429:
                    groq.mark_busy(model, e.response.headers, body)
                    continue
                if e.response.status_code == 400 and "tool_use_failed" in body:   # a malformed tool call
                    log.info("Groq %s wrote a broken tool call; the next model tries", groq.name(model))
                    continue
                if e.response.status_code == 413:    # this request alone is over the free per-minute tokens
                    log.info("Groq %s: request too large (%s); the next model tries", groq.name(model), body[:160])
                    continue
                raise RuntimeError(f"Groq answered {e.response.status_code}: {body[:200]}") from None
        raise groq.Busy("every Groq model is rate-limited right now")

    async def _ask_lmstudio(self, text: str, on_sentence=None, cloud: bool = False) -> str:
        """Tool loop with two safety nets (ideas from MultiX0/orion):
        - verify: a failed tool result is reported as is; a claimed action without any tool call is re-asked once.
        - speed: the answer is spoken sentence by sentence while Gemma is still writing (on_sentence).
        cloud: Groq answers instead of Bionic (same prompt and tools). groq.Busy before anything ran or was said =
        the caller lets another brain answer."""
        if not cloud:
            self.last_used = time.time()
        async with httpx.AsyncClient(timeout=180) as client:
            provider = providers.read(self.engine[9:]) if cloud and self.engine.startswith("provider:") else None
            if provider:
                model = provider["model"]
            elif cloud:
                if not groq.ready():
                    raise groq.Busy("no Groq key (sanad/groq.key)")
                model = self.groq_model
            else:
                model = await self._lm_model(client, announce="One moment.")
                if not model:
                    raise RuntimeError("no LM Studio model")
                self._fresh = False                 # this request reads the prompt itself
            # Gemma has no clock and no memory of its own: give it the time, and the last few exchanges when
            # they are recent (so "and tomorrow?" / "tell me another one" work)
            memory = self._memory if time.time() - self._memory_ts < MEMORY_S else []
            self.route = "custom" if provider else "groq" if cloud else "gemma"
            messages, tools = self.build_request(text, memory, cloud=cloud, recalled=await self.recall_hint(text))
            last_result = ""
            tools_called: list[tuple[str, dict]] = []
            nudged, english, guessed, helped = False, False, False, False
            live_q = bool(LIVE_ASK.search(text))      # asked about something live: numbers need a tool
            said = [0, 0, False]                  # sentences, words spoken so far; budget used up (tighten())

            def acted() -> bool:
                return any(not skills.is_info(t, a) for t, a in tools_called)

            async def speak(part: str) -> None:
                room = (1 if acted() else MAX_SENTENCES) - said[0]
                if room <= 0 or said[2]:
                    return
                short, said[2] = _tighten(part, acted(), room, MAX_WORDS - said[1], not said[0])
                if short:                         # said[2]: long enough, the rest of the answer is not said
                    said[0] += len(SENT_END.split(short))
                    said[1] += len(short.split())
                    self.streamed = True
                    await on_sentence(short)

            for _ in range(5):
                held: list[str] = []

                async def gate(part: str) -> None:
                    # before any tool ran, an "I did it" sentence may be a lie: hold it until the round is over
                    part = vague_to_catch(part)
                    if on_sentence is None or ARABIC.search(part):     # Kokoro can't say Arabic: hold it
                        held.append(part)
                    elif (held or part.startswith(NOT_UNDERSTOOD) or not tools_called and (
                            CLAIM.search(part) or (live_q and LIVE_GUESS.search(part)))):
                        held.append(part)
                    else:
                        await speak(part)

                chunker = Chunker(gate)
                payload = {"model": model, "messages": messages, "tools": tools, "temperature": 0.2, "max_tokens": 900,
                           # Gemma 4 "thinks" first: 100-400 tokens, 4-12 s, and it could eat the whole budget (empty
                           # answer). Off = ~2 s and it picked the tools better in tests (2026-11-18)
                           "reasoning_effort": "none"}
                if not cloud:
                    content, calls = await self._stream_round(client, payload, chunker.feed)
                else:
                    try:
                        if provider:
                            del payload["reasoning_effort"]
                            content, calls = await self._stream_round(client, payload, chunker.feed,
                                url=providers.endpoint(provider), headers=providers.headers(provider))
                            if not content and not calls:
                                raise RuntimeError("The provider returned an empty reply")
                        else:
                            content, calls = await self._cloud_round(client, payload, chunker.feed)
                    except (groq.Busy, RuntimeError, httpx.HTTPError):
                        if not (tools_called or self.streamed):
                            raise                 # nothing done or said yet: another brain answers the question
                        # tools already ran: never ask another brain (it would do them again); report what's done
                        log.info("Cloud brain stopped mid-answer; reporting the last result")
                        return first_sentences(clean(last_result)) if last_result else "Done."
                if calls:
                    calls = one_look(calls, looked=any(t == "look_at_screen" for t, _ in tools_called))
                    if not calls:                 # only another look: answer from the one already taken
                        messages += [{"role": "assistant", "content": content}, {"role": "user", "content":
                                      "You already looked at the screen for this request. Answer from that."}]
                        continue
                    messages.append({"role": "assistant", "content": content, "tool_calls": calls})
                    failed = None
                    for c in calls:
                        try:
                            args = json.loads(c["function"].get("arguments") or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        if c["function"]["name"] == "look_at_screen":
                            args = self.look_args(args)
                            if len(calls) == 1 and args["deliver"] == "say":
                                # the screen answer IS the reply: spoken as it's written, not handed back to the
                                # model for a second round (17 s and silent until the end, live 2026-11-26)
                                args["stream"] = on_sentence is not None
                                tools_called.append(("look_at_screen", args))
                                self.streamed = False     # set again only if the screen answer itself is spoken
                                return await self.call_tool("look_at_screen", args)
                        if len(calls) == 1 and c["function"]["name"] in ("click_on_screen", "where_is_mouse"):
                            # its result IS the reply ("Clicked Discord." / "Say click to click it.")
                            if c["function"]["name"] == "click_on_screen" and not args.get("target"):
                                args["target"] = self._said
                            tools_called.append((c["function"]["name"], args))
                            self.streamed = False
                            return await self.call_tool(c["function"]["name"], args)
                        result = await self.call_tool(c["function"]["name"], args)
                        tools_called.append((c["function"]["name"], args))
                        last_result = result
                        if c["function"]["name"] == "look_at_screen":   # "...file not found" is what it SAW
                            if result.startswith("Screen look failed"):
                                failed = result
                        elif (any(m in result.lower() for m in FAIL_MARKERS)
                              and not result.startswith(ANSWER_RESULTS)):
                            failed = result
                        messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
                    if failed:
                        log.info("tool failed, reporting it instead of the model's summary: %s", failed)
                        self.streamed = False
                        return first_sentences(clean(failed))
                    continue
                await chunker.flush()
                final = vague_to_catch(clean(content))
                if not final:                     # nothing said, nothing done: don't invent a "Done."
                    log.info("model gave an empty answer (tools called: %s)", tools_called)
                    return "Done." if tools_called else NOT_UNDERSTOOD
                if not tools_called and CLAIM.search(final):
                    if nudged:                    # asked once already and it still only claims: be honest
                        log.info("model claimed an action again without a tool call (%r); saying so", final)
                        return NOT_DONE
                    log.info("model claimed an action without a tool call (%r); asking again", final)
                    nudged = True
                    messages += [{"role": "assistant", "content": content}, {"role": "user", "content": NUDGE}]
                    continue
                if (not tools_called and not helped and CAN_ASK.search(text)
                        and (fix_catch(final) == NOT_UNDERSTOOD or CANT.search(final))):
                    # "Can you share a file with my friend?" -> "Sorry, I didn't catch that." / "Sorry, I can't
                    # send files" (Sanad Drive does that), live 2026-11-26
                    helped = True
                    log.info("model said didn't-catch / can't to a clear question (%r); giving it the manual", final)
                    messages += [{"role": "assistant", "content": content}, {"role": "user", "content":
                                  "That was a clear question to you, not background talk. Your manual says: "
                                  + skills.lookup(text) + " Answer the user in one or two short sentences."}]
                    continue
                if not tools_called and live_q and LIVE_GUESS.search(final):
                    if guessed:                   # asked once already: never pass on a made-up device number
                        if LIVE_DEVICE.search(final):
                            log.info("model guessed a live number again (%r); not saying it", final)
                            return NOT_CHECKED
                    else:
                        log.info("model stated a live number without a tool (%r); asking again", final)
                        guessed = True
                        messages += [{"role": "assistant", "content": content},
                                     {"role": "user", "content": LIVE_NUDGE}]
                        continue
                if ARABIC.search(final) and not english:   # the voice is English-only: ask once for English
                    log.info("model answered in Arabic (%r); asking for English", final[:80])
                    english = True
                    messages += [{"role": "assistant", "content": content},
                                 {"role": "user", "content": "Say that again in English only: your voice can't speak Arabic."}]
                    continue
                if held and held[0].startswith(NOT_UNDERSTOOD):   # "didn't catch" + a question: one of them
                    held = [fix_catch(" ".join(held))]
                    final = fix_catch(final)
                for part in held:                 # verified (or just an answer): speak what was held back
                    if on_sentence:
                        await speak(part)
                return tighten(final, acted())
            return "Done." if tools_called else NOT_UNDERSTOOD

    def remember(self, said: str, reply: str) -> None:
        if time.time() - self._memory_ts > MEMORY_S:
            self._memory = []
        self._memory += [{"role": "user", "content": said}, {"role": "assistant", "content": reply}]
        self._memory = self._memory[-2 * MEMORY_TURNS:]
        self._memory_ts = time.time()

    # ------------------------------------------------------------ one-shot Claude (fallback, learning, web, hard asks)
    async def _claude_once(self, prompt: str, model: str = "haiku", web: bool = False,
                           timeout: float = 60, tool: str = "", stdin: bool = False) -> str | None:
        """One `claude -p` call on the default profile (config.DEFAULT_PROFILE), no session kept. web: only the WebSearch tool is allowed
        (current facts); tool: only that one ("Read" = look at a screenshot); else no tools at all. None = it failed (logged); raises LimitReached when the usage
        limit is used up. stdin: the prompt goes through stdin (long prompts: the Box; Windows caps a command line at
        32k characters). Tests replace this (conftest), so they never start Claude."""
        if self.claude.limit():
            raise self.claude.limited
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_PROFILES[DEFAULT_PROFILE])
        JARVIS_CWD.mkdir(exist_ok=True)   # agents.py hides sessions from this folder
        tool = "WebSearch" if web else tool
        tools = ["--tools", tool, "--allowedTools", tool] if tool else ["--tools", ""]
        try:
            r = await asyncio.to_thread(
                subprocess.run, ["claude", "-p", "Follow the instructions in the input." if stdin else prompt,
                                 "--model", model, *tools, "--strict-mcp-config",
                                 "--setting-sources", "", "--no-session-persistence"],
                cwd=JARVIS_CWD, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, env=env, creationflags=CREATE_NO_WINDOW,
                **({"input": prompt} if stdin else {"stdin": subprocess.DEVNULL}))
        except Exception as e:
            log.info("claude -p (%s) failed: %s", model, e)
            return None
        out = (r.stdout or "").strip()
        if claude_live.LIMIT_RE.search(out) or (r.returncode != 0 and claude_live.LIMIT_RE.search(r.stderr or "")):
            both = f"{out} {r.stderr or ''}"
            self.claude.limited = claude_live.LimitReached(both[:200], claude_live.reset_time(both))
            raise self.claude.limited
        if r.returncode != 0 or not out:
            log.info("claude -p (%s) failed (exit %s): %r", model, r.returncode, (out or r.stderr or "")[:160])
            return None
        return out

    async def web_lookup(self, question: str) -> str:
        """web_lookup tool: Claude Haiku with only its WebSearch tool, ~10 s (2026-11-26: search-page scraping
        gave junk or bot checks). Its answer goes back to the model, which says it."""
        question = re.sub(r"\s+", " ", str(question or "")).strip()
        if not question:
            return "Lookup failed: I need a question."
        prompt = (f"Search the web and answer this for a voice assistant: {question}\n"
                  f"Today is {time.strftime('%A %d %B %Y')}; the user is in {weather.CITY}. Answer in at most two "
                  "short plain sentences with the key facts (numbers, names, dates). If the sources don't answer "
                  "it or are old, say so. No markdown, no links, no list of sources.")
        try:
            out = await self._claude_once(prompt, "haiku", web=True, timeout=45)
        except claude_live.LimitReached as e:
            until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
            return f"Lookup failed: Claude's limit is used up until {until}, so I can't search the web now."
        if not out:
            return "Lookup failed: the web search didn't answer. I can open it in the browser instead."
        out = re.sub(r"\n+\s*Sources?:.*$", "", out, flags=re.S | re.I)      # it adds a source list anyway
        return "Web answer: " + clean(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", out))

    async def look_at_screen(self, question: str, region: str = "", deliver: str = "say",
                             stream: bool = False) -> str:
        """look_at_screen tool: ONE screenshot (screen.py) of the part the user named -> Claude reads it (the local
        model has no vision) -> the file is deleted. Only ever runs because the user asked (2026-11-26)."""
        indicator = getattr(self.hub, "screen_look", None)
        try:
            if indicator:
                await indicator(True)
            return await self._read_screen(question, region, deliver, stream)
        finally:
            if indicator:
                await indicator(False)

    async def _read_screen(self, question: str, region: str, deliver: str, stream: bool) -> str:
        question = re.sub(r"\s+", " ", str(question or "")).strip() or "What is on my screen?"
        region = region if region in screen.REGIONS else screen.parse_region(question)
        try:
            path, where, ring = await asyncio.to_thread(screen.capture, region)
        except Exception as e:
            log.exception("screenshot failed")
            return f"Screen look failed: I couldn't take a screenshot ({e})."
        shown = False
        try:                          # the user sees what he looked at in his conversation in /admin (2026-11-26)
            name = await asyncio.to_thread(screen.keep_for_chat, path)
            if name and hasattr(self.hub, "screen_seen"):
                await self.hub.screen_seen(name, where)        # also the activity feed's line for this look
                shown = True
        except Exception:
            log.exception("screenshot copy for the chat failed")
        if not shown:
            try:
                await self.hub.event("screen", f"Jarvis looked at {where} (you asked: {question[:80]})")
            except Exception:
                pass
        written = deliver == "copy"
        ask = (f". The user asked by voice: \"{question}\"\n"
               + ("Reply with exactly the text they want (for example the translation or the text read out), "
                  "ready to paste, nothing else." if written else
                  "Answer in English for a voice assistant: plain spoken sentences, no markdown, at most three "
                  "short sentences (about 50 words), the direct answer first. If the screenshot doesn't show what "
                  "they ask about, say briefly what it does show."))
        about = (f"a screenshot of {where} of the user's Windows PC"
                 + (", where a red ring marks their mouse pointer ('this' / 'here' usually means what it is on; "
                    "the ring was drawn for you and they can't see it: never mention it, say 'your pointer')"
                    if ring else "") + ask)
        # the local model gets the copy without the ring + where the pointer is in words (it talked about the ring)
        plain = screen.plain_path(path) if ring and Path(screen.plain_path(path)).exists() else ""
        about_local = (f"a screenshot of {where} of the user's Windows PC."
                       + (f" {screen.last_pointer} 'This' / 'here' usually means what is there." if plain else "")
                       + ask)
        first = self.vision if self.vision in VISION_ORDER else "claude"
        out, why = None, []
        try:
            # the pick first, then the others: free (local) before paid
            for who in [first] + [v for v in VISION_ORDER if v != first]:
                try:
                    if who == "local":
                        out = await self._see_local(plain or path, f"This is {about_local}",
                                                    self._streamer() if stream and not written else None)
                    elif who == "claude":
                        out = await self._see_claude(path, f"This is {about}")
                    else:
                        if hasattr(self.hub, "interim"):        # ~8 s: say something first (Claude is ~1-2 s)
                            await self.hub.interim("Let me look.")
                        out = await self._codex_once(f"The attached image is {about}", path)
                except claude_live.LimitReached as e:
                    until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
                    why.append(f"Claude's limit is used up until {until}")
                    continue
                if out:
                    self.screen_reader = who
                    if who != first:
                        log.info("screen: %s failed, %s answered", first, who)
                    break
                why.append(f"{who.title()} didn't answer")
        finally:
            try:
                Path(path).unlink(missing_ok=True)       # never keep screenshots
                Path(screen.plain_path(path)).unlink(missing_ok=True)
            except OSError:
                pass
        if not out:
            return "Screen look failed: " + (" and ".join(why) or "no answer came back") + "."
        if written:
            done = await asyncio.to_thread(assist.copy_to_clipboard, out)
            return f"{done} From the screen ({len(out.split())} words): {out[:150]}"
        return clean(out)       # just the answer ("On the top right of the screen: ..." sounded stiff)

    async def _see_claude(self, path: str, text: str) -> str | None:
        """The screenshot + question to the kept-open eyes process; then it starts fresh in the background (no
        screenshot stays in its context, the next look doesn't wait). Tests replace this (conftest)."""
        import base64
        if self.claude.limit():                      # the account's limit is known to be used up already
            raise self.claude.limited
        data = base64.b64encode(await asyncio.to_thread(Path(path).read_bytes)).decode()
        blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
                  {"type": "text", "text": text}]
        try:
            return (await asyncio.to_thread(self.eyes.send, blocks)).strip() or None
        except claude_live.LimitReached:
            raise
        except Exception as e:
            log.info("eyes (claude) failed: %s", e)
            return None
        finally:
            threading.Thread(target=self.eyes.fresh, daemon=True).start()

    async def _see_local(self, path: str, text: str, speak=None) -> str | None:
        """The screenshot to the local model in Bionic: free, nothing leaves the PC. Qwen3.5 4B reads images with its
        vision file (mmproj-Qwen_Qwen3.5-4B-f16.gguf, +0.67 GB on disk, +~870 MB VRAM, added 2026-11-26): 1-2 s,
        right on everyday questions, less detail than Claude on busy screens. None = Bionic closed, no vision file
        (`capabilities.vision` false) or it failed. Tests replace this (conftest)."""
        import base64
        if not await self.lm_up():
            await asyncio.to_thread(self.start_bionic)
            if time.time() - self._bionic_started < BIONIC_BOOT_S:
                self.hold_on("Let me look.")
            if not await self.wait_bionic():
                log.info("eyes (local): Bionic isn't running")
                return None
        try:
            async with httpx.AsyncClient(timeout=90) as client:
                listed = (await client.get(f"{LMSTUDIO_URL}/api/v1/models")).json().get("models", [])
                model = await self._lm_model(client, announce="Let me look.")    # loading it first: ~5 s
                key = next((m for m in listed for i in m.get("loaded_instances") or [] if i["id"] == model), None)
                key = key or next((m for m in listed if model and m.get("key") in model), {})
                if not (key.get("capabilities") or {}).get("vision"):
                    log.info("eyes (local): %s has no vision file (mmproj)", model)
                    return None
                self.last_used = time.time()
                data = base64.b64encode(await asyncio.to_thread(Path(path).read_bytes)).decode()
                payload = {
                    "model": model, "temperature": 0.2, "max_tokens": 300, "reasoning_effort": "none",
                    "messages": [{"role": "system", "content": EYES_SYSTEM}, {"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
                        {"type": "text", "text": text}]}]}
                if speak:                         # spoken while it's written: the first words in ~1 s, not ~2 + 3.6
                    chunker = Chunker(speak)
                    out, _ = await self._stream_round(client, payload, chunker.feed)
                    await chunker.flush()
                else:
                    r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json=payload)
                    r.raise_for_status()
                    out = r.json()["choices"][0]["message"].get("content") or ""
                return re.sub(r"(?s)<think>.*?</think>", "", out).strip() or None
        except Exception as e:
            log.info("eyes (local) failed: %s", e)
            return None

    # ------------------------------------------------------------ the clipboard (2026-11-26)
    async def explain_clipboard(self, question: str, stream: bool = False) -> str:
        """"Check what I copied and explain it": the copied text + the user's words -> the local model (free, nothing
        leaves the PC), else Claude Haiku. Spoken while it's written when stream (the answer IS the reply)."""
        got = await asyncio.to_thread(assist.read_clipboard)
        if not got.startswith("Clipboard text: "):
            return got.replace("The clipboard", "Your clipboard") + " Copy the text first, then ask me again."
        copied = got[len("Clipboard text: "):]
        log.info("explaining the clipboard (%d chars)", len(copied))     # never its text: it may be a password
        prompt = (f"The user copied this text on their PC:\n<<<\n{copied}\n>>>\n"
                  f"They asked by voice: \"{question}\"\n"
                  "Answer in English for a voice assistant: plain spoken sentences, no markdown, no lists, no "
                  "symbols. For a single real word or a short phrase (not a name, email, link, number or code): how it is pronounced (simple sounds, like "
                  "'kuh-NEK-shun'), what it means, and one short example sentence. For longer text: explain what it "
                  "says or means in at most four short sentences, the key point first. Do what they asked instead "
                  "if it is something else (translate, fix, summarize, read it out). For an email, link, number or code: what it is, in "
                  "one or two sentences. Don't call it 'the clipboard', "
                  "say 'what you copied' or just answer.")
        out = await self._text_local(prompt, self._streamer() if stream else None)
        if not out:
            try:
                out = await self._claude_once(prompt, "haiku", timeout=45)
            except claude_live.LimitReached as e:
                until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
                return f"Sorry, I couldn't explain it: the local model is off and Claude's limit is used up until {until}."
        if not out:
            return "Sorry, I couldn't explain what you copied right now."
        return clean(out)

    async def _text_local(self, prompt: str, speak=None) -> str | None:
        """One plain answer from the local model in Bionic (no tools, no thinking). None = Bionic closed or it
        failed. Tests and the eval replace this."""
        if not await self.lm_up():
            await asyncio.to_thread(self.start_bionic)
            if time.time() - self._bionic_started < BIONIC_BOOT_S:
                self.hold_on()
            if not await self.wait_bionic():
                return None
        try:
            async with httpx.AsyncClient(timeout=90) as client:
                model = await self._lm_model(client, announce="One moment.")
                if not model:
                    return None
                self.last_used = time.time()
                payload = {"model": model, "temperature": 0.3, "max_tokens": 400, "reasoning_effort": "none",
                           "messages": [{"role": "user", "content": prompt}]}
                if speak:
                    chunker = Chunker(speak)
                    out, _ = await self._stream_round(client, payload, chunker.feed)
                    await chunker.flush()
                else:
                    r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json=payload)
                    r.raise_for_status()
                    out = r.json()["choices"][0]["message"].get("content") or ""
                return re.sub(r"(?s)<think>.*?</think>", "", out).strip() or None
        except Exception as e:
            log.info("local text answer failed: %s", e)
            return None

    # ------------------------------------------------------------ the mouse (2026-11-26)
    async def where_is_mouse(self) -> str:
        """"Where's my mouse?": where the pointer is on the screen (exact, from Windows) + what it is on (one look)."""
        try:
            _, place = await asyncio.to_thread(screen.pointer_place)
        except Exception as e:
            log.info("pointer position failed: %s", e)
            place = ""
        # where = exact and instant (said right away); what it's on = the look, spoken after it as it's written
        lead = f"It's {place}." if place else ""
        speak = self._streamer()
        if lead and speak:
            await speak(lead)
        self.streamed = False
        out = await self.look_at_screen("What is my mouse pointer on? One short sentence, like: It's on the Discord "
                                        "icon in the taskbar.", "mouse", "say", stream=True)
        if out.startswith("Screen look failed"):
            return out if lead and speak else f"{lead} {out}".strip()
        if lead and speak and not self.streamed:         # a reader that doesn't stream (Claude, Codex)
            await speak(out)
        return f"{lead} {out}".strip()

    async def _ask_image(self, img, text: str, max_tokens: int = 120) -> str | None:
        """One question about a PIL image to the local model (Qwen3.5 + its vision file in Bionic): free, nothing
        leaves the PC. None = Bionic / vision isn't there or it failed. Tests replace this (conftest)."""
        import base64
        import io
        if not await self.lm_up():
            await asyncio.to_thread(self.start_bionic)
            if time.time() - self._bionic_started < BIONIC_BOOT_S:
                self.hold_on("Let me look.")
            if not await self.wait_bionic():
                return None

        def jpeg() -> bytes:
            im = img
            if max(im.size) > screen.MAX_SIDE:
                k = screen.MAX_SIDE / max(im.size)
                im = im.resize((round(im.width * k), round(im.height * k)))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
            return buf.getvalue()
        try:
            async with httpx.AsyncClient(timeout=90) as client:
                model = await self._lm_model(client, announce="Let me look.")
                if not model:
                    return None
                self.last_used = time.time()
                data = base64.b64encode(await asyncio.to_thread(jpeg)).decode()
                r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json={
                    "model": model, "temperature": 0, "max_tokens": max_tokens, "reasoning_effort": "none",
                    "messages": [{"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
                        {"type": "text", "text": text}]}]})
                r.raise_for_status()
                out = r.json()["choices"][0]["message"].get("content") or ""
                return re.sub(r"(?s)<think>.*?</think>", "", out).strip()
        except Exception as e:
            log.info("local vision failed: %s", e)
            return None

    async def _locate(self, img, target: str) -> tuple[int, int] | None:
        """The center of `target` in img, in img pixels; None = not there. Qwen answers boxes on a 0-1000 grid of the
        image (measured 2026-11-26: 6 of 8 screen targets within 25 px; look-alike icons get mixed up)."""
        out = await self._ask_image(img, f"Locate {target} in this image of a Windows screen. Output its bounding "
                                         "box as JSON: [{\"bbox_2d\": [x1, y1, x2, y2], \"label\": \"...\"}]. If it "
                                         "is not in the image, output [].")
        box = parse_box(out or "")
        if not box:
            log.info("click: %r not found (%r)", target, (out or "")[:120])
            return None
        return (round((box[0] + box[2]) / 2000 * img.width), round((box[1] + box[3]) / 2000 * img.height))

    async def _name_at(self, img, x: int, y: int) -> str:
        """What is at (x, y) of img, in a few words ("Discord", "Close button"): the check before a click, and what
        Jarvis says he clicked. A small zoomed crop with a ring (yes/no questions were wrong 4 of 13 times)."""
        side = 300
        l = min(max(0, x - side // 2), max(0, img.width - side))
        t = min(max(0, y - side // 2), max(0, img.height - side))
        crop = screen.mark(img.crop((l, t, min(img.width, l + side), min(img.height, t + side))), x - l, y - t)
        crop = crop.resize((crop.width * 2, crop.height * 2))
        out = await self._ask_image(crop, "What is inside the red circle? Name it in 1 to 4 words (for an app icon, "
                                          "the app name).", max_tokens=16)
        out = re.sub(r"[\"'`*.\[\]{}]", "", (out or "").splitlines()[0] if out else "").strip()
        return " ".join(out.split()[:6])

    async def click_on_screen(self, target: str, button: str = "left") -> str:
        """click_on_screen tool: find what the user named in ONE screenshot (the part they named, if any), check what is
        there, then click. Not sure it's the right thing, or it sounds risky (delete, send, buy...)? The pointer is
        only put on it and Jarvis asks: "click" then clicks there (2026-11-26, the user's request).
        button: left | right | double | move (only put the pointer there)."""
        button = button if button in ("left", "right", "double", "move") else "left"
        target = SCREEN_WORDS.sub("", re.sub(r"\s+", " ", str(target or "")).strip(" .?!")).strip()
        target = re.sub(r"^(?:on |at )?(?:the |that |this |my )?", "", target, flags=re.I).strip() or "it"
        if HERE_WORDS.match(target.lower()):            # "click here" / "click it": where the pointer is now
            if button == "move":
                return "The pointer is already there."
            (x, y), _ = await asyncio.to_thread(screen.pointer_place)
            self._click_offer = None
            return await asyncio.to_thread(actions.click_at, x, y, button)
        order = parse_ordinal(target)                    # "the first one" / "the second video"
        if order and order[2]:                           # "the first one, how to make a big game alone": its title
            target, order = order[2], None
        if order:
            target = f"{order[0]} {order[1] or 'one'}"
        said = self._said or target
        region = screen.parse_region(said)               # "...at the top right" = more detail where it is
        try:
            img, (bl, bt, _, _) = await asyncio.to_thread(screen.grab_plain, region)
        except Exception as e:
            log.exception("screenshot for a click failed")
            return f"Click failed: I couldn't take a screenshot ({e})."
        pt = await self._locate(img, ordinal_target(order[0], order[1]) if order else target)
        if pt is None:
            return f"I couldn't find the {target} on the screen." if order else \
                f"I couldn't find {target} on the screen."
        label = await self._name_at(img, *pt)
        if order:
            # a name can't confirm "the first one": sure = it named something there, and it isn't the tab strip or
            # the taskbar (where "first one" went before the clearer question)
            edge = region == "full" and not 0.05 * img.height < pt[1] < 0.95 * img.height
            sure = bool(label) and not edge
        else:
            sure = names_match(target, label)
        if not sure and not order:                       # look again, zoomed in around the first guess
            cw, ch = min(900, img.width), min(506, img.height)
            l = min(max(0, pt[0] - cw // 2), img.width - cw)
            t = min(max(0, pt[1] - ch // 2), img.height - ch)
            crop = img.crop((l, t, l + cw, t + ch))
            pt2 = await self._locate(crop, target)
            if pt2:
                pt2 = (l + pt2[0], t + pt2[1])
                label2 = await self._name_at(img, *pt2)
                if names_match(target, label2):
                    pt, label, sure = pt2, label2, True
        x, y = bl + pt[0], bt + pt[1]
        # say its name when it shares a word with what was asked ("Discord"); else the user's words ("the clock",
        # not "Time")
        plain = set(re.findall(r"[a-z0-9]+", target.lower())) - CLICK_STOP
        what = label if label and (order or not sure or plain & set(re.findall(r"[a-z0-9]+", label.lower()))) else (
            f"the {target}" if sure else label or target)     # "the first video": say its title
        log.info("click: %r -> %r at (%d, %d), sure=%s", target, what, x, y, sure)
        await self._show_click(img, pt, f"{screen.SPOKEN.get(region, 'the screen')} (to find {target})")
        if not sure or button == "move" or RISKY_CLICK.search(target) or RISKY_CLICK.search(what):
            await asyncio.to_thread(actions.click_at, x, y, "move")
            if button == "move" and sure:
                return f"The pointer is on {what}."
            self._click_offer = ("left" if button == "move" else button, time.time())
            lead = (f"The pointer is on {what}." if sure else
                    f"I'm not sure. The pointer is on what looks like {what}." if label else
                    f"I'm not sure. I put the pointer where I think {target} is.")
            return f"{lead} Say click to {'double-click' if button == 'double' else 'right-click' if button == 'right' else 'click'} it."
        self._click_offer = None
        done = await asyncio.to_thread(actions.click_at, x, y, button)
        return f"{done[:-1]} {what}."

    async def _show_click(self, img, pt: tuple, where: str) -> None:
        """What he was about to click, in his /admin conversation (like a look): a small copy with a ring."""
        if not hasattr(self.hub, "screen_seen"):
            return
        try:
            SHOT = screen.SHOT_DIR / f"click-{os.getpid()}-{int(time.time() * 1000)}.jpg"
            SHOT.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(lambda: screen.mark(img, *pt).save(SHOT, "JPEG", quality=85))
            name = await asyncio.to_thread(screen.keep_for_chat, str(SHOT))
            SHOT.unlink(missing_ok=True)
            if name:
                await self.hub.screen_seen(name, where)
        except Exception:
            log.exception("click copy for the chat failed")

    def look_args(self, args: dict) -> dict:
        """look_at_screen as the local model asked for it, about what the user REALLY said: asked for "a whole
        screenshot", it once looked three times with questions from earlier in the conversation (2026-11-26).
        The region the user's words name wins; the model's only when they name none."""
        said = (self._said or "").strip()
        named = screen.parse_region(said) if said else "full"
        region = str(args.get("region") or "")
        if named != "full" or region not in screen.REGIONS or WHOLE_SCREEN.search(said):
            region = named
        return {"question": said or str(args.get("question") or ""), "region": region,
                "deliver": "copy" if args.get("deliver") == "copy" else "say"}

    def _streamer(self):
        """A speak-as-it-comes callback for an answer that IS the reply (marks it streamed, so the hub doesn't say it
        again); None when nothing speaks (tests, the eval)."""
        cb = getattr(self, "_on_sentence", None)
        if cb is None:
            return None

        async def speak(part: str) -> None:
            self.streamed = True
            await cb(part)
        return speak

    def set_vision(self, engine: str) -> None:
        """Who reads screenshots: local (free, Bionic) | claude (eyes kept warm) | codex. The Claude eyes process
        runs only while Claude is the pick."""
        self.vision = engine if engine in VISION_ORDER else "claude"
        if self.vision != "claude":
            threading.Thread(target=self.eyes.stop, daemon=True).start()
        else:
            self.warm_eyes()

    def warm_eyes(self) -> None:
        """Start the eyes process ahead of time (hub start, wake word): it costs nothing until a look."""
        if self.vision == "claude" and not self.eyes.limit():
            threading.Thread(target=self.eyes.warm, daemon=True).start()

    async def _codex_once(self, prompt: str, image: str, timeout: float = 60) -> str | None:
        """One `codex exec` with the screenshot attached: read-only sandbox, nothing saved (--ephemeral), from
        sanad/.jarvis (agents.py hides that folder's sessions from the phone). Only its last message is kept.
        None = no Codex / it failed. Tests replace this (conftest)."""
        import agent_runner
        import shutil
        exe = agent_runner.codex_exe() or shutil.which("codex")
        if not exe:
            log.info("codex: not installed")
            return None
        JARVIS_CWD.mkdir(exist_ok=True)
        answer = Path(image).with_suffix(".txt")
        try:
            r = await asyncio.to_thread(
                subprocess.run, [exe, "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                                 "--color", "never", "-i", image, "-o", str(answer), prompt],
                cwd=JARVIS_CWD, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
            out = answer.read_text(encoding="utf-8").strip() if answer.exists() else ""
            if r.returncode != 0 or not out:
                log.info("codex exec failed (exit %s): %r", r.returncode, (r.stderr or "")[-200:])
                return None
            return out
        except Exception as e:
            log.info("codex exec failed: %s", e)
            return None
        finally:
            answer.unlink(missing_ok=True)

    async def ask_claude(self, question: str, deliver: str = "say") -> str:
        """ask_claude tool (local brain only): a bigger model for writing and hard questions. deliver: say (the
        answer goes back to the local model) | type (typed at the PC's cursor) | copy (to the clipboard)."""
        question = str(question or "").strip()
        if not question:
            return "Ask Claude failed: I need the request."
        written = deliver in ("type", "copy")
        prompt = (("Write exactly the text requested below, ready to paste: no introduction, no quotes, no "
                   "markdown, no notes before or after it. " if written else
                   "Answer for a voice assistant: plain sentences, no markdown, at most 120 words, key point first. ")
                  + f"Today is {time.strftime('%A %d %B %Y')}.\n\nRequest: {question}")
        try:
            out = await self._claude_once(prompt, self.claude.model or "sonnet", timeout=45)
        except claude_live.LimitReached as e:
            until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
            return f"Ask Claude failed: Claude's limit is used up until {until}."
        if not out:
            return "Ask Claude failed: no answer came back."
        if deliver == "type":
            done = await asyncio.to_thread(actions.type_text, out)
            return f"{done} Claude wrote {len(out.split())} words at the cursor, starting: {out[:120]}"
        if deliver == "copy":
            done = await asyncio.to_thread(assist.copy_to_clipboard, out)
            return f"{done} Claude's text ({len(out.split())} words) starts: {out[:120]}"
        return "Claude's answer: " + out[:2000]

    # ------------------------------------------------------------ fallback: Claude Haiku via CLI
    async def _ask_claude(self, text: str) -> str:
        spec = json.dumps(CLAUDE_TOOLS, ensure_ascii=False)
        prompt = (f"{self.system(as_claude=True)}\nTools (JSON schema): {spec}\n\nUser said: \"{text}\""
                  f"{await self.recall_hint(text)}\n\n"
                  'Reply with ONLY a JSON object: {"tool": <tool name or null>, "args": {...}, "say": "<one short sentence>"}')
        self.route = "haiku"
        out = await self._claude_once(prompt, "haiku", timeout=30)
        m = re.search(r"\{.*\}", out or "", re.S)
        if not m:
            log.warning("haiku gave no JSON: %r", (out or "")[:200])
            return NOT_UNDERSTOOD
        plan = json.loads(m.group(0))
        say = plan.get("say") or "Done."
        tool, args = plan.get("tool"), plan.get("args") or {}
        if tool:
            result = await self.call_tool(tool, args)
            if tool == "ask_agent" or skills.is_info(tool, args) or any(f in result.lower() for f in FAIL_MARKERS):
                say = result if len(result) < 160 else say
        return tighten(say, acted=bool(tool) and not skills.is_info(tool, args))

    # ------------------------------------------------------------ learning facts in the background (learn.py)
    async def _groq_once(self, system: str, user: str, max_tokens: int = 400) -> str | None:
        """One quiet Groq call (no tools, no streaming): the picked model, the next ones while it rests. None = no
        key, every model busy, or an error. Tests replace it (conftest: there's no key there anyway)."""
        if not groq.ready():
            return None
        async with httpx.AsyncClient(timeout=40) as client:
            for model in groq.order(self.groq_model):
                body = {"model": model, "temperature": 0, "max_tokens": max_tokens, **groq.extra(model),
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                try:
                    r = await client.post(groq.URL, json=body, headers=groq.headers())
                    if r.status_code == 429:
                        groq.mark_busy(model, r.headers, r.text)
                        continue
                    r.raise_for_status()
                    return r.json()["choices"][0]["message"].get("content") or ""
                except Exception as e:
                    log.info("Groq one-shot with %s failed (%s)", groq.name(model), str(e)[:120])
        return None

    async def extract_facts(self, system: str, user: str) -> str | None:
        """One quiet model call for learn.py. Groq first when it's the picked brain (what the user says goes there
        anyway; 2026-12-05: learning had always used Claude even then); the local model only when it's loaded already
        and the GPU isn't busy (a game); else one Claude Haiku call; None = try again later. Never loads a model."""
        if self.engine == "groq":
            out = await self._groq_once(system, f"Exchanges:\n{user}")
            if out is not None:
                return out
        st = await self._lm_state()
        if st.get("loaded"):
            busy = (await asyncio.to_thread(pcstats._gpu)).get("gpu", 0)
            if busy < GPU_BUSY:
                try:
                    async with httpx.AsyncClient(timeout=60) as client:
                        r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json={
                            "model": st["model"], "temperature": 0, "max_tokens": 400, "reasoning_effort": "none",
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
                        r.raise_for_status()
                        return r.json()["choices"][0]["message"].get("content") or ""
                except Exception as e:
                    log.info("learning with the local model failed (%s); trying Haiku", e)
            else:
                log.info("learning: GPU busy (%d%%), not using the local model", busy)
        try:
            return await self._claude_once(f"{system}\n\nExchanges:\n{user}", "haiku", timeout=60)
        except claude_live.LimitReached:
            return None

    # ------------------------------------------------------------ the Box: filing drops into the Brain (brainbox.py)
    async def organize_call(self, system: str, user: str, schema: dict | None = None) -> tuple[str | None, str]:
        """One big model call for the Box: (reply, who answered). settings.memory.organizer: auto = Claude Sonnet,
        else the local model; claude; local (nothing leaves the PC). `schema`: the JSON the local model must answer
        (brainbox.plan_schema). Tests replace the two calls (conftest)."""
        order = {"claude": ["claude"], "local": ["local"]}.get(brainbox.engine(), ["claude", "local"])
        for who in order:
            if who == "claude":
                try:
                    out = await self._claude_once(f"{system}\n\n{user}", "sonnet", timeout=420, stdin=True)
                except claude_live.LimitReached:
                    out = None
                if out:
                    return out, "Claude Sonnet"
            else:
                out = await (self._organize_local(system, user, schema) if schema else
                             self._organize_local(system, user))
                if out:
                    return out, self.local_name() + " (local)"
        return None, ""

    async def _organize_local(self, system: str, user: str, schema: dict | None = None) -> str | None:
        """The Box with the local model: loads it if needed (the user asked), JSON answer, up to 4k tokens. With a
        schema LM Studio constrains the answer to it (always valid JSON, only real category ids)."""
        try:
            st = await self._lm_state()
            if not st.get("loaded") and not await self.preload_gemma():
                return None
            st = await self._lm_state()
            body = {"model": st.get("model") or self.local_model, "temperature": 0.1, "max_tokens": 4096,
                    "reasoning_effort": "none",
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if schema:
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "brain_plan", "strict": True, "schema": schema}}
            async with httpx.AsyncClient(timeout=300) as client:
                r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json=body)
                if r.status_code >= 400 and schema:             # an LM Studio without structured output
                    body.pop("response_format")
                    r = await client.post(f"{LMSTUDIO_URL}/v1/chat/completions", json=body)
                r.raise_for_status()
                return r.json()["choices"][0]["message"].get("content") or None
        except Exception as e:
            log.info("box: the local model couldn't organize (%s)", e)
            return None

    async def organize_box(self, item_id: str) -> dict | None:
        """File one drop, then tell the user (phone + /admin toast and the activity feed)."""
        item = await brainbox.organize(item_id, self.organize_call)
        if item:
            text = (f"Brain: {item['name']} filed. {item.get('summary') or ''}" if item["status"] == "done"
                    else f"Brain: couldn't file {item['name']}. {item.get('note') or ''}")
            await self._tell(text.strip())
        return item

    async def tidy_box(self) -> dict:
        item = await brainbox.tidy(self.organize_call)
        await self._tell(f"Brain tidied: {item.get('summary') or ''}" if item["status"] == "done"
                         else f"Brain: couldn't tidy up. {item.get('note') or ''}")
        return item

    async def _tell(self, text: str) -> None:
        """A toast on the phone and /admin + a line in the activity feed (quietly nothing with a fake hub)."""
        for name in ("toast", "event"):
            fn = getattr(self.hub, name, None)
            try:
                if fn:
                    await (fn(text) if name == "toast" else fn("memory", text))
            except Exception:
                pass

    # ------------------------------------------------------------ play / pause that checks first
    async def _media_state(self) -> tuple[bool, dict | None]:
        """(known, state): what Windows says is playing right now (fresh read, not the 1.5 s poll)."""
        np_ = getattr(self.hub, "now_playing", None)
        if np_ is None:
            return False, None
        try:
            return True, await asyncio.wait_for(np_.read(), 1.5)
        except Exception as e:
            log.info("media state unknown (%s); pressing the key blind", e)
            return False, None

    async def _reminder(self, args: dict) -> str:
        """The reminder tool: add (time HH:MM + day, from the quick path or the LLM), list, cancel."""
        do = args.get("do") or "add"
        if do == "list":
            return reminders.list_text()
        if do == "cancel":
            words = str(args.get("words") or "").strip()
            items = reminders.upcoming()
            if not items:
                return "You have no reminders."
            if not words and args.get("one") and len(items) > 1:
                return (f"You have {len(items)} reminders. Say cancel the reminder to, and what it's for, "
                        "or cancel all reminders.")
            gone = reminders.remove(words=words) if words else reminders.remove()
            if not gone:
                return f"I couldn't find a reminder about {words}."
            await self.hub.reminders_changed()
            if len(gone) == 1:
                g = gone[0]
                return "Cancelled the reminder" + (f" to {g['label']}." if g.get("label") else
                                                   f" {reminders.when(g['at'], g.get('daily'))}.")
            return f"Cancelled {len(gone)} reminders."
        if do == "change":
            return await self._reminder_change(args)
        m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(args.get("time") or ""))
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            return "Reminder failed: I need a time, like 5 PM."
        day = str(args.get("day") or "").strip().lower()
        try:
            at = reminders.resolve(int(m[1]), int(m[2]), day, ap="24h")
        except ValueError:
            at = reminders.resolve(int(m[1]), int(m[2]), "", ap="24h")
        r = reminders.add(at, str(args.get("label") or ""), bool(args.get("daily")))
        await self.hub.reminders_changed()
        return reminders.set_text(r)

    async def _reminder_change(self, args: dict) -> str:
        """Rename one reminder and/or move it to another time, keeping it (the AI used to cancel + add)."""
        words = str(args.get("words") or "").strip()
        items = reminders.upcoming()
        if not items:
            return "You have no reminders."
        hits = reminders.matching(words) if words else items
        if words and not hits and len(items) == 1:
            hits = items                      # "rename the reminder about X" with X misheard: the only one
        if not hits:
            return f"I couldn't find a reminder about {words}."
        if len(hits) > 1:
            return f"You have {len(hits)} reminders. Say which one, by what it's for."
        r = hits[0]
        at = None
        t = str(args.get("time") or "").strip()
        if t:
            m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", t)
            if not m or int(m[1]) > 23 or int(m[2]) > 59:
                return "Reminder failed: I need a time, like 5 PM."
            day = str(args.get("day") or "").strip().lower()
            try:
                at = reminders.resolve(int(m[1]), int(m[2]), day, ap="24h")
            except ValueError:
                at = reminders.resolve(int(m[1]), int(m[2]), "", ap="24h")
        label = args.get("label")
        label = None if label is None else str(label).strip()
        daily = args.get("daily")
        if at is None and not label and daily is None:
            return "Reminder failed: tell me the new name or the new time."
        new = reminders.update(r["id"], at=at, label=label or None,
                               daily=None if daily is None else bool(daily))
        if not new:
            return "Reminder failed: it's gone already."
        await self.hub.reminders_changed()
        return "Changed. I'll remind you " + reminders.when(new["at"], new.get("daily")) + (
            f": {new['label']}." if new.get("label") else ".")

    async def _media_toggle(self, want: str, bare: bool = False) -> str | None:
        """want 'play' | 'pause'. A blind play/pause key toggles: "pause" when nothing plays would START it.
        Checks before and after, and says when the key changed nothing. bare "stop" with nothing playing -> None."""
        known, st = await self._media_state()
        playing = bool(st and st.get("playing"))
        if known and want == "pause" and not playing:
            if bare:
                return None
            return "It's already paused." if st else "Nothing is playing."
        if known and want == "play" and playing:
            return "It's already playing."
        out = await self.call_tool("media", {"key": "play_pause", "times": 1})
        if any(m in out.lower() for m in FAIL_MARKERS):
            return out
        if known:
            for _ in range(5):                               # Chrome/Spotify report the change within ~0.5 s
                await asyncio.sleep(0.3)
                _, after = await self._media_state()
                if bool(after and after.get("playing")) == (want == "play"):
                    break
            else:
                log.info("media key %s changed nothing (before: %s)", want, st)
                return ("I pressed pause, but it's still playing." if want == "pause"
                        else "I pressed play, but nothing started playing.")
        return "Paused." if want == "pause" else "Playing."

    # ------------------------------------------------------------ instant commands (no LLM)
    async def quick(self, text: str) -> str | None:
        """Common commands answered in milliseconds; anything else goes to the LLM."""
        self.route = "quick"
        pending, self._pending = self._pending, None        # "what should I search for?" waits for one answer only
        if pending and time.time() - pending[1] > PENDING_S:
            pending = None
        offer, self._click_offer = self._click_offer, None   # "Say click to click it." waits for one answer only
        if offer and time.time() - offer[1] > CLICK_OFFER_S:
            offer = None
        previous_search, self._last_search = self._last_search, None
        if GARBLED.search(text):                             # Icelandic/Cyrillic/Korean from noise or PC sound
            log.info("garbled transcript, not asking the LLM: %r", text[:120])
            return NOT_UNDERSTOOD
        # noise as letters or one word over and over ("S.T.R.S.T.R.S.T." paused a video; "Zeg, Zeg, Zeg, Zeg")
        words = [w.lower() for w in re.findall(r"[^\W\d_]+", text)]
        if len(words) >= 4 and (all(len(w) <= 2 for w in words) or len(set(words) - {"jarvis", "hey"}) <= 1):
            log.info("noise transcript, not asking the LLM: %r", text[:120])
            return NOT_UNDERSTOOD
        t = re.sub(r"[^\w\s']", " ", text.lower())
        t = re.sub(r"\s+", " ", t).strip()
        t = re.sub(r"^(hey |ok |okay )?(jarvis )?(please |can you |could you )?", "", t).strip()
        t = re.sub(r"\s+(please|for me|now|jarvis)$", "", t).strip()

        custom = re.fullmatch(r"(?:switch to|use) (?:my |the )?custom provider (.+?)[.!?]*", text.strip(), re.I)
        if custom:
            return await self.call_tool("set_brain", {"engine": "custom", "provider": custom[1]})
        if re.fullmatch(r"(?:make|set|change) (?:the |my )?(?:phone )?screensaver (?:to )?(?:bounce(?: like a dvd)?|drift)", t):
            return await self.call_tool("saver_motion", {"motion": "bounce" if "bounce" in t else "drift"})
        if re.fullmatch(r"(?:which|what) (?:ai |coding )?agents (?:are installed|do i have)(?: on (?:this|my) pc)?", t):
            return await self.call_tool("agent_connections", {"feature": "list"})
        if t in ("what is my router address", "what's my router address"):
            return await self.call_tool("router_address", {})
        router_set = re.fullmatch(r"set (?:the |my )?router address to (\S+)", text.strip().rstrip(".!?"), re.I)
        if router_set:
            return await self.call_tool("router_address", {"address": router_set[1]})
        # ---- the mouse (2026-11-26): "click the Discord icon", "click it", "where's my mouse"
        m = CLICK_HERE.match(t)
        if m or (offer and CLICK_YES.match(t)):
            kind = (m.group("kind") if m else None) or (offer[0] if offer else "left")
            return await self.call_tool("click_on_screen", {"target": "here", "button": kind})
        if WHERE_MOUSE.match(t) and len(t.split()) <= 10:
            return await self.call_tool("where_is_mouse", {})
        m = CLICK_ASK.match(t)
        if m and len(t.split()) <= 16:
            kind = m.group("kind") or "left"
            return await self.call_tool("click_on_screen", {"target": m.group("target"), "button": kind,
                                                            "move_only": bool(m.group("move")) or t.startswith(
                                                                ("hover", "point"))})
        m = PICK_ASK.match(t)
        if m and len(t.split()) <= 16 and parse_ordinal(m.group("target")) and not re.search(
                r"\b(?:sounds?|clips?|soundboard|timers?|reminders?|tasks?)\b", t):
            return await self.call_tool("click_on_screen", {"target": m.group("target"), "button": "left"})

        answer = tasklist.quick(text)
        if answer is not None:
            return answer
        m = AR_OPEN.match(t)
        if m and m.group(1).strip() in AR_APPS:          # "افتح يوتيوب" -> "open youtube"
            t = "open " + AR_APPS[m.group(1).strip()]

        answer = prayer_answer(t)
        if answer:
            return answer
        answer = learn.quick(t)              # "learn on your own" / "what did you learn" (before "remember …")
        if answer:
            return answer
        answer = memory.quick(t, text)      # "remember that…" / "what do you remember" / "forget that…"
        if answer:
            return answer
        answer = journal.quick(t)            # "what did we talk about yesterday" / "clear our conversation history"
        if answer:
            return answer
        if SOUND_STOP_BARE.match(t) and getattr(self.hub, "soundboard_busy", False) is True:
            return await self.hub.stop_sounds()
        barged = getattr(self.hub, "barged_at", None)
        just_cut = isinstance(barged, float) and time.time() - barged < BARGE_HUSH_S
        if SHUT_UP.match(t) or (just_cut and HUSH_AFTER_BARGE.match(t)):
            if hasattr(self.hub, "stop_speaking"):
                await self.hub.stop_speaking()
            self.silent = True                     # shown in the chat, never said
            return "Okay, I'll be quiet."
        m = MEDIA_STOP.match(t)
        if m:                                # "stop" / "pause the video": pause only if something really plays
            bare = t in ("stop", "hold")
            out = await self._media_toggle("pause", bare=bare)
            if out in (None, "Nothing is playing.") and getattr(self.hub, "webcam_on", False):
                return await self.call_tool("webcam_mode", {"on": False})     # nothing plays: the webcam is "it"
            return out or "Okay."
        # "Blade." / "Played." alone: "play" or "pause", Whisper can't tell (2026-11-26: said "pause" to a playing
        # video, got "I'm not sure what you're referring to with 'Blade'"). The media state decides; unknown = LLM
        if PLAY_OR_PAUSE.fullmatch(t.strip()):
            known, st = await self._media_state()
            if known:
                return await self._media_toggle("pause" if st and st.get("playing") else "play") or "Okay."
        if re.fullmatch(r"(?:(?:stop|cancel|never ?mind|nothing|forget it|no|nope|خلاص|لا|بس)(?: jarvis)?)(?: (?:no|nope|stop|thanks))*", t):
            return "Okay."                # nothing to stop; don't let Gemma claim it "stopped its actions"
        if HEAR_CHECK.match(t):
            return "Yes, I'm here."
        if HELP_ASK.match(t):
            return "I can do a lot. " + skills.help_text()
        if PANEL_CLOUD_ASK.match(t):
            return await self.call_tool("sanad_help", {"question": t})
        if MIC_ASK.match(t) and len(t.split()) <= 10 and hasattr(self.hub, "status_report"):
            return await self.call_tool("jarvis_status", {"topic": "mic"})
        m = VISION_SET.search(t)
        if m:
            said = m.group(1) or m.group(2)
            return await self.call_tool("set_vision", {"engine": said if said in ("codex", "claude") else "local"})
        if (CLIP_ASK.search(t) or CLIP_ASK.search(text)) and len(t.split()) <= 25:
            return await self.call_tool("read_clipboard", {"question": text.strip(), "stream": True})
        if (SCREEN_ASK.search(t) or THIS_THING.search(t)) and len(t.split()) <= 25:
            # the region from the user's own words: `t` lost a trailing "now", so "...my screen right now" was
            # read as "the right side" (2026-11-26)
            return await self.call_tool("look_at_screen", {"question": text.strip(), "region": screen.parse_region(text),
                                                           "deliver": "copy" if re.search(r"\bcopy\b", t) else "say",
                                                           "stream": True})    # the answer IS the reply: say it as it comes
        if TOP_PROCESSES.match(t):
            return await self.call_tool("sanad_inspect", {"topic": "processes"})
        if len(t.split()) <= 12 and hasattr(self.hub, "status_report"):
            topic = next((tp for pat, tp in SELF_STATUS if pat.search(t)), None)
            if topic:
                return await self.call_tool("jarvis_status", {"topic": topic})
        if THANKS.match(t):
            return "You're welcome."
        if ACK.match(t):
            return "Okay."
        # "turn off the PC" / "restart the computer" (Whisper hears PC as "BC" / "P C"): asks to confirm first
        m = re.fullmatch(r"(?:(?:turn|tell|switch|shut|power) (?:off|of|down)|shutdown|shut|close|restart|reboot)"
                         r"(?: the| my)? (?:pc|bc|p c|b c|computer|desktop|laptop)", t)
        if m or re.search(r"(طف|طفي|اطف|أطف|سكر)\S*\s+(ال)?(جهاز|كمبيوتر|بي ?سي)", text):
            kind = "restart" if re.match(r"(restart|reboot)", t) else "shutdown"
            return await self.hub.request_power(kind)
        if re.search(r"\b(what'?s|what is|which) (song|track|music|playing|this song)\b|\bwhat am i (listening|playing)\b"
                     r"|\bwhat song\b|\bnow playing\b", t):
            m = getattr(self.hub, "now_playing", None)
            st = m.state if m else None
            if not st:
                return "Nothing is playing on the PC."
            by = f" by {st['artist']}" if st.get("artist") else ""
            return f"{st['title']}{by}, in {st['app']}" + ("." if st.get("playing") else " (paused).")
        if re.search(r"\bclaude\b.*\b(usage|limit|limits|quota|left)\b|\b(usage|limit|quota)\b.*\bclaude\b", t):
            q = getattr(self.hub, "quota", None)
            if q is None or not q.enabled:
                return "Claude usage tracking is off. Turn it on in the admin page, under Claude."
            return q.summary()
        if WEATHER_ASK.search(t) and len(t.split()) <= 8 and not re.search(
                r"\b(?:gpu|cpu|pc|computer|laptop|phone|processor|graphics|card|battery|room|water|oven|tea)\b", t):
            return await asyncio.to_thread(weather.report, "tomorrow" if re.search(r"\btomorrow\b|بكرة|بكره|غدا", t) else "now")
        if MODEL_ASK.search(t):
            if self.engine.startswith("provider:"):
                return "I use " + self.engine_label() + "."
            if self.engine == "claude":
                return f"I'm thinking with Claude {self.claude.model.title()}, in the cloud."
            if self.engine == "groq" and groq.ready():
                return f"I'm thinking with {groq.name(self.groq_model)} on Groq, in the cloud."
            if await self.lm_up():
                return f"I'm thinking with {self.local_name()}, running locally in Bionic."
            return f"{self.local_name()} is selected, but Bionic is closed, so Claude is answering for now."
        m = ENGINE_SET.search(t)
        if m and hasattr(self.hub, "set_engine"):
            name = m.group(1) or m.group(2)
            if name in ("groq", "grok", "grog"):
                return await self.hub.set_engine("groq")
            local = name in ("gemma", "qwen", "local")
            return await self.hub.set_engine("gemma" if local else "claude",
                                             None if local or name == "claude" else name)
        if AI_WATCH.search(t):
            return await self.call_tool("tell_when_ai_done", {})
        if AI_STATUS.search(t):
            return await self.call_tool("ai_status", {})

        for pat, keys in KEY_INTENTS:                       # screenshot, show desktop, undo, copy, new tab...
            if re.fullmatch(pat, t):
                self.silent = True
                return await asyncio.to_thread(actions.hotkey, keys)
        # Jarvis's own loudness ("can you raise your own volume" used to raise the PC volume, 2026-11-19)
        m = re.fullmatch(r"(?:(?:speak|talk) (louder|up|quieter|softer|lower|down)|"
                         r"(raise|increase|lower|decrease|reduce) your (?:own )?(?:voice|volume)|"
                         r"(?:your|jarvis) (?:own )?(?:voice|volume) (up|down)|"
                         r"turn (?:yourself|your (?:own )?(?:voice|volume)) (up|down)|"
                         r"you(?:'re| are) too (loud|quiet|low)|i can't hear you(?: well)?)", t)
        if m and hasattr(self.hub, "set_voice_volume"):
            word = next((g for g in m.groups() if g), "louder")
            up = word in ("louder", "up", "raise", "increase", "quiet", "low") or t.startswith("i can't")
            return await self.hub.set_voice_volume("up" if up else "down")
        m = re.fullmatch(r"(?:(?:set|turn|put|change|make|bring)(?: the)?(?: pc| computer)? volume|"
                         r"(?:the )?(?:pc |computer )?volume)(?: level)?(?: (?:to|at|on))? (\d{1,3})(?: percent| per cent)?", t)
        if m:
            return await self.call_tool("set_volume", {"percent": int(m.group(1))})
        media_map = [
            (r"^(volume up|turn (it|the volume) up|louder)", ("volume_up", 5)),
            (r"^(volume down|turn (it|the volume) down|quieter|lower the volume)", ("volume_down", 5)),
            (r"^(mute|unmute)", ("mute", 1)),
            # "play despacito" isn't a toggle (it used to pause the video): only "play it / pause that / resume"
            (r"^(?:play|resume|pause|stop)(?: it| that| again| it again| playing)?$", ("play_pause", 1)),
            (r"^(next|skip)( track| song)?$", ("next", 1)),
            (r"^(previous|last|go back)( track| song)?$", ("previous", 1)),
        ]
        m = re.match(r"^(?:press|hit|push|tap)(?: the)? (.+?)(?: (once|twice|two|three|four|five|ten|\d+) times?| twice| once)?"
                     r"(?: (?:in|on) (?:the |my )?(?:pc|computer|keyboard))?$", t)       # "press enter in the PC"
        if m:
            keys = parse_keys(m.group(1))
            if keys:
                n = m.group(2)
                times = int(n) if n and n.isdigit() else NUMBERS.get(n or ("twice" if t.endswith("twice") else "once"), 1)
                self.silent = True
                for _ in range(max(1, min(times, 10))):
                    out = await asyncio.to_thread(actions.hotkey, keys)
                return out
        # a key name alone = press it: "Enter." right after typing went to the LLM ("I'm not sure what you're
        # referring to with Enter", 2026-11-26)
        m = re.fullmatch(r"(?:(?:ok|okay|and|now|then|yes|yeah|so) )*(enter|escape|esc|tab|backspace|back space|"
                         r"space ?bar|page up|page down)(?: key| button)?(?: (?:again|twice))?", t)
        if m:
            self.silent = True
            for _ in range(2 if t.endswith("twice") else 1):
                out = await asyncio.to_thread(actions.hotkey, parse_keys(m.group(1)))
            return out
        # ("type ..." never gets here: the hub turns it into typing mode first)
        if TIME_ASK.match(t):
            return "It's " + time.strftime("%I:%M %p").lstrip("0") + "."
        if DATE_ASK.match(t):
            d = time.localtime()
            return "Today is " + time.strftime("%A, ", d) + str(d.tm_mday) + time.strftime(" %B", d) + "."
        if reminders.LIST.match(t):
            return await self.call_tool("reminder", {"do": "list"})
        m = reminders.CANCEL_ONE.match(t)
        if reminders.CANCEL_ALL.match(t):
            return await self.call_tool("reminder", {"do": "cancel", "words": ""})
        if m:
            timers = getattr(self.hub, "timers", None)
            timers_on = isinstance(timers, list) and bool(timers)
            # "cancel the alarm" with a timer running and no reminder = the timer (TIMER_CANCEL below)
            if m.group(1) or " reminder" in t or (reminders.upcoming() and not timers_on):
                return await self.call_tool("reminder", {"do": "cancel", "words": m.group(1) or "", "one": True})
        m = reminders.RENAME.match(t)        # the AI cancelled + re-added, once claimed it without a tool (2026-11-24)
        if m:
            label = m.group(2).strip()
            return await self.call_tool("reminder", {"do": "change", "words": m.group(1) or "",
                                                     "label": label[:1].upper() + label[1:]})
        rem = reminders.parse(text)
        if rem:
            return await self.call_tool("reminder", {"do": "add", **rem})
        if TIMER_CANCEL.match(t):
            return await self.call_tool("timer", {"do": "cancel"})
        if TIMER_LEFT.match(t):
            return await self.call_tool("timer", {"do": "left"})
        if TIMER_SET.search(t):
            secs = parse_duration(t)
            if secs:
                lab = re.search(r"\b(?:to|for|about)\s+(?!\d|(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
                                r"fifteen|twenty|thirty|forty|fifty|sixty|half)\b)(.+)$", t)
                label = lab[1] if lab and not parse_duration(lab[1]) else ""
                return await self.call_tool("timer", {"do": "start", "seconds": secs, "label": label})

        if MEDIA_PLAY.match(t):
            return await self._media_toggle("play")
        for pat, (key, times) in media_map:
            if re.search(pat, t):
                if key == "play_pause":         # "pause it", "play it again": same checked toggle
                    return await self._media_toggle("pause" if re.match(r"(pause|stop)", t) else "play") or "Okay."
                return await self.call_tool("media", {"key": key, "times": times})
        if re.search(r"^lock (the )?(pc|computer|screen)", t):
            return await self.call_tool("lock_pc", {})
        if re.search(r"\b(web ?cam|webcamp|camera)\b", t):
            if re.search(r"\b(off|stop|close|end|disable|exit|quit)\b", t):
                return await self.call_tool("webcam_mode", {"on": False})
            if re.search(r"\b(on|start|open|mode|enable|turn on)\b", t):
                return await self.call_tool("webcam_mode", {"on": True})
        # webcam on + "close the cable" / "close your account" (both in the log): nothing else to close
        m = re.match(r"^(?:close|stop|end|exit|quit|turn off|switch off|shut)(?: off| down)?(?: the| your| my)?\s*(.*)$", t)
        if m and getattr(self.hub, "webcam_on", False) and len(t.split()) <= 4:
            if not m.group(1) or not await asyncio.to_thread(actions.find_app, m.group(1)):
                return await self.call_tool("webcam_mode", {"on": False})

        # "close this window / tab" = the window in front; "close discord" = that app's windows
        m = re.fullmatch(r"(?:close|quit|exit|kill|shut)(?: down)?(?: this| the| that| current)? (window|tab|app)", t)
        if m:
            self.silent = True
            return await asyncio.to_thread(actions.hotkey, "ctrl+w" if m.group(1) == "tab" else "alt+f4")
        m = re.fullmatch(r"(?:close|quit|exit|kill|shut down)(?: the| my)? (.+?)(?: app| application| program| window)?", t)
        if m and m.group(1) not in ("it", "that", "this", "everything", "all", "pc", "computer", "timer", "the timer"):
            if await asyncio.to_thread(actions.find_app, m.group(1)) or len(m.group(1).split()) <= 2:
                return await self.call_tool("close_app", {"name": m.group(1)})
        # Carry the query across an immediate change of search destination.
        switch = re.fullmatch(
            r"(?:(?:search(?: for)?|look up|find) (?:it|that|the same thing|that topic) (?:on|in) |"
            r"(?:try |and |actually )?(?:on )?)(youtube|google|the web)(?: instead)?", t)
        if switch and (previous_search or t != switch[1]):
            where = "youtube" if switch[1] == "youtube" else "web"
            if previous_search and time.monotonic() - previous_search[1] < MEMORY_S:
                return await self._search(previous_search[0], where)
            self._pending = (where, time.time())
            return "What should I search YouTube for?" if where == "youtube" else "What should I search for?"
        # "search YouTube for cats" / "search cats on YouTube" / "search inside the YouTube" (-> asks what)
        m = (re.match(r"^(?:search|look up|find)(?: for)?(?: (?:in|on|inside|with|using))?(?: the)? youtube(?: for)?(?: (.+))?$", t)
             or re.match(r"^(?:search|look up)(?: for)? (.+?) (?:on|in|inside) (?:the )?youtube$", t))
        if m:
            if not m.group(1):
                self._pending = ("youtube", time.time())
                return "What should I search YouTube for?"
            return await self._search(m.group(1), "youtube")
        m = re.match(r"^(?:find|search for|look for|where is|where are)(?: the| my)? files?(?: named| called)? (.+)$", t)
        if m:
            return await self.call_tool("search_files", {"query": m.group(1).strip()})
        m = re.match(r"^(?:search(?: up)?|google|look up)(?: the web| online| google)?(?: for)?(?: (.+))?$", t)
        if m:
            q = m.group(1) or ""            # "search in Chrome" used to search the web for "in chrome"
            q = re.sub(r"^(?:in|on|inside|with|using)(?: the)? " + SEARCH_WHERE + r"\b(?: for)?\s*", "", q)
            q = re.sub(r"^" + SEARCH_WHERE + r" for\s+", "", q)
            q = re.sub(r"\s+(?:on|in|with|using) (?:the )?(?:google chrome|chrome|google|browser|web|internet)$", "", q).strip()
            if not q:
                self._pending = ("web", time.time())
                return "What should I search for?"
            return await self._search(q, "web")

        if SOUND_STOP.match(t) and hasattr(self.hub, "stop_sounds"):
            return await self.hub.stop_sounds()
        m = SOUND_NUMBER.match(t)
        if m and hasattr(self.hub, "play_sound_named"):
            out = await self.hub.play_sound_named("number " + next(g for g in m.groups() if g))
            if out.startswith("Playing"):
                self.silent = True             # Jarvis talking would cover the sound in the headphones
            return out
        m = SOUND_BY_NAME.match(t)
        name = m and (m.group(1) or m.group(2))
        if name and name not in ("the", "my", "a", "sound", "sounds") and hasattr(self.hub, "play_sound_named"):
            out = await self.hub.play_sound_named(name)
            if out.startswith("Playing"):
                self.silent = True             # Jarvis talking would cover the sound in the headphones
            return out
        # "Play has has." / "Play hashas." without "soundboard" (went to the AI, 2026-11-23): only a near-exact name
        m = re.match(r"^(?:play|blay|blei|bley|plei) (.+)$", t)
        if m and getattr(self.hub, "has_sound_named", None) and await self.hub.has_sound_named(m.group(1)):
            out = await self.hub.play_sound_named(m.group(1))
            if out.startswith("Playing"):
                self.silent = True
            return out
        # "Play sad music." (the AI ran a web search and said "I found a few great playlists", 2026-11-24)
        m = re.match(r"^(?:play|put on)(?: me)?(?: some| a| the)? (.+? (?:music|songs?|playlist|nasheeds?|quran))$", t)
        if m:
            return await self._search(m.group(1), "youtube")
        if SOUNDBOARD.fullmatch(t) and hasattr(self.hub, "open_soundboard"):
            out = await self.hub.open_soundboard()
            return "Soundboard is open on the phone." if out.startswith("Soundboard") else out
        m = re.match(r"^(?:open|launch|start|run)(?: the| my)? (.+?)$", t)
        if m:
            target = re.sub(r"\s+(?:web|website|site|app|application|program)$", "", m.group(1).strip())   # "YouTube web"
            web = re.match(r"^(.+?) (?:on|in) (?:the )?(?:google chrome|chrome|browser|web)$", target)
            if web and web.group(1) in actions.WEB_APPS:          # "open whatsapp on chrome"
                return await self.call_tool("open_url", {"url": actions.WEB_APPS[web.group(1)]})
            folder = re.sub(r"\s*folder$", "", target).strip()
            if folder in actions.FOLDERS:
                return await self.call_tool("open_path", {"path": actions.FOLDERS[folder]})
            if (await asyncio.to_thread(actions.find_app, target) or target in actions.WEB_APPS
                    or target.split()[0] in ("cmd", "notepad", "calc")):
                return await self.call_tool("open_app", {"name": target})
            # "open discord and spotify": every part is an app -> open them all, no AI
            parts = [p.strip() for p in re.split(r"\s+and\s+|\s*,\s*", target) if p.strip()]
            if len(parts) > 1:
                found = [p for p in parts if p in actions.WEB_APPS or await asyncio.to_thread(actions.find_app, p)]
                if len(found) == len(parts):
                    outs = [await self.call_tool("open_app", {"name": p}) for p in parts]
                    bad = [o for o in outs if any(f in o.lower() for f in FAIL_MARKERS)]
                    return bad[0] if bad else "Opened " + " and ".join(o[7:].rstrip(".") for o in outs) + "."
            # "Open WhatsApp, Applik, Web.": an app followed by 1-2 garbled words
            words = target.split()
            for n in range(len(words) - 1, max(0, len(words) - 3), -1):
                head = " ".join(words[:n])
                if head in actions.WEB_APPS or (len(head) > 3 and await asyncio.to_thread(actions.find_app, head)):
                    log.info("open: %r matched on its first words %r", target, head)
                    return await self.call_tool("open_app", {"name": head})
        if pending and t and len(t.split()) <= 12:          # the answer to "What should I search for?"
            q = re.sub(r"^(?:search(?: for)?|look up|look for|find) ", "", t)
            return await self._search(q, pending[0])
        return None

    async def _search(self, query: str, where: str) -> str:
        if where == "youtube":
            out = await self.call_tool("open_url", {"url": "https://www.youtube.com/results?search_query="
                                                           + urllib.parse.quote_plus(query)})
        else:
            out = await self.call_tool("web_search", {"query": query})
        if any(m in out.lower() for m in FAIL_MARKERS):
            return out
        self._last_search = (query, time.monotonic())
        return f"Searching YouTube for {query}." if where == "youtube" else out

    # ------------------------------------------------------------ entry point
    async def handle(self, text: str, on_sentence=None) -> str:
        """Times every answer and keeps the last few (route + seconds) for the admin Jarvis tab
        (`loaded_state()["answers"]`, shown under each reply in the chat)."""
        t0 = time.time()
        self.route = ""
        self.screen_reader = ""
        self._said = text
        self._skill_saved_for = None
        try:
            reply = await self._handle(text, on_sentence)
            if self.route in ("gemma", "custom", "groq", "claude", "haiku") and not self.streamed:
                reply = fix_catch(reply)
            if self.route in ("quick", "gemma", "custom", "groq", "claude", "haiku") and not self.silent and reply != NOT_UNDERSTOOD:
                self.remember(text[:1000], reply[:1500])
                journal.add(text, reply, self.route)  # the diary: "what did we talk about yesterday" (journal.py)
                if self.route != "quick":           # a real conversation: maybe something to learn (learn.py)
                    learn.note(text, reply)
            return reply
        finally:
            self.unsure = False
            self.answers = (getattr(self, "answers", []) + [
                {"ts": round(time.time(), 2), "route": self.route or "?", "secs": round(time.time() - t0, 2)}])[-30:]

    async def _handle(self, text: str, on_sentence=None) -> str:
        """on_sentence(text): optional async callback to speak the answer while it is still being written.
        Afterwards self.streamed says whether the whole answer already went through it."""
        self.silent = False
        self.streamed = False
        self._held = False
        self._on_sentence = on_sentence     # look_at_screen speaks its answer while it is written
        try:
            fast = await self.quick(text)
            if fast:
                return fast
        except Exception:
            log.exception("quick path failed")
        if self.engine == "groq" or self.engine.startswith("provider:"):
            try:
                return await self._ask_lmstudio(text, on_sentence, cloud=True)
            except groq.Busy as e:
                log.info("Groq can't answer (%s); the local model or Claude answers", e)
            except Exception as e:
                log.warning("Cloud brain unavailable (%s); using fallback", type(e).__name__)
            self.streamed = False
            if not await self.lm_up():           # Bionic isn't started for a stand-in: Claude answers
                return await self._claude_fallback(text)
        elif self.engine == "claude":
            try:
                return await self._ask_claude_live(text)
            except claude_live.LimitReached as e:
                if not await self.lm_up():
                    return self._limit_reply(e)
                log.info("Claude's usage limit is used up; Gemma answers")
            except Exception as e:
                log.warning("Claude unavailable (%s); falling back to Gemma", e)
        elif not await self.lm_up():
            # Bionic closed: the hub starts it hidden (wake word / hub start); wait for it if it's starting,
            # else straight to the kept-open Claude, no 3-4 s of refused connections first
            await asyncio.to_thread(self.start_bionic)
            if time.time() - self._bionic_started < BIONIC_BOOT_S:
                self.hold_on()
            if not await self.wait_bionic():
                return await self._claude_fallback(text)
        try:
            return await self._ask_lmstudio(text, on_sentence)
        except Exception as e:
            self.streamed = False
            self.model = None
            log.warning("LM Studio unavailable (%s); falling back to Claude", e)
            if self.engine == "claude":          # the kept-open Claude already failed above
                return await self._haiku_fallback(text)
            return await self._claude_fallback(text)

    async def _claude_fallback(self, text: str) -> str:
        """Kept-open Claude, then one-shot Haiku. Neither when the account's usage limit is used up."""
        try:
            return await self._ask_claude_live(text)
        except claude_live.LimitReached as e:
            return self._limit_reply(e)
        except Exception as e:
            log.warning("Claude (kept open) failed (%s); one-shot Haiku", e)
        return await self._haiku_fallback(text)

    async def _haiku_fallback(self, text: str) -> str:
        try:
            return await self._ask_claude(text)
        except claude_live.LimitReached as e:
            return self._limit_reply(e)
        except Exception as e:
            log.exception("fallback failed")
            return f"Sorry, my brain is offline: {e}"

    def _limit_reply(self, e: "claude_live.LimitReached") -> str:
        """Said instead of "Sorry, I didn't get that." (what the user heard for every command on 2026-11-19)."""
        self.route = "limit"
        until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
        return f"Claude's limit is used up until {until}, and Bionic is closed. Open Bionic, or use a quick command."


# "Sorry, I didn't catch that. Could you please clarify what you need?" (hub.log, many times) and, for a real
# question, "Sorry, I didn't catch that. Which file and to whom...?" (2026-11-26 eval): the two halves disagree.
GENERIC_ASK = re.compile(r"\b(?:repeat|clarify|say (?:that|it) again|rephrase|what (?:you(?:'d)?|do you) (?:like|want|"
                         r"need|mean)|what you're (?:looking|asking)|help you with|want me to do something|"
                         r"what (?:did|do) you want me to do)\b", re.I)


# "I'm not sure what you're referring to with 'Blade'. Could you clarify?" (hub.log 2026-11-26, three times in a row
# for a misheard "pause"): the same as "didn't catch that", but longer, and /admin's Fix button never showed for it
VAGUE = re.compile(r"^(?:hmm[,.]?\s*)?(?:sorry[,.]?\s*)?i'?m not (?:sure|certain|clear on) what (?:you(?:'re| are)? "
                   r"(?:referring to|mean|talking about|asking(?: for)?)|.{1,30} means?)\b[^.!?]*[.!?]?", re.I)


# the whole reply is only "what did you want?" (background talk, eval with a filled Brain 2026-12-05: "Grrrr, good
# thing." -> "Did you want me to do something specific?"): the same as "didn't catch that". Not "How can I help?":
# that's the answer to a greeting.
ONLY_ASK = re.compile(r"^(?:sorry[,.!]?\s*)?(?:did you want me to do something(?: specific)?|what (?:did|do) you want "
                      r"me to do|is there something (?:specific )?you(?:'d like| want| would like) me to do)"
                      r"(?: for you)?(?: right now| now)?\s*[?.!]?$", re.I)


def vague_to_catch(reply: str) -> str:
    """A first sentence like "I'm not sure what you mean by X." -> "Sorry, I didn't catch that." (the rest stays:
    fix_catch then keeps a specific question or drops a generic 'Could you clarify?')."""
    if ONLY_ASK.match(reply.strip()):
        return NOT_UNDERSTOOD
    m = VAGUE.match(reply.strip())
    return NOT_UNDERSTOOD + reply.strip()[m.end():] if m else reply


def fix_catch(reply: str) -> str:
    """'Sorry, I didn't catch that.' + a generic question -> just the first part; + a specific question -> just
    the question (it did understand, it only needs a detail)."""
    if not reply.startswith(NOT_UNDERSTOOD) or len(reply) <= len(NOT_UNDERSTOOD) + 3:
        return reply
    rest = reply[len(NOT_UNDERSTOOD):].strip()
    return NOT_UNDERSTOOD if GENERIC_ASK.search(rest) or not rest.endswith(("?", "؟")) else rest


def first_sentences(s: str, words: int = 40) -> str:
    """At most ~40 words, cut at a sentence end: a failure is said in one breath, not read out whole."""
    if len(s.split()) <= words:
        return s
    out = ""
    for part in re.split(r"(?<=[.!?])\s+", s):
        if out and len((out + " " + part).split()) > words:
            break
        out = (out + " " + part).strip()
    return out if len(out.split()) <= words else " ".join(s.split()[:words]).rstrip(",;:") + "..."


def clean(s: str) -> str:
    s = s.replace(" → ", ", ").replace("→", ",")       # "admin → Drive" (the manual) reads badly aloud
    s = re.sub(r"[*_`#>]", "", s).strip()
    return s[:400]


# Filler the models add even when told not to (hub.log 2026-11-19: "Hello! How can I help you today?",
# "You're welcome! Is there anything else I can help you with?", "I raised the PC volume. Can you hear me now?")
FILLER = re.compile(
    r"^(?:how (?:can|may) i (?:help|assist)|what (?:else )?can i (?:do|help)|(?:is there )?anything else"
    r"|let me know|feel free|hope (?:this|that|it) helps|just (?:ask|let me know)|happy to help"
    r"|i'?m (?:always )?(?:here|happy|glad|ready) to help|what would you like)", re.I)
OPENER = re.compile(r"^(?:sure|of course|certainly|absolutely|great question|good question)\b[!,.]?(?:\s+|$)", re.I)
SENT_END = re.compile(r"(?<=[.!?؟])\s+")
MAX_SENTENCES = 3          # spoken answers stop here, whatever the model wrote
SLOW_ROUND_S = 8.0         # an LLM round slower than this is logged with where the time went
MAX_WORDS = 40             # ...or here: a further sentence is dropped if it would pass this (the first always stays)


def tighten(text: str, acted: bool = False, room: int = MAX_SENTENCES, fallback: bool = True,
            words: int = MAX_WORDS, first: bool = True) -> str:
    """A model's reply, short: no filler sentences, no "Sure!", at most `room` sentences and about `words` words.
    acted (a PC action ran): one sentence, and no follow-up question.
    fallback: when everything was filler, keep the text as written instead of saying nothing.
    first: this text starts the answer (its first sentence is kept even when long)."""
    short, _ = _tighten(text, acted, room, words, first)
    return short or (clean(text) if fallback else "")


def _tighten(text: str, acted: bool, room: int, words: int, first: bool) -> tuple[str, bool]:
    """-> (short text, True if it stopped because the answer was long enough)."""
    out = []
    for s in SENT_END.split(clean(text)):
        s = OPENER.sub("", s.strip())
        if not s or FILLER.match(s) or (acted and s.endswith(("?", "؟"))):
            continue
        n = len(s.split())
        if len(out) >= min(room, 1 if acted else room) or (n > words and not (first and not out)):
            return " ".join(out), True
        out.append(s[:1].upper() + s[1:])
        words -= n
    return " ".join(out), False
