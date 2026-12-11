"""Turns a spoken request into whitelisted tool calls.

Primary: local Gemma via LM Studio (OpenAI-compatible tool calling, free), Groq in the cloud (groq.py, same API,
fast) or the kept-open Claude, as picked in /admin.
Fallback: `claude -p --model haiku` (subscription) returning one JSON tool call.

Jarvis's brain is split over seven files in sanad/hub/jarvis/ (2026-12-09, so a change reads ~500 lines, not 3,500;
the jarvis/ package since review step 3.4a: import them as `from jarvis import brain`). Open only the one you need; `brain` re-exports everything (brain.SYSTEM, brain.fix_heard, brain.Brain... keep working):
- brain.py (this file): class Brain(ToolsMixin, LocalMixin, ScreenMixin, QuickMixin): __init__, Bionic up/start
  (lm_up, start_bionic, hold_on), prompt building (build_request, system, manual_hint, named_by_user), Claude kept
  open (_ask_claude_live), _claude_once, web_lookup, ask_claude, Haiku fallback, learning (_groq_once,
  extract_facts), and the entry point: handle / _handle pick the route (quick -> chain -> fallbacks)
- brain_tools.py  ToolsMixin: call_tool / _call_tool runs every tool the AI picks (a new skills.py tool needs its
  handler here), pc_health
- brain_local.py  LocalMixin: Bionic / LM Studio models (_lm_model, preload, set_loaded, unload) and the rounds
  (_stream_round, _cloud_round for Groq, _ask_lmstudio = tool loop + safety nets), remember
- brain_screen.py ScreenMixin: look_at_screen, _see_local / _see_claude / _codex_once, explain_clipboard,
  where_is_mouse, click_on_screen, set_vision
- brain_quick.py  QuickMixin: quick = the instant path (no AI) for common phrases; _media_toggle, _reminder*
- brain_words.py  constants + regexes + helpers: FAIL_MARKERS, CLAIM, NUDGE, CLICK_*, ordinals, MISHEARD /
  GARBLED, SYSTEM (the local model's prompt), TOOLS / CLAUDE_TOOLS, vision settings, the instant-path regexes
  (TIMER_*, WEATHER_ASK, KEY_INTENTS, MEDIA_*, SOUNDBOARD, AR_OPEN...), fix_heard, prayer_answer, parse_keys
- brain_reply.py  answer clean-up: Chunker (streams sentences to the voice), vague_to_catch, fix_catch, clean,
  tighten
"""
from background import spawn
from jarvis.brain_words import *  # noqa: F403  (constants, regexes, helpers, imports: brain.X keeps working)
from jarvis.brain_reply import *  # noqa: F403
from jarvis.brain_local import LocalMixin
from jarvis.brain_quick import QuickMixin
from jarvis.brain_screen import ScreenMixin
from jarvis.brain_tools import ToolsMixin


