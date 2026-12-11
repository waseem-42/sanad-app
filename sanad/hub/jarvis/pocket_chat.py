"""Sanad Pocket → Jarvis (2026-12-08): type to Jarvis on the S22 with any model the PC can reach.

User: "make in the app (S22) a panel so I can type for Jarvis in my phone with any model I want from my PC". Their
answers (Q&A 2026-12-08): its own tab; the model picked there is for this chat only (voice keeps Admin → Jarvis →
Thinks with); every local model in Bionic, Claude (Haiku / Sonnet / Opus), Groq and the custom providers; answers are
text on the phone only (never spoken); "PC actions" off by default, remembered; live typing with Stop, a photo or a
text file, a mic button (the PC's Whisper), and which model answered + how long it took under each reply.
Same evening: "make it exactly like Claude in the phone ... let me see my old chat": many chats like the Claude app
(a list with search, rename, delete; titles from the first message), Retry on the last answer, models with a short
description for the picker.

Storage (all gitignored): FILE = the index {model, actions, chats: [{id, title, created, updated, model, count}]},
DIR/chats/<id>.json = one chat's messages, DIR/img/<id>.jpg = photos sent. The single thread kept before the chat list
is moved into the first chat on load.

One answer at a time (for whichever chat). The answer runs as a task on the hub: the page follows it (`follow()`,
NDJSON), and when the phone sleeps or the page closes the answer still finishes and is saved; the page picks it up
again on return.

- Local (Bionic / LM Studio), Groq and custom providers: the OpenAI-compatible chat API, streamed with the brain's own
  `_stream_round` (it also hides a model's <think> part), with tool calls run through `brain.call_tool`.
- Claude: a kept-open `claude` process (claude_live, partial messages on) told to answer in plain text or with one
  `ACTIONS: [...]` line; made fresh after every answer, so the thread sent here is the only context it has.
- PC actions off: the model gets only READ_ONLY tools (look things up, never change the PC), and a tool outside them
  is refused even if a model asks for it.
"""
import asyncio
import base64
import json
import logging
import re
import shutil
import threading
import time
import uuid

import httpx

import httpssl

from jarvis import brain as brain_mod
from jarvis import claude_live
from jarvis import groq
from jarvis import me
from jarvis import providers
from jarvis import skills
from config import LMSTUDIO_URL, POCKET_CHAT_DIR, POCKET_CHAT_FILE

log = logging.getLogger("pocket_chat")

FILE = POCKET_CHAT_FILE
DIR = POCKET_CHAT_DIR       # chats/<id>.json + img/<id>.jpg
ID_RE = re.compile(r"[0-9a-f]{12}")
KEEP = 300                  # messages kept per chat (older ones drop off)
CHATS_MAX = 500             # chats kept (the oldest drop off, with their photos)
HISTORY_CHARS = 16000       # the recent thread sent with each message (~4k tokens)...
HISTORY_CHARS_SMALL = 6000  # ...less for the local model with every tool (its context is brain.JARVIS_CTX)
TEXT_MAX = 8000             # characters in one typed message
FILE_MAX = 60000            # characters of an attached text file
IMAGE_MAX = 5_000_000       # bytes of an attached photo (the page shrinks it to ~1600 px first)
ROUNDS = 6                  # model ↔ tools rounds for one answer
MAX_TOKENS = 2048           # one answer (Groq's free plan counts these per minute too)
CLAUDE_MODELS = (("haiku", "Claude Haiku", "Fastest, for quick answers"),
                 ("sonnet", "Claude Sonnet", "Smart and quick, for everyday work"),
                 ("opus", "Claude Opus", "Most capable, for hard problems"))
# PC actions off: these only look things up (nothing on the PC changes, nothing is spoken)
READ_ONLY = ("web_lookup", "calculate", "weather", "prayer_times", "jarvis_status", "sanad_help", "ai_status",
             "setup_guide")
# ...plus loading / unloading a local model (only the GPU changes; the same as the switch in the model picker)
CHAT_TOOLS = READ_ONLY + ("local_model",)
ACTIONS_OFF = ("PC actions are off in this chat, so I didn't do that. Turn on \"PC actions\" with the + button "
               "under the message box and ask again.")

# "Shut down the PC? Say yes to confirm." (server.request_power / request_pc_fix): the hub waits for a yes. A typed
# "yes" here answers it directly, never the model: on 2026-12-08 the model called power again (a new question each
# time) and then pressed a real Enter and typed "yes" into the PC to "confirm" it, and said it was shutting down.
ASKED = "Say yes to confirm."
CONFIRM_YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok|okay|confirm|do it|go ahead|ايه|ايوه|ايوا|اي|إي|نعم|"
                         r"اكيد|أكيد|تمام|طيب|يب)(?:\W+(?:please|do it|go ahead|sure))?\W*$", re.I)
CONFIRM_NO = re.compile(r"^\W*(?:no|nope|cancel|stop|don'?t|never ?mind|لا|لأ|الغ|الغي|ألغ|إلغاء|كنسل|وقف)\W*$",
                        re.I)
WAIT_FOR_YES = ("Not done: the user hasn't answered the question above yet. Stop here and tell them to reply "
                "\"yes\" (or tap Yes on the desk phone). Never press keys or type to confirm it yourself.")

