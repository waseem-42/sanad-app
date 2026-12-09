"""Pure phrase rules the hub checks before the AI (yes/no, allow/deny, repeat, speaker, PC sound, typing mode).
No side effects, so tests can import it (server.py can't be imported in tests: it opens the log, audio, adb)."""
import re

YES = re.compile(r"^\s*(yes|yeah|yep|confirm|do it|go ahead|sure|okay|ok)\b", re.I)
NO = re.compile(r"^\s*(no|nope|cancel|stop|never ?mind)\b", re.I)
# answers to a Claude Code permission prompt shown on the phone
# "Always" on the permission card: allow it and save a rule so the next one like it is allowed by itself
ALWAYS = re.compile(r"^\W*(?:jarvis\W+)?(?:(?:yes|yeah|ok|okay)\W+)?(?:always(?: (?:allow|approve|accept|yes))?(?: (?:it|this|that))?|"
                    r"(?:allow|approve|accept)(?: (?:it|this|that))? (?:always|from now on|every time|forever)|"
                    r"(?:allow (?:it |this |that )?and )?(?:don't|do not|never) ask (?:me )?(?:again|for this again)|دايم|دايما|دائما)\W*$", re.I)
ALLOW = re.compile(r"^\W*(?:jarvis\W+)?(allow|approve|accept|permit|yes|yeah|yep|go ahead|do it|okay|ok|sure)\b", re.I)
DENY = re.compile(r"^\W*(?:jarvis\W+)?(deny|reject|decline|refuse|block|no|nope|don't)\b", re.I)
# "repeat that" / "say that again" / "I couldn't hear you, repeat what you said" (2026-11-19: went to the LLM, which
# gave volume advice or "Sorry, I didn't catch that"): say the last answer again; a "can't hear" makes him louder first
REPEAT = re.compile(r"\b(?:repeat|say (?:it|that|this) again|say again|what did you (?:just )?say|"
                    r"come again|pardon|كرر|عيدها|عيد اللي قلت|وش قلت|ايش قلت)\b", re.I)
CANT_HEAR = re.compile(r"\b(?:can ?not|can't|cant|couldn't|could not|didn't|did not|don't) hear\b"
                       r"|ما سمعت|ما اسمعك|ما أسمعك", re.I)
SPEAK_PHONE = re.compile(r"\b(speak|talk|answer|reply|respond|voice|hear you)\b.*\b(phone|mobile)\b", re.I)
# all PC sound (YouTube, music…) out of the phone speaker / back to the PC. "sound"/"audio" = the PC's sound,
# "speak"/"voice" = Jarvis's own voice (SPEAK_PHONE / SPEAK_PC)
# "Sound, on, phone." went to the AI (it set the volume to 50); "Make the sound on the horn." (2026-11-24)
PC_AUDIO_ON = re.compile(r"\b(sound|sounds|audio)\b.*\b(on|in|inside|from|through|to|out of|and)\b\W*(?:(?:the|my)\W+)?"
                         r"(phone|mobile|horn)\b"
                         r"|\bphone (speaker|audio) (mode|on)\b|(الصوت|صوت).*(من|على|ع|في)\s*(ال)?جوال", re.I)
# "Bling the sound on the ABC." = bring the sound back to the PC (2026-11-24)
PC_AUDIO_OFF = re.compile(r"\b(sound|sounds|audio)\b.*\b(on|in|from|through|to|back to)\b\W*(?:(?:the|my)\W+)?"
                          r"(pc|bc|abc|computer|speakers?|headphones?|headset)\b|\b(sound|audio) back\b|\bphone (speaker|audio) off\b"
                          r"|(رجع|ارجع)\s*(ال)?صوت|(الصوت|صوت).*(من|على|ع|في)\s*(ال)?(كمبيوتر|سماع)", re.I)
