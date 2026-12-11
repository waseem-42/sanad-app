"""Jarvis's brain on Claude (subscription, via the `claude` CLI) with ~1 s answers.

Starting `claude -p` costs ~4 s per request, so one process stays open in stream-json mode and every request is a
new user message on its stdin (measured 0.8 s per answer with Sonnet). It has no built-in tools, hooks, MCP or
settings; it answers with JSON and the hub runs the actions (same whitelisted tools as Gemma).
The process is replaced every MAX_TURNS answers or after IDLE_RESTART_S of silence, so the context stays small."""
import json
import logging
import os
import re
import subprocess
import threading
import time

from config import CLAUDE_PROFILES, CREATE_NO_WINDOW, DEFAULT_PROFILE, JARVIS_CWD, claude_exe

log = logging.getLogger("claude")

MAX_TURNS = 40
IDLE_RESTART_S = 20 * 60
ANSWER_TIMEOUT_S = 15       # was 45: one stalled answer took 52.7 s (2026-11-18 16:37); a fresh process answers in ~7 s

FORMAT = (
    "\n\nHOW TO ANSWER: reply with ONLY one JSON object, no markdown, no code fences:\n"
    '{"actions": [{"tool": "<tool name>", "args": {...}}], "say": "<what Jarvis says out loud>"}\n'
    "- actions: the tools to run, in order (empty list if none). Only use the tools listed below.\n"
    "- say: short spoken English: a few words after an action, at most two short sentences (max 30 words) for an "
    "answer. No markdown, no emojis, no filler, never end with a question or an offer.\n"
    "- If you need a tool's result to answer (tools whose description starts with [answer], or a list action), "
    'put the tool in actions and set "say" to "". You will get the results and then reply with '
    '{"actions": [], "say": "..."}.\n'
    "- Never say you did something unless it is in actions. Garbled speech that is close to a harmless command "
    "(play, pause, volume, open an app, webcam, speak on phone/PC, Claude status): just do it, never ask "
    "\"Did you mean...?\". Only real nonsense gets: \"Sorry, I didn't catch that.\"\n"
    "- Each message starts with the current date and time in brackets, then the PC state (webcam, what is playing).\n"
    "TOOLS (JSON schema):\n")

# "You've hit your 5-hour limit · resets 3:40am (Asia/Riyadh)": retrying or starting another process (or the one-shot
# Haiku on the same account) only fails again, 4-6 s later each time (2026-11-19 log: every command -> "didn't get that")
LIMIT_RE = re.compile(r"hit your .*limit|usage limit|limit reached|rate.?limit", re.I)
RESET_RE = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d\d))?\s*([ap]m)", re.I)


class LimitReached(RuntimeError):
    """The subscription's usage limit is used up; `until` = epoch seconds when it resets (1 h if the message has no time)."""
    def __init__(self, msg: str, until: float):
        super().__init__(msg)
        self.until = until


def reset_time(msg: str) -> float:
    m = RESET_RE.search(msg)
    if not m:
        return time.time() + 3600
    h, mins = int(m[1]) % 12 + (12 if m[3].lower() == "pm" else 0), int(m[2] or 0)
    now = time.localtime()
    t = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, h, mins, 0, 0, 0, -1))
    return t + 86400 if t <= time.time() else t