CHAT_RULES = (
    "\nTYPED CHAT (this overrides rules 5, 6, 8 and 9 above and every 'reply exactly'): the user is typing to you in "
    "the Jarvis tab of the Sanad Pocket app on their phone, and your reply is shown there as text. It is never "
    "spoken. Answer as fully as the question needs; Markdown (short lists, **bold**, `code`, code blocks) is fine. "
    "Reply in the language the user writes in (Arabic is fine). The words are typed, not misheard: never answer "
    "'Sorry, I didn't catch that'. For hard requests and writing (an email, a plan, code), write the answer yourself "
    "here in the chat: no clipboard, no ask_claude, unless the user asks for that.\n{who}")
CHAT_OFF = (
    "You are Jarvis, the assistant inside Sanad, the user's desk helper app on their Windows PC. Never call the user "
    "by a name. The user is typing to you in the Jarvis tab of the Sanad Pocket app on their phone, and your reply is "
    "shown there as text (never spoken). Answer as fully as the question needs; Markdown (short lists, **bold**, "
    "`code`, code blocks) is fine. Reply in the language the user writes in.\n{who}"
    "PC ACTIONS ARE OFF in this chat: you can't open, close, type, click, play or change anything on the PC. If the "
    "user asks for that, say they can turn on \"PC actions\" with the + button under the message box. Your tools only look things "
    "up (and local_model loads or unloads a local AI model on the PC when the user asks): weather, prayer times, the web, maths, Sanad's manual (sanad_help), your own settings (jarvis_status), what's "
    "left to set up and what Claude Code / Codex are doing. Never guess live facts or numbers: use a tool. Never say you "
    "did something on the PC. Your own knowledge stops in the past: anything that may have changed is web_lookup.\n")
CLAUDE_FORMAT = (
    "\nHOW TO USE TOOLS: to run tools, reply with ONLY one line and nothing else:\n"
    'ACTIONS: [{{"tool": "<tool name>", "args": {{...}}}}]\n'
    "You then get the results and write your answer for the user. Without tools, just write the answer (plain text "
    "or Markdown). Only the tools below exist. Each message starts with the date and time, the PC state, and the "
    "conversation so far.\nTOOLS (JSON schema):\n{tools}\n")


def _now_line(brain) -> str:
    off = time.localtime().tm_gmtoff / 3600
    now = time.strftime("%A %d %B %Y, %I:%M %p") + f" (UTC{off:+g})"
    state = brain.state_line()
    return f"[Now: {now}]" + (f" [PC state: {state}]" if state else "")


def _clip(s: str, n: int = 400) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


class Busy(RuntimeError):
    pass


def img_path(iid: str):
    return DIR / "img" / (iid + ".jpg")


def _chat_path(cid: str):
    return DIR / "chats" / (cid + ".json")


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def title_for(text: str, image: bool = False, file: dict | None = None) -> str:
    """A chat's first title, from its first message (like the Claude app's list): about 6 words, one line."""
    words = " ".join(str(text or "").split())
    if not words:
        return ("About " + file["name"]) if file else ("A photo" if image else "New chat")
    words = re.sub(r"^(?:hey |hi |ok |okay )?(?:jarvis[,!.]?\s+)", "", words, flags=re.I) or words
    if len(words) <= 48:
        return words[:1].upper() + words[1:]
    cut = words[:48].rsplit(" ", 1)[0]
    return cut[:1].upper() + cut[1:] + "…"


# "Hey Jarvis" talks are kept as chats too (2026-12-08, user: "make the chat like Claude, the same from the phone, so I
# can see the old chats from my phone and PC"): one chat per day, "Hey Jarvis · Tue 8 Dec", index entry voice = date
VOICE_ROUTE = {"quick": "Quick", "groq": "Groq", "claude": "Claude", "haiku": "Claude Haiku", "gemini": "Gemini Live",
               "custom": "Custom provider", "codex": "Codex"}


def voice_title(t: float) -> str:
    return "Hey Jarvis · " + time.strftime("%a %d %b", time.localtime(t)).replace(" 0", " ")


def public(m: dict) -> dict:
    """A message as the page gets it: an attached file's text stays on the PC."""
    if isinstance(m.get("file"), dict) and "text" in m["file"]:
        m = {**m, "file": {k: v for k, v in m["file"].items() if k != "text"}}
    return m