# "type" / "dictation" / "start typing" / "I want to type" / "type what I say: hello" -> continuous dictation until
# "stop". Whatever comes after the trigger (minus "what I say" etc.) is typed as the first phrase.
DICTATE_ON = re.compile(
    r"^\W*(?:(?:hey|ok|okay)\W+)?(?:jarvis\W+)?(?:please |can you |could you |go |now |"   # "Hey, type." (2026-11-27)
    r"(?P<intent>let me |let's |lets |i want to |i wanna |i'd like to |i would like to |i need to |i have to |"
    r"i'm going to |i am going to |i'm gonna |ابي |أبي |ابغى |أبغى ))?"
    r"(?:(?:start|begin|turn on|enable|open|take)\s+)?"
    r"(?P<verb>typing|type|write|writing|dictation|dictate|dictating|dictation mode|typing mode|voice typing|"
    r"اكتب|كتابة|الكتابة)"
    r"(?:\s+(?:mode|on|now))*(?:\s+(?:for me|out|down|after me))?(?=\W|$)(?P<rest>.*)$", re.I | re.S)
# the part after "type" that is about the dictation, not text to type
DICTATE_META = re.compile(
    r"^\W*(?:(?:what|everything|whatever|all(?: of)?(?: what)?|anything) (?:i'm|i am|i'll|i) (?:saying|said|say|"
    r"tell you|dictate|speak)\b|(?:what )?i'm (?:going to|gonna) say|the following|(?:this|it|that)(?: down| out)?(?=\s*(?:[:.,!]|$))|after me|for me|"
    r"اللي اقوله|اللي أقوله|اللي بقوله|كل شي اقوله|كل شيء أقوله)"
    r"(?:\s+(?:right )?now)?(?:\s+(?:on|in|into) (?:the |this )?\w+)?\W*", re.I)
DICTATE_OFF = re.compile(
    r"^\W*(?:(?:hey |ok |okay )?jarvis\W*)?(?:ok(?:ay)?\W+)?(?:please\W+)?"
    r"(?:(?:stop|end|finish|cancel|exit|quit|close|done|enough)(?:\s+(?:the\s+)?(?:dictation|dictating|typing|"
    r"writing|it|now|please|jarvis))*|i'm done(?: typing)?|that's (?:it|all)|over and out|"
    r"stop stop|توقف|وقف|خلاص|بس|اسكت|انتهيت|ستوب|سطوب|ستب|استوب|ستاب|"
    # Saudi "وقف" heard as "وغف" / "وكف" (2026-11-26: typed into the document three times), "قف", "اوقف"
    r"وقّف|وغف|وگف|وكف|قف|اوقف|أوقف|خلاص خلاص)\W*$", re.I)
# Arabic typing: Whisper writes the English "stop" in Latin letters, short ("top" was typed, 2026-11-26)
DICTATE_OFF_AR = re.compile(r"^\W*(?:s?tops?|stob|stab|stub|stopp|stoop|stup|سأب)\W*$", re.I)
DICTATE_ENTER = re.compile(r"^\W*(?:jarvis\W+)?(new line|next line|press enter|enter|send it|سطر جديد)\W*$", re.I)
DICTATE_PARA = re.compile(r"^\W*(?:jarvis\W+)?(new paragraph|next paragraph|فقرة جديدة)\W*$", re.I)
DICTATE_UNDO = re.compile(r"^\W*(?:jarvis\W+)?(scratch that|delete that|undo that|undo|remove that|امسح|امسحها)\W*$", re.I)
# said while already typing, never typed: "Hey Jarvis" alone, or "type" again (2026-11-27: the user wasn't sure
# typing was on, "Hey Jarvis", "Hey Jarvis" and "Type" all landed in the document)
_AGAIN_VERB = r"(?:start\s+)?(?:typing|type|dictation|dictate|hype|taip)(?:\s+mode)?(?:\s+(?:on|now))?"
# A standalone "typing" is dictation text once the mode is active.
DICTATE_AGAIN = re.compile(r"^\W*هيا جالباس\W*$|^\W*(?!typing\W*$)(?:(?:hey|hi|ok|okay)\W+)?"
                           r"(?:jarvis(?:\W+" + _AGAIN_VERB + r")?|" + _AGAIN_VERB + r")\W*$",
                           re.I)
# "Jarvis, open chrome" while dictating: a command for Jarvis, not text
DICTATE_CMD = re.compile(r"^\W*(?:hey |ok |okay )?jarvis\W+(?P<cmd>\w.*)$", re.I | re.S)