class ClaudeLive:
    def __init__(self, model: str = "sonnet", profile: str = DEFAULT_PROFILE):
        self.model = model
        self.profile = profile
        self.system = ""
        self._p: subprocess.Popen | None = None
        self._turns = 0
        self._last = 0.0
        self._lock = threading.Lock()
        self.limited: LimitReached | None = None    # usage limit hit: no process, no request until it resets
        # Sanad Pocket's typed chat (2026-12-08, pocket_chat.py): long answers, written into the chat as they come
        self.timeout = ANSWER_TIMEOUT_S             # seconds for one answer
        self.partial = False                        # True: --include-partial-messages, text pieces go to on_text
        self.on_text = None                         # called from a reader thread with each new piece of text
        self._aborted = False                       # abort() was called: the answer in progress is not retried

    # ------------------------------------------------------------ process
    def _spawn(self) -> None:
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_PROFILES.get(self.profile, CLAUDE_PROFILES[DEFAULT_PROFILE]))
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        JARVIS_CWD.mkdir(exist_ok=True)
        # the prompt goes in a file: Jarvis's is ~30k characters and Windows caps a whole command line at 32k
        # (WinError 206 / FileNotFoundError: the kept-open Claude never started, 2026-12-05 .. 12-08)
        sysfile = JARVIS_CWD / f"system-{self.profile}-{self.model}-{id(self) % 100000}.txt"
        sysfile.write_text(self.system or "", encoding="utf-8")
        self._p = subprocess.Popen(
            [claude_exe(), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--model", self.model, "--tools", "", "--system-prompt-file", str(sysfile), "--no-session-persistence",
             "--strict-mcp-config", "--setting-sources", "", *(["--include-partial-messages"] if self.partial else [])],
            cwd=JARVIS_CWD, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=CREATE_NO_WINDOW)
        self._turns, self._last = 0, time.time()
        log.info("claude %s process started (pid %s)", self.model, self._p.pid)

    def _alive(self) -> bool:
        return self._p is not None and self._p.poll() is None

    def stop(self) -> None:
        p, self._p = self._p, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=5)
            except Exception:
                p.kill()

    def configure(self, system: str, model: str | None = None) -> None:
        """New system prompt (apps list changed) or model: the next request starts a fresh process."""
        with self._lock:
            if system == self.system and (model or self.model) == self.model:
                return
            self.system, self.model = system, model or self.model
            self.stop()

    def abort(self) -> None:
        """From another thread: end the answer being written now (Stop in the chat). No retry; the next send()
        starts a fresh process."""
        self._aborted = True
        p = self._p
        if p and p.poll() is None:
            p.kill()

    def limit(self) -> LimitReached | None:
        if self.limited and time.time() >= self.limited.until:
            log.info("claude usage limit should be reset now; trying again")
            self.limited = None
        return self.limited

    def warm(self) -> None:
        with self._lock:
            if not self._alive() and self.system and not self.limit():
                self._spawn()

    # ------------------------------------------------------------ one exchange
    def fresh(self) -> None:
        """Blocking but quick: drop this conversation and start an empty process (Jarvis's eyes after each look:
        no screenshot stays in its context, and the next look doesn't wait for a start)."""
        with self._lock:
            self.stop()
            if self.system and not self.limit():
                self._spawn()

    def send(self, text: str | list) -> str:
        """Blocking: one user message in (text, or content blocks such as an image + text), the model's text out.
        Restarts the process when needed (one retry)."""
        with self._lock:
            if self.limit():
                raise self.limited
            self._aborted = False
            for attempt in (1, 2):
                if self._alive() and (self._turns >= MAX_TURNS or time.time() - self._last > IDLE_RESTART_S):
                    log.info("claude process recycled (%d turns)", self._turns)
                    self.stop()
                if not self._alive():
                    self._spawn()
                try:
                    return self._exchange(text)
                except LimitReached as e:
                    self.stop()
                    self.limited = e
                    log.warning("claude usage limit (%s); not asking Claude until %s", e,
                                time.strftime("%H:%M", time.localtime(e.until)))
                    raise
                except Exception as e:
                    log.warning("claude exchange failed (attempt %d): %s", attempt, e)
                    self.stop()
                    if attempt == 2 or self._aborted:
                        raise

    def _exchange(self, text: str | list) -> str:
        p = self._p
        p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        p.stdin.flush()
        result: dict = {}
        done = threading.Event()

        def read():
            try:
                for line in p.stdout:
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") == "result":
                        result.update(ev)
                        break
                    if self.on_text and ev.get("type") == "stream_event":
                        e = ev.get("event") or {}
                        d = (e.get("delta") or {}) if e.get("type") == "content_block_delta" else {}
                        if d.get("type") == "text_delta" and isinstance(d.get("text"), str):
                            self.on_text(d["text"])
            finally:
                done.set()

        threading.Thread(target=read, daemon=True).start()
        if not done.wait(self.timeout):
            raise TimeoutError("no answer in time")
        if not result:
            raise RuntimeError("process ended")
        if result.get("is_error"):
            msg = str(result.get("result") or result.get("subtype"))[:200]
            if LIMIT_RE.search(msg):
                raise LimitReached(msg, reset_time(msg))
            raise RuntimeError(msg)
        self._turns += 1
        self._last = time.time()
        return result.get("result") or ""


def parse(reply: str) -> dict:
    """The model's JSON ({"actions": [...], "say": "..."}); plain text becomes {"say": text}."""
    s = reply.strip()
    if s.startswith("```"):
        s = s.strip("`").removeprefix("json").strip()
    start, end = s.find("{"), s.rfind("}")
    if start != -1 and end > start:
        try:
            d = json.loads(s[start:end + 1])
            if isinstance(d, dict):
                acts = d.get("actions") or []
                return {"actions": [a for a in acts if isinstance(a, dict) and a.get("tool")],
                        "say": str(d.get("say") or "").strip()}
        except json.JSONDecodeError:
            pass
    return {"actions": [], "say": s}
