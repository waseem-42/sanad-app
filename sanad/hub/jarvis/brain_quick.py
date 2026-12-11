"""Part of Jarvis's Brain (brain.py): the instant path (no AI) for common phrases: quick, plus play/pause that checks first and reminders (_media_toggle, _reminder, _reminder_change, _search).

Split out of brain.py on 2026-12-09; `class Brain(QuickMixin, ...)` in brain.py, so self.* is the Brain.
"""
from jarvis.brain_words import *  # noqa: F403  (constants, regexes, helpers and the modules brain uses)
from jarvis.brain_reply import *  # noqa: F403


class QuickMixin:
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
        if not re.search(r"[^\W_]", text):                  # empty, or only dots / dashes / "..." from the mic
            log.info("empty transcript, not asking the LLM: %r", text[:120])
            return NOT_UNDERSTOOD
        if GARBLED.search(text):                           # Icelandic/Cyrillic/Korean from noise or PC sound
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

        if re.fullmatch(r"how long do you keep (?:our |my |the )?chats", t):
            return await self.call_tool("old_chats", {})
        if t in ("bye", "goodbye", "bye bye"):
            return "Goodbye."
        # Whisper wrote the Saudi phrase "وش باقي" as "wish baggy" in an English translation request.
        translation = re.fullmatch(r"(?:tell me )?how (?:to|do (?:i|you)) say (?:wish baggy|وش باقي)"
                                   r"(?: (لك|lak))? in (?:the )?english", t)
        if translation:
            return "What do you have left?" if translation[1] else "What's left?"
        if LIVE_CALL.fullmatch(t):                         # "Hey Jarvis, live": a live call, no wake word until bye
            return await self.call_tool("live_call", {"on": True})
        if END_CALL.fullmatch(t):
            return await self.call_tool("live_call", {"on": False})
        if SHARE_SCREEN.fullmatch(t):
            return await self.call_tool("share_screen", {"on": True})
        if UNSHARE_SCREEN.fullmatch(t):
            return await self.call_tool("share_screen", {"on": False})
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
        answer = me.quick(t, text)          # "remember that…" / "what do you remember" / "forget that…" / "rescan"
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
        if PANEL_CLOUD_ASK.match(t) or TRAY_DICTATION_ASK.match(t):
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
        if PC_SLOW.match(t):
            return await self.call_tool("pc_health", {"do": "why_slow"})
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
        if MODELS_LIST_ASK.search(t) and not re.search(r"\b(?:add|remove|drop|take|delete|put|move|make|switch|use)\b", t):
            return await self.call_tool("ai_models", {"do": "list"})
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
        # "Open it in the web." after a lookup (hub.log 2026-12-09: opened the app "it in", then spoke the guard's
        # note to the model). A pronoun is never an app name.
        m = re.fullmatch(r"(?:open|show|pull up|bring up|search)(?: up)? (?:it|that|this|them|those|the results?)"
                         r"(?: up)?(?: (?:in|on) (?:the )?(?:google chrome|chrome|browser|web|internet|google))?", t)
        if m:
            if previous_search and time.monotonic() - previous_search[1] < MEMORY_S:
                return await self._search(previous_search[0], "web")
            return None
        m = re.match(r"^(?:open|launch|start|run)(?: the| my)? (.+?)$", t)
        if m and m.group(1).split()[0] not in ("it", "that", "this", "them", "those"):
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
