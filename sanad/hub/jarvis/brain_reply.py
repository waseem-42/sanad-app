"""Answer clean-up: what the model wrote -> what Jarvis says (vague_to_catch, fix_catch, first_sentences,
clean, tighten). Split out of brain.py on 2026-12-09; `brain` re-exports it."""
from jarvis.brain_words import *  # noqa: F403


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


__all__ = [n for n in dir() if not n.startswith("__")]   # brain re-exports all of it (incl. _names)