class Chat:
    def __init__(self, brain):
        self.brain = brain
        self._asked = False                    # this answer asked "Say yes to confirm." (_tool)
        self._lock = threading.RLock()
        self.task: asyncio.Task | None = None
        self.live: dict | None = None          # the answer being written: {id, chat, text, tools, status, model}
        self.live_chat: str | None = None      # the chat that answer belongs to
        self.live_model = ""                   # ...and the model writing it
        self.followers: set[asyncio.Queue] = set()
        self.claude = claude_live.ClaudeLive("sonnet")
        self.claude.partial = True
        self.claude.timeout = 240
        self._names: dict[str, str] = {}       # local model id -> Bionic's display name (filled by models())
        self._cache: dict[str, list] = {}      # chat id -> its messages (read from disk on first use)
        self.prefs_state = {"model": "", "actions": False}
        self.index: list[dict] = []            # the chats, newest first
        self.voice_imported = False            # the old /admin conversation was copied in (import_voice, once)
        self._load()

    # ------------------------------------------------------------ the chats on disk
    def _load(self) -> None:
        try:
            d = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        self.prefs_state = {"model": str(d.get("model") or ""), "actions": d.get("actions") is True}
        self.voice_imported = d.get("voice_imported") is True
        self.index = [c for c in d.get("chats") or [] if isinstance(c, dict) and ID_RE.fullmatch(str(c.get("id")))]
        old = d.get("messages")                # the one thread before the chat list (2026-12-08 afternoon)
        if isinstance(old, list) and old:
            msgs = [m for m in old if isinstance(m, dict)]
            first = next((m for m in msgs if m.get("role") == "user"), {})
            cid, now = _new_id(), time.time()
            for m in msgs:                     # its photos lived straight in DIR
                src = DIR / (str(m.get("image")) + ".jpg")
                if m.get("image") and src.is_file():
                    img_path(m["image"]).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(img_path(m["image"])))
            self._write(cid, msgs)
            self.index.insert(0, {"id": cid, "title": title_for(first.get("text", ""), bool(first.get("image"))),
                                  "created": msgs[0].get("ts") or now, "updated": msgs[-1].get("ts") or now,
                                  "model": self.prefs_state["model"], "count": len(msgs)})
            self._save_index()
        self.index.sort(key=lambda c: -(c.get("updated") or 0))

    def _save_index(self) -> None:
        with self._lock:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({**self.prefs_state, "voice_imported": self.voice_imported, "chats": self.index},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(FILE)

    def messages(self, cid: str) -> list:
        if cid not in self._cache:
            try:
                got = json.loads(_chat_path(cid).read_text(encoding="utf-8"))
                self._cache[cid] = [m for m in got if isinstance(m, dict)] if isinstance(got, list) else []
            except (OSError, ValueError):
                self._cache[cid] = []
            while len(self._cache) > 30:      # a few chats in memory; the rest stay on disk
                self._cache.pop(next(k for k in self._cache if k != cid))
        return self._cache[cid]

    def _write(self, cid: str, msgs: list) -> None:
        with self._lock:
            del msgs[:-KEEP]
            _chat_path(cid).parent.mkdir(parents=True, exist_ok=True)
            tmp = _chat_path(cid).with_suffix(".tmp")
            tmp.write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
            tmp.replace(_chat_path(cid))
            self._cache[cid] = msgs

    def entry(self, cid: str | None) -> dict | None:
        return next((c for c in self.index if c["id"] == cid), None) if cid else None

    def _touch(self, cid: str, model_id: str = "") -> None:
        c = self.entry(cid)
        if not c:
            return
        c["updated"] = time.time()
        c["count"] = len(self.messages(cid))
        if model_id:
            c["model"] = model_id
        self.index.sort(key=lambda x: -(x.get("updated") or 0))
        for old in self.index[CHATS_MAX:]:
            self._drop(old["id"])
        self._save_index()

    def _drop(self, cid: str) -> None:
        for m in self.messages(cid):
            if m.get("image"):
                img_path(m["image"]).unlink(missing_ok=True)
        _chat_path(cid).unlink(missing_ok=True)
        self._cache.pop(cid, None)
        self.index = [c for c in self.index if c["id"] != cid]

    def listing(self, q: str = "") -> list[dict]:
        """The chats, newest first; q: only those whose title or messages have these words."""
        rows = self.index
        words = [w for w in q.lower().split() if w]
        if words:
            def hit(c):
                text = (c.get("title", "") + " " + " ".join(m.get("text", "") for m in self.messages(c["id"]))).lower()
                return all(w in text for w in words)
            rows = [c for c in rows if hit(c)]
        busy = self.live_chat if self.busy else None
        return [{**c, "busy": c["id"] == busy} for c in rows]

    def voice_turn(self, said: str, reply: str, route: str, secs: float, at: float | None = None) -> str:
        """One answered "Hey Jarvis" exchange -> that day's voice chat (made on the first one of the day). Its id.
        at: when it was answered (import_voice); None = now."""
        now = time.time() if at is None else at
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        with self._lock:
            c = next((c for c in self.index if c.get("voice") == day), None)
            if not c:
                c = {"id": _new_id(), "title": voice_title(now), "created": now, "updated": now, "model": "",
                     "count": 0, "voice": day}
                self.index.insert(0, c)
            label = (self.brain.local_name() if route == "gemma" else VOICE_ROUTE.get(route, "Jarvis"))
            msgs = self.messages(c["id"])
            msgs.append({"id": _new_id(), "role": "user", "text": said, "ts": now - max(0.0, secs), "voice": True})
            msgs.append({"id": _new_id(), "role": "jarvis", "text": reply, "ts": now, "model": label,
                         "secs": round(max(0.0, secs), 1), "voice": True})
            self._write(c["id"], msgs)
            if at is None:
                self._touch(c["id"])
            else:
                c["updated"], c["count"] = max(c.get("updated") or 0, now), len(msgs)
        return c["id"]

    def import_voice(self, items: list) -> int:
        """Once: the old /admin conversation (history.json: heard -> reply / toast pairs) becomes Hey Jarvis chats,
        so it isn't lost when /admin shows these chats instead (2026-12-08). How many exchanges were copied."""
        if self.voice_imported:
            return 0
        n = 0
        items = [i for i in items or [] if isinstance(i, dict)]
        for k, it in enumerate(items):
            said = str(it.get("text") or "").replace("📱", "").strip()
            if it.get("type") != "heard" or not said:
                continue
            nxt = next((x for x in items[k + 1:k + 8] if x.get("type") in ("heard", "reply", "toast")), None)
            if (not nxt or nxt.get("type") == "heard" or float(nxt.get("ts") or 0) - float(it.get("ts") or 0) > 120
                    or str(nxt.get("text") or "").startswith("Sorry, I didn't catch")):
                continue
            secs = nxt.get("secs")
            secs = float(secs) if isinstance(secs, (int, float)) else float(nxt["ts"]) - float(it["ts"])
            self.voice_turn(said, str(nxt.get("text") or ""), str(nxt.get("route") or nxt.get("source") or ""),
                            secs, at=float(nxt["ts"]))
            n += 1
        self.voice_imported = True
        self.index.sort(key=lambda x: -(x.get("updated") or 0))
        self._save_index()
        log.info("copied %d old Hey Jarvis exchanges into the chats", n)
        return n

    def view(self, cid: str | None) -> dict:
        c = self.entry(cid)
        here = bool(c) and self.busy and self.live_chat == cid
        return {"ok": True, "id": c["id"] if c else None, "title": c["title"] if c else "", "voice": bool(c and c.get("voice")),
                "model": self.prefs_state["model"], "actions": self.prefs_state["actions"],
                "messages": [public(m) for m in self.messages(cid)] if c else [],
                "busy": here, "live": self.live if here else None,
                "elsewhere": self.live_chat if self.busy and not here else None}

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def prefs(self, model: str | None = None, actions: bool | None = None) -> dict:
        if model is not None:
            self.prefs_state["model"] = model
        if actions is not None:
            self.prefs_state["actions"] = actions
        self._save_index()
        return {"ok": True, **self.prefs_state}

    def rename(self, cid: str, title: str) -> dict:
        c = self.entry(cid)
        if not c:
            raise ValueError("That chat isn't here any more.")
        title = " ".join(str(title or "").split())[:80]
        if not title:
            raise ValueError("Type a name for the chat.")
        c["title"] = title
        self._save_index()
        return {"ok": True, "title": title}

    async def delete(self, cid: str) -> dict:
        if not self.entry(cid):
            raise ValueError("That chat isn't here any more.")
        if self.busy and self.live_chat == cid:
            await self.stop()
        self._drop(cid)
        self._save_index()
        return {"ok": True}

    def prune(self, days, now: float | None = None) -> int:
        """Delete the chats nobody used for `days` days (settings chats.delete_after_days, 0 = keep them all).
        2026-12-09, user: "in the settings, an option to delete the rooms after a period of time". The chat being
        answered right now is kept. Returns how many went."""
        try:
            days = float(days or 0)
        except (TypeError, ValueError):
            days = 0
        if days <= 0:
            return 0
        cutoff = (now or time.time()) - days * 86400
        old = [c["id"] for c in self.index if (c.get("updated") or c.get("created") or 0) < cutoff
               and not (self.busy and self.live_chat == c["id"])]
        for cid in old:
            self._drop(cid)
        if old:
            self._save_index()
            log.info("deleted %d chat(s) not used for %g days", len(old), days)
        return len(old)

    # ------------------------------------------------------------ models
    async def models(self) -> list[dict]:
        """Everything the picker lists: {id, name, short, group, desc, vision (True / False / None = unknown), note}."""
        out = []
        try:
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=3) as client:
                r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            for m in r.json().get("models", []):
                if m.get("type") != "llm":
                    continue
                gb = round((m.get("size_bytes") or 0) / 1e9, 1)
                name = m.get("display_name") or m["key"]
                vision = bool((m.get("capabilities") or {}).get("vision"))
                self._names["local:" + m["key"]] = name
                ready = bool(m.get("loaded_instances"))
                # key / loaded / loading: the switch that loads or unloads it on the PC (2026-12-08)
                out.append({"id": "local:" + m["key"], "name": name, "short": name, "group": "On this PC",
                            "desc": "Free and private" + (", sees photos" if vision else "") + f" · {gb} GB",
                            "vision": vision, "note": "loaded" if ready else "", "key": m["key"], "gb": gb,
                            "loaded": ready, "loading": m["key"] in getattr(self.brain, "loading", ())})
        except Exception:
            out.append({"id": "local:", "name": "Jarvis's local model", "short": "Local", "group": "On this PC",
                        "desc": "Bionic is closed: it starts when you send", "vision": None, "note": ""})
        for key, name, desc in CLAUDE_MODELS:
            out.append({"id": "claude:" + key, "name": name, "short": name.split()[-1], "group": "Claude",
                        "desc": desc, "vision": True, "note": ""})
        if groq.ready():
            for mid, (name, _) in groq.MODELS.items():
                out.append({"id": "groq:" + mid, "name": name, "short": name, "group": "Groq",
                            "desc": "Very fast, in the cloud · text only", "vision": False, "note": ""})
        for row in providers.listed():
            out.append({"id": "provider:" + row["id"], "name": row["name"], "short": row["name"], "group": "Your providers",
                        "desc": row["model"], "vision": None, "note": ""})
        return out

    def identity(self, model_id: str) -> str:
        """What answers in this chat, for the model itself (2026-12-08: the user picked Claude Haiku, asked "which
        account are you using?" and was told "I think with Qwen, locally": jarvis_status's brain line is voice
        Jarvis's, and nothing said which Claude account the chat uses)."""
        kind = model_id.partition(":")[0]
        name = self.label(model_id)
        if kind == "claude":
            where = (f"{name}, Anthropic's model, through Claude Code on the PC, signed in to the Claude account "
                     f"(Claude Code profile) \"{getattr(self.claude, 'profile', '') or 'default'}\"")
        elif kind == "groq":
            where = f"{name.removesuffix(' (Groq)')}, on Groq's servers in the cloud"
        elif kind == "provider":
            where = f"{name}, the user's own custom AI provider"
        else:
            where = f"{name.removesuffix(' (local)')}, a local model running in Bionic (LM Studio) on the user's PC"
        return (f"WHO ANSWERS HERE: in this phone chat you are {where}; the user picked it in the chat's model picker. "
                "If asked which model or account you are, say exactly that. jarvis_status's 'I think with ...' line is "
                "voice Jarvis's own brain, not this chat's.\n")

    def label(self, model_id: str) -> str:
        kind, _, rest = model_id.partition(":")
        if kind == "claude":
            return next((n for k, n, _ in CLAUDE_MODELS if k == rest), "Claude")
        if kind == "groq":
            return groq.name(rest) + " (Groq)"
        if kind == "provider":
            return next((r["name"] for r in providers.listed() if r["id"] == rest), "Custom provider")
        return self._names.get(model_id, rest.split("/")[-1] or "Local model") + " (local)"   # Bionic's display name

    # ------------------------------------------------------------ sending
    def _check(self, model_id: str) -> None:
        if self.busy:
            raise Busy("Jarvis is still answering. Wait for him or press Stop.")
        kind = model_id.partition(":")[0]
        if kind not in ("local", "claude", "groq", "provider"):
            raise ValueError("Pick a model first.")
        if kind == "groq" and not groq.ready():
            raise ValueError("Groq has no key on this PC. Add it in Home → Setup (Groq key), then Jarvis → Settings → Brain.")

    async def send(self, chat_id: str | None, text: str, model_id: str, actions: bool, image: bytes | None = None,
                   file: dict | None = None) -> tuple[dict, dict]:
        """Starts the answer in that chat (a new one when chat_id is None or gone). Returns (the user's message as
        saved, the chat's entry). Raises Busy / ValueError."""
        self._check(model_id)
        c = self.entry(chat_id)
        if not c:
            now = time.time()
            c = {"id": _new_id(), "title": title_for(text, bool(image), file), "created": now, "updated": now,
                 "model": model_id, "count": 0}
            self.index.insert(0, c)
        msgs = self.messages(c["id"])
        msg = {"id": _new_id(), "role": "user", "text": text, "ts": time.time()}
        if image:
            msg["image"] = msg["id"]
            img_path(msg["id"]).parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(img_path(msg["id"]).write_bytes, image)
        if file:
            msg["file"] = {"name": file["name"], "chars": len(file["text"]), "text": file["text"]}
        history = [m for m in msgs if not m.get("error")]
        msgs.append(msg)
        self._write(c["id"], msgs)
        self.prefs_state.update(model=model_id, actions=actions)
        self._touch(c["id"], model_id)
        self._start(c["id"], msg, history, model_id, actions, image, file)
        return public(msg), c

    async def retry(self, chat_id: str, model_id: str, actions: bool) -> dict:
        """Write the chat's last answer again (with this model). Returns the user's message it answers."""
        self._check(model_id)
        c = self.entry(chat_id)
        msgs = self.messages(chat_id) if c else []
        if len(msgs) < 2 or msgs[-1].get("role") != "jarvis" or msgs[-2].get("role") != "user":
            raise ValueError("There's no answer to write again here.")
        msgs.pop()
        msg = msgs[-1]
        image = None
        if msg.get("image") and img_path(msg["image"]).is_file():
            image = await asyncio.to_thread(img_path(msg["image"]).read_bytes)
        f = msg.get("file") if isinstance(msg.get("file"), dict) and "text" in msg["file"] else None
        self._write(chat_id, msgs)
        self.prefs_state.update(model=model_id, actions=actions)
        self._touch(chat_id, model_id)
        self._start(chat_id, msg, [m for m in msgs[:-1] if not m.get("error")], model_id, actions, image,
                    {"name": f["name"], "text": f["text"]} if f else None)
        return public(msg)

    def answering_with(self, key: str) -> bool:
        """An answer is being written with this Bionic model right now (it mustn't be unloaded under it)."""
        return self.busy and self.live_model in ("local:" + key, "local:" if key == self.brain.local_model else None)

    def _start(self, cid, msg, history, model_id, actions, image, file) -> None:
        rid = _new_id()
        self.live_chat = cid
        self.live_model = model_id
        self.live = {"id": rid, "chat": cid, "text": "", "tools": [], "status": "", "model": self.label(model_id)}
        self.task = asyncio.create_task(self._run(rid, cid, msg, history, model_id, actions, image, file))

    async def stop(self) -> bool:
        if not self.busy:
            return False
        self.task.cancel()
        self.claude.abort()
        try:
            await asyncio.wait_for(asyncio.shield(self.task), 5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
        return True

    def _emit(self, ev: dict) -> None:
        for q in list(self.followers):
            q.put_nowait(ev)

    async def follow(self, after: str = "", chat_id: str | None = None):
        """The answer being written, as events: {"type": "live", ...} first (what's there so far), then "delta" /
        "tool" / "status", and "done" with the saved message. after: the id of the user's message this answer is for
        (a quick answer can be finished before the page starts following it: then "done" with the saved reply).
        Nothing running: one "idle"."""
        q: asyncio.Queue = asyncio.Queue()
        self.followers.add(q)
        try:
            if not self.busy or not self.live:
                msgs = self.messages(chat_id) if self.entry(chat_id) else []
                ids = [m.get("id") for m in msgs]
                if after and after in ids and ids.index(after) + 1 < len(ids):
                    yield {"type": "done", "chat": chat_id, "message": public(msgs[ids.index(after) + 1])}
                else:
                    yield {"type": "idle"}
                return
            yield {"type": "live", **self.live}
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    if not self.busy:
                        return
                    yield {"type": "ping"}
                    continue
                yield ev
                if ev["type"] == "done":
                    return
        finally:
            self.followers.discard(q)

    async def _run(self, rid, cid, msg, history, model_id, actions, image, file) -> None:
        t0 = time.time()
        live = self.live
        reply = {"id": rid, "role": "jarvis", "text": "", "ts": 0, "model": live["model"], "model_id": model_id,
                 "secs": 0}

        def piece(s: str) -> None:
            live["text"] += s
            self._emit({"type": "delta", "text": s})

        def status(s: str) -> None:
            live["status"] = s
            self._emit({"type": "status", "text": s})

        self._asked = False                            # a tool asked "Say yes to confirm." in this answer
        try:
            self.brain.last_used = time.time()
            kind = model_id.partition(":")[0]
            quick = await self._answer_confirm(msg.get("text") or "", history, actions)
            if quick:
                reply["model"] = "Jarvis"
                text = quick
            elif kind == "claude":
                text = await self._claude(model_id, msg, history, actions, image, file, piece, status)
            else:
                text = await self._openai(model_id, msg, history, actions, image, file, piece, status)
            reply["text"] = text.strip() or live["text"].strip() or "Done."
        except asyncio.CancelledError:
            reply["text"] = live["text"].strip()
            reply["stopped"] = True
        except claude_live.LimitReached as e:
            until = time.strftime("%I:%M %p", time.localtime(e.until)).lstrip("0")
            reply.update(text=f"Claude's usage limit is used up until {until}. Pick another model.", error=True)
        except Exception as e:
            log.warning("pocket chat answer failed (%s): %s", model_id, e, exc_info=True)
            reply.update(text=self._why(model_id, e), error=True)
        finally:
            reply["ts"] = time.time()
            reply["secs"] = round(time.time() - t0, 1)
            if live["tools"]:
                reply["tools"] = live["tools"]
            if self.entry(cid):                       # not when the chat was deleted meanwhile
                msgs = self.messages(cid)
                msgs.append(reply)
                try:
                    self._write(cid, msgs)
                    self._touch(cid)
                except OSError:
                    log.exception("could not save the pocket chat")
            self.live = None
            self._emit({"type": "done", "chat": cid, "message": reply})
            if model_id.startswith("claude:"):        # no hidden context: the next answer gets the thread from us
                threading.Thread(target=self.claude.fresh, daemon=True).start()

    async def _answer_confirm(self, text: str, history: list, actions: bool) -> str:
        """A typed yes / no right after this chat asked "Say yes to confirm." -> answers the hub's question itself
        (the same as saying it or tapping the desk phone's button). Also "cancel" while the PC counts down. "" = not
        that: the model answers."""
        hub = getattr(self.brain, "hub", None)
        yes, no = CONFIRM_YES.match(text), CONFIRM_NO.match(text)
        if not actions or hub is None or not (yes or no):
            return ""
        if no and time.time() < getattr(hub, "power_until", 0):
            return await hub.abort_power()
        last = next((m for m in reversed(history) if m.get("role") == "jarvis"), None)
        if not last or not any(ASKED in str(t.get("result", "")) for t in last.get("tools") or []):
            return ""
        pending = getattr(hub, "pending", None) or {}
        if not pending:
            return ("That question ran out (it waits 30 seconds), so nothing happened. Ask again and answer yes "
                    "within 30 seconds.") if yes else "Okay, nothing happened."
        return await hub.resolve_confirm(next(iter(pending)), bool(yes)) or "Done."

    def _why(self, model_id: str, e: Exception) -> str:
        kind = model_id.partition(":")[0]
        if isinstance(e, httpx.HTTPStatusError):
            code = e.response.status_code
            if kind == "provider":
                return providers.http_error(code)
            if kind == "groq" and code == 429:
                return "Groq's free plan is busy for this model right now. Wait a minute or pick another model."
            if code == 413:
                return "This chat got too long for this model. Start a New chat or pick a bigger model."
            return f"The model answered with an error (HTTP {code})."
        if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)) and kind == "local":
            return "Bionic (the local models) isn't answering. Open Bionic on the PC, or pick another model."
        if isinstance(e, httpx.TimeoutException):
            return "The model took too long to answer. Try again."
        return f"Something went wrong: {_clip(e, 200)}"

    # ------------------------------------------------------------ prompt pieces
    def _system(self, model_id: str, actions: bool, claude: bool) -> str:
        if not actions:
            s = CHAT_OFF.format(who=self.identity(model_id))
            facts = me.for_prompt()
            if facts:
                s += "YOUR BRAIN: what you know about the user (use it when it helps; never read it all out):\n" + facts + "\n"
            return s
        cloud = not claude and not model_id.startswith("local:")
        return self.brain.system(as_claude=claude, cloud=cloud) + CHAT_RULES.format(who=self.identity(model_id))

    @staticmethod
    def _user_text(msg: dict, file: dict | None) -> str:
        t = msg["text"]
        if file:
            t += f"\n\n[Attached file {file['name']}]\n{file['text']}"
        return t

    @staticmethod
    def _history(history: list[dict], budget: int) -> list[dict]:
        """The thread before this message, newest kept, oldest dropped to fit `budget` characters."""
        out, used = [], 0
        for m in reversed(history):
            t = m.get("text") or ""
            if m.get("image"):
                t = "[sent a photo] " + t
            if m.get("file"):
                t += f" [attached file {m['file'].get('name', '')}]"
            if m.get("stopped"):
                t += " [stopped]"
            if not t.strip():
                continue
            if used + len(t) > budget:
                break
            used += len(t)
            out.append({"role": "user" if m.get("role") == "user" else "assistant", "content": t})
        out.reverse()
        while out and out[0]["role"] != "user":         # some chat templates need user first
            out.pop(0)
        return out

    async def _tool(self, name: str, args, actions: bool, said: str, status) -> tuple[str, str]:
        """Runs one tool the model asked for -> (clean name, result)."""
        name = name.strip() if isinstance(name, str) else ""
        if name in skills.ALIASES:
            name = skills.ALIASES[name][0]
        if name not in skills.BY_NAME:
            return name, brain_mod.unknown_tool_reply(name)
        if not actions and name not in CHAT_TOOLS:
            return name, ACTIONS_OFF
        if self._asked:                              # waiting for the user's yes: nothing else runs meanwhile
            return name, WAIT_FOR_YES
        status(name.replace("_", " ").capitalize() + "…")
        self.brain._said = said                   # named_by_user (open_app) checks what was asked
        self.brain.unsure = False
        result = await self.brain.call_tool(name, args if isinstance(args, dict) else {})
        asked = str(result).endswith(ASKED)
        if name == "jarvis_status" and self.live_model and re.search(r"\bI think with\b|is picked, but", str(result)):
            result = (f"[This phone chat answers with {self.label(self.live_model)}. The brain line below is voice "
                      f"Jarvis's.] " + str(result))
        self.live["tools"].append({"name": name, "result": _clip(result, 300)})
        self._emit({"type": "tool", "name": name, "result": _clip(result, 300)})
        status("")
        if asked:                                   # the chip shows the question; the model also learns to stop
            self._asked = True
            result = (str(result) + " The user answers with their next message (or taps Yes on the desk phone). "
                      "Ask them and stop: nothing has happened yet.")
        return name, result

    # ------------------------------------------------------------ local / Groq / custom providers
    async def _local_instance(self, client: httpx.AsyncClient, key: str, status) -> str:
        """The picked Bionic model's instance id; loads it first if needed (brain.JARVIS_CTX, so Jarvis's idle unload
        frees it again). key "" = whatever Jarvis uses."""
        b = self.brain
        if not await b.lm_up():
            status("Starting Bionic…")
            await asyncio.to_thread(b.start_bionic)
            if not await b.wait_bionic():
                raise httpx.ConnectError("Bionic didn't start")
        if not key:
            inst = await b._lm_model(client)
            if not inst:
                raise RuntimeError("Bionic has no model downloaded.")
            return inst
        r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
        r.raise_for_status()
        m = next((m for m in r.json().get("models", []) if m.get("key") == key), None)
        if not m:
            raise RuntimeError("That model isn't in Bionic any more. Pick another one.")
        if m.get("loaded_instances"):
            return m["loaded_instances"][0]["id"]
        status(f"Loading {m.get('display_name') or key} on the PC…")
        r = await client.post(f"{LMSTUDIO_URL}/api/v1/models/load", timeout=240, json={
            "model": key, "context_length": brain_mod.JARVIS_CTX, "flash_attention": True, "parallel": 1})
        r.raise_for_status()
        return r.json().get("instance_id", key)

    async def _openai(self, model_id, msg, history, actions, image, file, piece, status) -> str:
        kind, _, rest = model_id.partition(":")
        url, headers, extra = "", None, {}
        said = msg["text"]
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=240) as client:
            if kind == "local":
                model = await self._local_instance(client, rest, status)
                extra = {"reasoning_effort": "none"}
                status("")
            elif kind == "groq":
                model, url, headers = rest, groq.URL, groq.headers()
                extra = groq.extra(rest)
            else:
                row = providers.read(rest)
                model, url, headers = row["model"], providers.endpoint(row), providers.headers(row)
            if actions:
                pool = (brain_mod.TOOLS if kind == "local" else
                        brain_mod.cloud_tools(said, bool(brain_mod.HOW_TO.search(said))))
            else:
                pool = [skills.BY_NAME[n].schema() for n in CHAT_TOOLS if n in skills.BY_NAME]
            tools = [{"type": "function", "function": t} for t in pool]
            budget = HISTORY_CHARS_SMALL if kind == "local" and actions else HISTORY_CHARS
            content: str | list = _now_line(self.brain) + " " + self._user_text(msg, file)
            if image:
                content = [{"type": "text", "text": content}, {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + base64.b64encode(image).decode()}}]
            messages = ([{"role": "system", "content": self._system(model_id, actions, claude=False)}]
                        + self._history(history, budget) + [{"role": "user", "content": content}])
            written = ""

            async def on_text(s: str) -> None:
                piece(s)

            for _ in range(ROUNDS):
                payload = {"model": model, "messages": messages, "tools": tools, "temperature": 0.4,
                           "max_tokens": MAX_TOKENS, **extra}
                if written and not written.endswith("\n"):
                    piece("\n\n")
                text, calls = await self.brain._stream_round(client, payload, on_text, url=url, headers=headers)
                written += text
                if not calls:
                    return self.live["text"]
                messages.append({"role": "assistant", "content": text, "tool_calls": calls})
                for c in calls:
                    f = c["function"]
                    raw = f.get("arguments") or "{}"
                    args = brain_mod.json_object(raw) if isinstance(raw, str) else None
                    if args is None:
                        result = brain_mod.BAD_TOOL_ARGS
                    else:
                        _, result = await self._tool(f.get("name"), args, actions, said, status)
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
                self.brain.last_used = time.time()
            return self.live["text"] or "I ran out of steps for this one. Ask again in smaller parts."

    # ------------------------------------------------------------ Claude
    async def _claude(self, model_id, msg, history, actions, image, file, piece, status) -> str:
        model = model_id.partition(":")[2]
        if model not in [k for k, _, _ in CLAUDE_MODELS]:
            raise ValueError("Pick Claude Haiku, Sonnet or Opus.")
        pool = ([t for t in brain_mod.CLAUDE_TOOLS] if actions else
                [skills.BY_NAME[n].schema() for n in CHAT_TOOLS if n in skills.BY_NAME])
        system = self._system(model_id, actions, claude=True) + CLAUDE_FORMAT.format(
            tools=json.dumps(pool, ensure_ascii=False))
        self.claude.configure(system, model)
        loop = asyncio.get_running_loop()
        gate = {"buf": "", "open": False, "tools": False}

        def on_text(s: str) -> None:              # reader thread: hold the start until it isn't "ACTIONS:"
            def run():
                if gate["tools"]:
                    return
                if gate["open"]:
                    piece(s)
                    return
                gate["buf"] += s
                head = gate["buf"].lstrip()
                if head.startswith("ACTIONS") or "ACTIONS:".startswith(head):
                    if head.startswith("ACTIONS:") or len(head) >= 8:
                        gate["tools"] = head.startswith("ACTIONS")
                        if not gate["tools"]:
                            gate["open"] = True
                            piece(gate["buf"])
                    return
                gate["open"] = True
                piece(gate["buf"])
            loop.call_soon_threadsafe(run)

        self.claude.on_text = on_text
        thread = "\n".join(("User: " if m["role"] == "user" else "Jarvis: ") + m["content"]
                           for m in self._history(history, HISTORY_CHARS))
        text = (_now_line(self.brain) + ("\nConversation so far:\n" + thread if thread else "")
                + "\n\nUser: " + self._user_text(msg, file))
        content: str | list = text
        if image:
            content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(image).decode()}},
                       {"type": "text", "text": text}]
        try:
            for _ in range(ROUNDS):
                gate.update(buf="", open=False, tools=False)
                if self.live["text"] and not self.live["text"].endswith("\n"):
                    piece("\n\n")
                out = (await asyncio.to_thread(self.claude.send, content)).strip()
                await asyncio.sleep(0)            # let the last pieces from the reader thread land first
                m = re.match(r"\s*ACTIONS:\s*(\[.*\])\s*$", out, re.S)
                if not m:
                    if not gate["open"]:          # nothing streamed (no partial messages): show it now
                        piece(out)
                    return self.live["text"]
                try:
                    acts = json.loads(m[1])
                except ValueError:
                    acts = None
                if not isinstance(acts, list):
                    content = "That ACTIONS line wasn't valid JSON. Send it again, or answer without tools."
                    continue
                results = []
                for a in acts[:6]:
                    if not isinstance(a, dict):
                        continue
                    name, result = await self._tool(a.get("tool"), a.get("args") or {}, actions, msg["text"], status)
                    results.append(f"- {name}: {result}")
                self.brain.last_used = time.time()
                content = "Tool results:\n" + "\n".join(results or ["(none ran)"]) + "\nNow write your answer for the user."
            return self.live["text"] or "I ran out of steps for this one. Ask again in smaller parts."
        finally:
            self.claude.on_text = None


# ------------------------------------------------------------ the mic button (Whisper on the PC)
def transcribe(voice, pcm: bytes) -> str:
    """16 kHz mono int16 PCM from Pocket's mic button -> text, English or Arabic (the voice pipeline's own Whisper)."""
    import numpy as np
    if voice is None or getattr(voice, "whisper", None) is None:
        raise RuntimeError("Jarvis's speech recognition isn't loaded on the PC (voice is off).")
    audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    if audio.size < 16000 * 0.3:
        return ""
    try:
        _, _, probs = voice.whisper.detect_language(audio)
        p = dict(probs)
        lang = "ar" if p.get("ar", 0) > p.get("en", 0) else "en"
    except Exception:
        lang = "en"
    segs, _ = voice.whisper.transcribe(audio, language=lang, beam_size=5, vad_filter=True,
                                       condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segs).strip()