class Brain(ToolsMixin, LocalMixin, ScreenMixin, QuickMixin):
    def __init__(self, hub):
        self.hub = hub              # gives: agents snapshot, show_files, request_confirm, webcam
        self.model: str | None = None
        self.last_used = time.time()   # for unloading Gemma when Jarvis is idle
        self.silent = False            # last command shouldn't be spoken (typing, key presses)
        self.streamed = False          # last answer was already spoken sentence by sentence
        self.voice_turn = False        # this turn was SPOKEN (ui_voice.heard): noise is dropped, never "didn't catch"
        self._arabic_hint_at = 0.0
        self._load_lock = asyncio.Lock()
        self.loading: set[str] = set()   # Bionic keys being loaded by hand (set_loaded): the phone shows "Loading…"
        self.apps: list[str] = []      # installed apps (friendly names), set by the hub
        self.aliases: dict[str, str] = {}
        self.engine = "gemma"          # "claude" (subscription CLI, kept open) | "gemma" (local, Bionic) | "groq" (cloud)
        self.chain = ["gemma", "claude"]   # models.chain(): tried in this order, engine = chain[0] (server.apply_brain)
        self.live = None               # gemini_live.LiveTalk (server.py): Talks with Gemini Live
        self.live_audio: bytes | None = None   # this voice turn's recording (ui_voice._heard), for Gemini Live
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
        spawn(say(), "hold on")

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
        """What the Me folder knows about this question, sent WITH it to every brain (local, Groq, Claude): the
        user's facts, projects and AI skills whose words match it (me.relevant_hint, word matching only, free). A
        small model rarely calls `memory recall` by itself; with this it just knows. "" = nothing."""
        try:
            hint = await asyncio.to_thread(me.relevant_hint, text)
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
            if not isinstance(reply, str):
                return NOT_UNDERSTOOD
            reply = reply.strip()
            if reply.startswith("```"):
                reply = reply.strip("`").removeprefix("json").strip()
            log.info("claude %.1fs: %s", time.time() - t0, reply[:300])
            plan = reply_object(reply)
            if plan is None:
                if reply.startswith(("{", "[")) or re.search(r'\{\s*"(?:actions|say)"', reply):
                    return NOT_UNDERSTOOD
                return tighten(reply) or NOT_UNDERSTOOD
            say = plan.get("say")
            say = say if isinstance(say, str) else ""
            actions = plan.get("actions", [])
            if not isinstance(actions, list):
                return NOT_UNDERSTOOD
            if not actions:
                return tighten(say) or NOT_UNDERSTOOD
            results, failed, last = [], None, ""
            has_info = False
            for action in actions[:6]:
                if not isinstance(action, dict):
                    return NOT_UNDERSTOOD
                tool, args = action.get("tool"), action.get("args", {})
                last = await self.call_tool(tool, args)
                has_info |= bool(isinstance(tool, str) and isinstance(args, dict) and skills.is_info(tool.strip(), args))
                results.append(f"- {tool}: {last}")
                if any(m in last.lower() for m in FAIL_MARKERS):
                    failed = last
            if failed:
                return clean(failed)
            if not has_info:
                return tighten(say, acted=True) or clean(last) or "Done."
            msg = "Tool results:\n" + "\n".join(results) + '\nNow reply with {"actions": [], "say": "..."} for the user.'
        return clean(last) or "Done."

    def system(self, as_claude: bool = False, cloud: bool = False, think: str | None = None) -> str:
        """think: override of the 'think with ...' text (Gemini Live says it thinks with Gemini)."""
        s = SYSTEM.replace("{HARD}", HARD_CLAUDE if as_claude else HARD_LOCAL)
        if think:
            s = s.replace("think with Gemma running locally", "think with " + think)
        elif as_claude:          # also when Claude stands in for a closed Bionic: "what model are you?" stays true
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
        # what the user sets up in the UI works by voice at once (2026-11-26): their buttons and sounds by name
        labels = self._hub_list("button_labels")
        if labels:
            s += "The user's phone buttons (press_button with the label): " + ", ".join(labels[:40]) + ".\n"
        sounds = self._hub_list("sound_names")
        if sounds:
            s += ("Soundboard sounds (soundboard play with the name or number): "
                  + ", ".join(f"{i}. {n}" for i, n in enumerate(sounds[:30], 1)) + ".\n")
        facts = me.for_prompt()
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
                subprocess.run, [claude_exe(), "-p", "Follow the instructions in the input." if stdin else prompt,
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
        self._last_search = (question, time.monotonic())    # "open it in the web" opens this search
        if not out:
            return "Lookup failed: the web search didn't answer. I can open it in the browser instead."
        out = re.sub(r"\n+\s*Sources?:.*$", "", out, flags=re.S | re.I)      # it adds a source list anyway
        return "Web answer: " + clean(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", out))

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
        out = await self._claude_once(prompt, "haiku", timeout=30, stdin=True)   # ~30k chars: over the command-line cap
        plan = reply_object(out) if isinstance(out, str) else None
        if plan is None:
            log.warning("haiku gave no usable JSON plan")
            return NOT_UNDERSTOOD
        say = plan.get("say")
        say = say.strip() if isinstance(say, str) else ""
        tool, args = plan.get("tool"), plan.get("args", {})
        if tool is not None and not isinstance(tool, str):
            return NOT_UNDERSTOOD
        if tool:
            if not isinstance(args, dict):
                return BAD_TOOL_ARGS
            tool = tool.strip()
            result = await self.call_tool(tool, args)
            if tool == "ask_agent" or skills.is_info(tool, args) or any(f in result.lower() for f in FAIL_MARKERS):
                say = result if len(result) < 160 else say
            return tighten(say or result, acted=not skills.is_info(tool, args)) or NOT_UNDERSTOOD
        return tighten(say) or NOT_UNDERSTOOD

    # ------------------------------------------------------------ learning facts in the background (learn.py)
    async def _groq_once(self, system: str, user: str, max_tokens: int = 400) -> str | None:
        """One quiet Groq call (no tools, no streaming): the picked model, the next ones while it rests. None = no
        key, every model busy, or an error. Tests replace it (conftest: there's no key there anyway)."""
        if not groq.ready():
            return None
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=40) as client:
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
                    async with httpx.AsyncClient(verify=httpssl.SSL, timeout=60) as client:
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

    # ------------------------------------------------------------ entry point
    async def handle(self, text: str, on_sentence=None) -> str:
        """Times every answer and keeps the last few (route + seconds) for the admin Jarvis tab
        (`loaded_state()["answers"]`, shown under each reply in the chat)."""
        t0 = time.time()
        text = text if isinstance(text, str) else ""
        self.route = ""
        self.screen_reader = ""
        self._said = text
        self._skill_saved_for = None
        try:
            try:
                reply = await self._handle(text, on_sentence)
            except Exception:                       # a bug or a broken reply must never leave the user with silence
                log.exception("answer to %r failed", text[:120])
                self.streamed = False
                self.silent = False
                return SOMETHING_WRONG
            if not isinstance(reply, str) or not reply.strip():
                reply = NOT_UNDERSTOOD
            if self.route in ("gemma", "custom", "groq", "claude", "haiku") and not self.streamed:
                reply = fix_catch(reply)
            if self.voice_turn and reply == NOT_UNDERSTOOD and not self.streamed:
                self.silent = True                  # back to sleep: shown as a toast, never spoken (Q&A 2026-12-08)
            if self.route in ("quick", "gemma", "custom", "groq", "claude", "haiku", "gemini") and not self.silent and reply != NOT_UNDERSTOOD:
                try:
                    self.remember(text[:1000], reply[:1500])
                    journal.add(text, reply, self.route)  # the diary: "what did we talk about yesterday" (journal.py)
                    if self.route != "quick":           # a real conversation: maybe something to learn (learn.py)
                        learn.note(text, reply)
                except Exception:                   # a full disk / locked file: the answer is still said
                    log.exception("could not keep the conversation")
            return reply
        finally:
            self.unsure = False
            self.voice_turn = False
            self.answers = (getattr(self, "answers", []) + [
                {"ts": round(time.time(), 2), "route": self.route or "?", "secs": round(time.time() - t0, 2)}])[-30:]

    async def _handle(self, text: str, on_sentence=None) -> str:
        """on_sentence(text): optional async callback to speak the answer while it is still being written.
        Afterwards self.streamed says whether the whole answer already went through it."""
        self.silent = False
        self.streamed = False
        self._held = False
        self._on_sentence = on_sentence     # look_at_screen speaks its answer while it is written
        audio, self.live_audio = self.live_audio, None   # this turn's recording only (never left for the next one)
        try:
            fast = await self.quick(text)
            if fast and fast.startswith(MODEL_ONLY):
                # a tool's note to the model ("Skipped: the user did not ask for it in…") was spoken to the user
                # (hub.log 2026-12-09, "Open it in the web."): let the model answer instead
                log.info("quick path got a note meant for the model, asking the model: %r", fast[:120])
            elif fast:
                return fast
        except Exception:
            log.exception("quick path failed")
        live_on = self.live is not None and self.live.on()
        if self.voice_turn:
            dropped = self._drop_noise(text, live_on)
            if dropped is not None:
                return dropped
        if audio and live_on:
            reply = await self._live_answer(text, audio)
            if reply is not None:
                return reply
        return await self._chain_answer(text, on_sentence)

    def _drop_noise(self, text: str, live_on: bool) -> str | None:
        """A spoken turn nobody meant (see noise_reason) -> silent NOT_UNDERSTOOD; Arabic -> Gemini Live when it's on
        (it hears the audio itself), else a short English hint at most every ARABIC_HINT_S. None = answer it."""
        if is_arabic(text):
            if live_on:
                return None
            self.route = "quick"
            if time.time() - self._arabic_hint_at > ARABIC_HINT_S and not self.unsure:
                self._arabic_hint_at = time.time()
                from jarvis import gemini_live
                return ("I speak English here. For Arabic, say: talk with Gemini Live." if gemini_live.ready() else
                        "I speak English here. For Arabic, add a Gemini key in Setup, then turn on Gemini Live.")
            log.info("dropped a spoken turn (arabic, hint given lately): %r", text[:120])
            self.silent = True
            return NOT_UNDERSTOOD
        why = noise_reason(text, self.unsure)
        if not why:
            return None
        log.info("dropped a spoken turn (%s): %r", why, text[:120])
        self.route, self.silent = "ignored", True
        return NOT_UNDERSTOOD

    async def _live_answer(self, text: str, audio: bytes) -> str | None:
        """Talks with Gemini Live (gemini_live.py): it hears the recording and answers in its own voice (already
        played: streamed = True). None = it failed before it said or did anything: the chain + Kokoro answer."""
        off = time.localtime().tm_gmtoff / 3600
        state = self.state_line()
        context = (f"[Context for what the user says next. Now: {time.strftime('%A %d %B %Y, %I:%M %p')} "
                   f"(UTC{off:+g})." + (f" PC state: {state}." if state else "")
                   + f" Sanad's speech-to-text heard roughly: \"{text}\".{self.hints(text)}{self.manual_hint(text)}"
                   f"{await self.recall_hint(text)}]")
        self.route = "gemini"
        try:
            reply = await self.live.turn(text, audio, context)
        except gemini_live.Failed as e:
            quota = re.search(r"quota|RESOURCE_EXHAUSTED|429|rate", str(e), re.I)
            model_chain.note("gemini", "limited" if quota else "error")
            log.warning("%s", e)
            if not e.acted:
                self.route = ""
                return None
            self.streamed = False
            return "Sorry, Gemini stopped halfway. Check if it's done, and ask again if not."
        model_chain.note("gemini")
        self.streamed = True                    # its own voice already said it: the hub only shows the words
        if getattr(self.live, "call_wanted", False):     # it heard "live call": start it now this turn is over
            self.live.call_wanted = False
            said = await self.hub.start_call()
            if not said.startswith("Live call"):
                self.streamed = False           # it couldn't start: say why
                return said
        return reply or "(answered by voice)"

    async def _chain_answer(self, text: str, on_sentence=None) -> str:
        """The brains in models.chain order (admin → Jarvis → Settings → Brain, after Mila's helper chain): #1 answers; down,
        out of its limit or failing = the next one. The local model is started (and waited for) only when it's #1;
        further down it answers only if Bionic is already open. One-shot Claude Haiku is the last resort. Every try
        is counted for the page's "Today" bar and Ready / Rate limited (models.note)."""
        order = [self.engine] + [e for e in self.chain if e != self.engine]   # engine set alone = #1
        limit = None
        for i, eng in enumerate(order):
            self.streamed = False
            try:
                if eng == "claude":
                    reply = await self._ask_claude_live(text)
                elif eng == "gemma":
                    if not await self.lm_up():
                        if i:                           # a stand-in: only when Bionic is already open
                            continue
                        # Bionic closed: the hub starts it hidden (wake word / hub start); wait for it if it's
                        # starting, else the next brain, no 3-4 s of refused connections first
                        await asyncio.to_thread(self.start_bionic)
                        if time.time() - self._bionic_started < BIONIC_BOOT_S:
                            self.hold_on()
                        if not await self.wait_bionic():
                            model_chain.note(eng, "error")
                            continue
                    reply = await self._ask_lmstudio(text, on_sentence)
                else:
                    if eng == "groq" and not groq.ready():
                        continue                        # no key: not a failure of Groq's
                    reply = await self._ask_lmstudio(text, on_sentence, cloud=True, use=eng)
            except claude_live.LimitReached as e:
                limit = e
                model_chain.note(eng, "limited")
                log.info("Claude's usage limit is used up; the next model answers")
                continue
            except groq.Busy as e:
                model_chain.note(eng, "limited")
                log.info("%s can't answer (%s); the next model answers", eng, e)
                continue
            except Exception as e:
                limited = isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429
                model_chain.note(eng, "limited" if limited else "error")
                if eng == "gemma":
                    self.model = None
                log.warning("%s unavailable (%s: %s); the next model answers", eng, type(e).__name__, str(e)[:160])
                continue
            model_chain.note(eng)
            return reply
        self.streamed = False
        if limit is not None:                       # Haiku runs on the same Claude account
            return self._limit_reply(limit)
        return await self._haiku_fallback(text)      # the fixed last row on the AI models page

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