_DICTATION_DOTS = str.maketrans("", "", ".…．。｡۔")


def format_dictation(text: str) -> str:
    """Format speech for the cursor after checking for dictation commands."""
    return text.lower().translate(_DICTATION_DOTS).strip()


# "type in Arabic" / "Arabic typing": this typing session in that language (commands are always English).
# 2026-11-24: the user speaks English to Jarvis and only sometimes types Arabic.
DICTATE_LANG = re.compile(r"^\W*(?:(?:in|into|with|using)\s+)?(?:the\s+)?(arabic|english)"
                          r"(?:\s+(?:language|mode|please|for me|now|letters))*(?=\W|$)\W*", re.I)
DICTATE_LANG_FIRST = re.compile(r"^\W*(?:(?:hey |ok |okay )?jarvis\W+)?(?:(?:start|begin)\s+)?(arabic|english)\s+"
                                r"(?=(?:typing|type|dictation|writing|dictate)\b)", re.I)
LANGS = {"arabic": "ar", "english": "en"}


def dictation_request_lang(text: str) -> tuple[bool, str, str | None]:
    """("Type in Arabic") -> (True, "", "ar"). Language None = the default from settings."""
    text = text.strip()
    lang = None
    m = DICTATE_LANG_FIRST.match(text)
    if m:
        lang, text = LANGS[m.group(1).lower()], text[m.end():]
    m = DICTATE_ON.match(text)
    if not m:
        return False, "", None
    rest = m.group("rest")
    if m.group("intent"):                   # "I need to write a message to Ali": a wish to type, not the text
        w = re.search(r"\b(arabic|english)\b", rest, re.I)
        return True, "", lang or (LANGS[w.group(1).lower()] if w else None)
    lm = DICTATE_LANG.match(rest)
    if lm:
        lang, rest = LANGS[lm.group(1).lower()], rest[lm.end():]
    if m.group("verb").lower().startswith("writ") and re.match(r"\W*(a|an|the|some|something|me|my|to)\b", rest, re.I):
        return True, "", lang               # "write a message to Ali" describes it; "write hello" is the text
    mm = DICTATE_META.match(rest)
    if mm:
        w = re.search(r"\b(arabic|english)\b", mm.group(0), re.I)    # "type what I say in Arabic" (META eats it)
        if w:
            lang = LANGS[w.group(1).lower()]
        rest = rest[mm.end():]
    lm = DICTATE_LANG.match(rest)           # "type what I say, in Arabic"
    if lm:
        lang, rest = LANGS[lm.group(1).lower()], rest[lm.end():]
    rest = re.sub(r"^[\s,.:;!?،-]+", "", rest).strip()
    if lang == "ar":
        rest = ""                           # it was heard as English: Arabic words come out as nonsense
    return True, rest, lang


def dictation_request(text: str) -> tuple[bool, str]:
    """("Type what I say. Hello there") -> (True, "Hello there"). (False, "") when it isn't a request to type."""
    on, rest, _ = dictation_request_lang(text)
    return on, rest
# "..., phone" / "... on the phone" / "... بالجوال" at the end: answer this one from the phone speaker
PHONE_TAIL = re.compile(r"[\s,،]+(?:(on|from|in|through|via|to|with) (?:the |my )?)?(phone|mobile|جوال|الجوال|بالجوال|عالجوال)\W*$", re.I)


def split_phone_suffix(text: str) -> tuple[str, bool]:
    m = PHONE_TAIL.search(text)
    if not m:
        return text, False
    before = text[:m.start()].rstrip(" ,،")
    if not before.strip() or (not m.group(1) and re.search(r"\b(my|your|the|a|this|that|open|call)$", before, re.I)):
        return text, False                      # "open my phone", "call phone" are not "answer on the phone"
    return before, True


STOP_ADHAN = re.compile(r"\b(stop|enough|quiet|silence|pause)\b|وقف|اسكت|خلاص", re.I)
SPEAK_PC = re.compile(r"\b(speak|talk|answer|reply|respond|voice|hear you)\b.*\b(pc|bc|p c|b c|computer|desktop|speakers?)\b", re.I)   # Whisper: "Speak in BC"
