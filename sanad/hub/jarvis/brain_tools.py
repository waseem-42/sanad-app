"""Part of Jarvis's Brain (brain.py): call_tool: runs every tool the AI picks (a new skills.py tool needs its handler here), pc_health.

Split out of brain.py on 2026-12-09; `class Brain(ToolsMixin, ...)` in brain.py, so self.* is the Brain.
"""
from jarvis.brain_words import *  # noqa: F403  (constants, regexes, helpers and the modules brain uses)
from jarvis.brain_reply import *  # noqa: F403


class ToolsMixin:
    async def sort_skills(self) -> dict:
        """Your local model (Bionic) sorts the AI skills into categories, best first (2026-12-10, user: "make the
        AI sort them right, my local one"). /admin (Sort with my local AI) and Jarvis (ai_skills sort) use it.
        Never Claude / Groq: the user asked for the local one."""
        from aitools import aiskills
        prompt = await asyncio.to_thread(aiskills.ai_prompt)
        answer = await self._text_local(prompt, max_tokens=1500, quiet=True)
        if not answer:
            return {'ok': False, 'text': "Your local AI (Bionic) didn't answer. Open Bionic, load a model, then try again."}
        return await asyncio.to_thread(aiskills.apply_ai, answer, self.model or '')

    # ------------------------------------------------------------ tools
    async def call_tool(self, name: str, args: dict | None = None) -> str:
        """Validate model input before dispatch and report failures in a sentence."""
        name = name.strip() if isinstance(name, str) else ""
        if name in skills.ALIASES:                    # an old tool name (kept-open Claude, old tests)
            name, extra = skills.ALIASES[name]
            if isinstance(args, dict):
                args = {**extra, **args}
        if name not in skills.BY_NAME:
            return unknown_tool_reply(name)
        if not isinstance(args, dict):
            return BAD_TOOL_ARGS
        if name == "web_lookup" and "question" not in args and "query" in args:
            args = {**args, "question": args["query"]}
        args = numbers_from_text(name, args)
        if error := tool_argument_error(name, args):
            return error
        try:
            reply = await self._call_tool(name, args)
            if isinstance(reply, str) and reply.strip():
                return reply
        except Exception:
            log.exception("tool %s failed", name)
        self.silent = False
        return f"Running {name.replace('_', ' ')} failed. Try again."

    async def _call_tool(self, name: str, args: dict) -> str:
        log.info("tool %s %s", name, args)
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
        if name == "panel_buttons":
            return await self.hub.panel_buttons(bool(args.get("on", True)))
        if name == "saver_motion":
            return await self.hub.saver_motion(args.get("motion"))
        if name == "agent_connections":
            feature = args.get("feature") or "list"
            if feature == "list":
                rows = await self.hub.ai_check()
                return aidetect.describe(rows if isinstance(rows, list) else [])
            if feature in ("usage", "no_usage"):
                return await self.hub.ai_usage(str(args.get("agent") or ""), feature == "usage")
            try:
                rows = aidetect.find(await asyncio.to_thread(aidetect.scan), str(args.get("agent") or ""))
                if feature == "hooks" and rows and all(aisync.linked(r) for r in rows):
                    return await self.hub.ai_usage(str(args.get("agent") or ""), True)   # one list for both (aisync)
                agent = next((r["sessions"] for r in rows if r["sessions"]), args.get("agent"))
                return await asyncio.to_thread(agent_registry.connect, agent, feature)
            except (ValueError, OSError, subprocess.SubprocessError):
                return "Could not connect that agent. Check its installation and settings in Home → Setup → AI agents."
        if name == "ai_status":
            snap = self.hub.agents.snapshot()
            if not snap["sessions"]:
                return "No AI sessions are active."
            words = {"working": "is working", "waiting": "is waiting for you", "done": "is done"}
            usage = {q["id"]: q["limits"][0] for q in self.hub.quota.snapshot() if q.get("limits")}  # same account key

            def used(s):
                lim = usage.get(s.get("account"))
                return f", {'five hour' if lim['label'] == '5h' else lim['label'].lower()} {round(lim['pct'])}% used" if lim else ""
            return "; ".join(f"{s.get('agent_name') or agent_registry.label(s['kind'])} ({s['profile']}{used(s)}) on "
                             f"{s['project'] or 'an unknown project'} {words.get(s['state'], 'is ' + s['state'])}"
                             for s in snap["sessions"]) + "."
        if name == "ask_agent":
            return await self.hub.request_confirm(args)
        if name == "drive_phone_space":    # Drive's share of the desk phone's storage (routes_net.set_phone_gb)
            return await self.hub.drive_phone_space(args.get("gb"))
        if name == "old_chats":            # how long chats are kept (server.Hub.old_chats, settings chats)
            return await self.hub.old_chats(args.get("days"))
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
        if name == 'ai_skills':
            from aitools import aiskills
            do = str(args.get('do') or 'list')
            try:
                if do == 'list':
                    return await asyncio.to_thread(aiskills.listing)
                if do == 'sort':
                    return (await self.sort_skills())['text']
                skill_name = str(args.get('name') or '').strip()
                if do in ('favorite', 'unfavorite'):
                    return (await asyncio.to_thread(aiskills.favorite, skill_name, do == 'favorite'))['text']
                # the skills library (2026-12-10): one home for every skill, copied into each AI switched on
                if do == 'library':
                    return await asyncio.to_thread(aiskills.library_listing)
                if do in ('connect', 'disconnect'):
                    result = await asyncio.to_thread(getattr(aiskills, do), str(args.get('target') or ''))
                    return result['text']
                if do == 'sync':
                    r = await asyncio.to_thread(aiskills.sync)
                    return ('Updated.' + aiskills._sync_note(r)) if r['ais'] else \
                        'No AI uses your skills library yet. Say: use my skills library in Codex.'
                if do == 'new':
                    result = await asyncio.to_thread(aiskills.create, skill_name, str(args.get('description') or ''),
                                                     str(args.get('text') or ''))
                    if result['ok']:
                        await asyncio.to_thread(me.scan, True)
                    return result['text']
                if do == 'add' and skill_name.casefold() in ('', 'all', 'everything', 'all skills', 'all of them'):
                    result = await asyncio.to_thread(aiskills.collect)
                    await asyncio.to_thread(me.scan, True)
                    return result['text']
                rows = await asyncio.to_thread(aiskills.scan)
                matches = [r for r in rows if skill_name.casefold() in (r['id'].casefold(), r['name'].casefold())]
                matches = matches or [r for r in rows if skill_name and skill_name.casefold() in r['name'].casefold()]
                if len(matches) != 1:
                    return 'List your AI skills and choose one by name.'
                sid = matches[0]['id']
                if do == 'show':
                    result = await asyncio.to_thread(aiskills.read, sid)
                    return result['text'] + '\n\nOther files:\n' + '\n'.join(
                        f"- {f['path']} ({f['bytes']} bytes)" for f in result['files'])
                if do == 'install':
                    target = str(args.get('target') or '').strip()
                    choices = aiskills.targets()
                    norm = lambda value: re.sub(r'[^\w]+', ' ', re.sub(
                        r'\b(?:my|the|profile)\b', '', value.casefold())).strip()
                    matches = [r for r in choices if norm(target) in (norm(r['id']), norm(r['label']))]
                    if len(matches) != 1:
                        return 'Choose an AI profile: ' + ', '.join(r['label'] for r in choices)
                    result = await asyncio.to_thread(aiskills.install, sid, matches[0]['id'])
                    return result['text']
                if do in ('add', 'remove'):
                    result = await asyncio.to_thread(aiskills.install, sid, 'library') if do == 'add' \
                        else await asyncio.to_thread(aiskills.remove, sid)
                    if result['ok']:
                        await asyncio.to_thread(me.scan, True)
                    return result['text']
                return 'Choose list, show, install, library, add, remove, connect, disconnect, sync or new.'
            except (ValueError, OSError):
                return 'This AI skill could not be read. List your skills and choose a name.'
        if name == "memory":                     # the Me folder (me.py): what Jarvis knows + projects + AI skills
            do = str(args.get("do") or "remember")
            fact = str(args.get("fact") or "").strip()
            title = str(args.get("title") or "").strip()
            kind = me.kind_of(args.get("kind"))
            if do == "categories":
                return me.summary()
            if do == "restore":                    # an earlier copy (me.backup: before every change)
                return await asyncio.to_thread(me.restore, "")
            if do == "history":                    # past conversations (journal.py): a topic and/or when
                return journal.search(fact, title)
            if do == "backups":
                rows = me.backups()
                if not rows:
                    return "I have no earlier copies yet; I make one before every change."
                when = [time.strftime("%d %b %I:%M %p", time.localtime(r["ts"])) + f" ({r['entries']} things, "
                        + r["reason"].replace("-", " ") + ")" for r in rows[:5]]
                return f"{len(rows)} copies. Newest: " + "; ".join(when) + "."
            if do == "projects":                   # the user's project folders (the scan): all, or one by name
                return await asyncio.to_thread(me.project_info if (fact or title) else
                                               (lambda _n: me.projects_text()), fact or title)
            if do == "scan":
                r = await asyncio.to_thread(me.scan, True)
                return f"Scanned: {len(r['projects'])} projects and {len(r['skills'])} AI skills."
            if do != "remember" or kind != "skill":
                fact = re.sub(r"\s+", " ", fact)        # a skill's steps keep their lines
            if do == "list":
                return me.recall()
            if do == "recall":
                return await asyncio.to_thread(me.search, fact or title)
            if do == "forget":
                what = fact or title
                return me.forget(what) if what else "What should I forget?"
            if not fact:
                return "Nothing to remember."
            if not kind and title and re.search(
                    r"\b(?:save|teach|add|make|create|new|learn)\b.{0,25}\bskill\b", self._said, re.I):
                kind = "skill"                       # the local model left the kind out (eval 2026-12-04)
            if kind == "skill":
                self._skill_saved_for = self._said
                parts = [fact]
            elif title:
                parts = [fact]
            else:                                    # several facts in one ("I worked at STC ... I know Python"):
                parts = [x for x in re.split(r"(?<=[.!?])\s+", fact) if len(x) > 3] or [fact]   # one line each
            for part in parts:
                _e, how = await asyncio.to_thread(me.remember, me.third_person(part), kind, title)
                log.info("remembered (llm): %s %s %s", how, kind, title or part[:80])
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
            return await self.hub.github(do if do in ("upload", "update", "account", "disconnect") else "status")
        if name == "phone_alerts":          # aialerts.py: a phone notification when an AI asks the user
            on = args.get("on")
            if on is None or str(on).lower() in ("", "none", "status"):
                from aitools import aialerts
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
                return await self.hub.set_engine("provider:" + row["id"]) if row else "Add that provider first in Jarvis → Settings → Brain → Add an API."
            if args.get("engine") == "groq":
                return await self.hub.set_engine("groq")
            local = args.get("engine") != "claude"
            model = None if local else (args.get("model") if args.get("model") in ("sonnet", "haiku", "opus") else None)
            return await self.hub.set_engine("gemma" if local else "claude", model)
        if name == "talk_with":
            return await self.hub.set_talk_with("gemini" if args.get("engine") == "gemini" else "sanad",
                                                str(args.get("voice") or ""))
        if name == "live_call":
            if args.get("on") is False or str(args.get("on")).lower() == "false":
                return await self.hub.end_call()
            text = await self.hub.start_call()
            self.silent = text.startswith("Live call")      # the chime + toast say it; Gemini talks next
            return text
        if name == "share_screen":
            on = not (args.get("on") is False or str(args.get("on")).lower() == "false")
            text = await self.hub.share_screen(on)
            self.silent = on and text.startswith("Live call")   # the chime + toast say it; Gemini talks next
            return text
        if name == "ai_models":
            do = str(args.get("do") or "list")
            said = str(args.get("model") or "").strip().casefold()
            eid = ({"local": "gemma", "gemma": "gemma", "bionic": "gemma", "qwen": "gemma", "groq": "groq",
                    "grok": "groq", "claude": "claude"}.get(said)
                   or next(("provider:" + r["id"] for r in providers.listed() if said and said in r["name"].casefold()), ""))
            if do != "list" and not eid:
                return "Which model? Say local, Groq, Claude or the name of an API you added in Jarvis → Settings → Brain."
            return await self.hub.ai_models(do, eid)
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
                from pc import pctools
                return await asyncio.to_thread(pctools.busy_text)
            from aitools import workspace
            return await asyncio.to_thread(workspace.describe, topic)
        if name == "sanad_help":
            return skills.lookup(str(args.get("question") or ""))
        if name == "local_model":
            return await self.local_model_tool(args)
        if name == "pc_health":
            return await self.pc_health(args)
        return f"Unknown tool {name}."

    async def pc_health(self, args: dict) -> str:
        """pc_health tool (pctools.py, /admin → PC → System). End task and clean wait for a Yes (hub.request_pc_fix)."""
        from pc import pctools
        do = str(args.get("do") or "why_slow")
        name = str(args.get("name") or "").strip()
        if do == "why_slow":
            return (await asyncio.to_thread(pctools.diagnose))["text"]
        if do == "busy":
            return await asyncio.to_thread(pctools.busy_text)
        if do in ("end", "lower", "normal"):
            if not name:
                return "Which app?"
            if do != "end":
                return await asyncio.to_thread(pctools.lower_app, name, do == "lower")
            g = await asyncio.to_thread(pctools.find_app, name)
            if not g:
                return f"{name} isn't running."
            if g["protected"]:
                return f"{g['name']} is part of Windows or Sanad, so I won't end it."
            return await self.hub.request_pc_fix("end_app", g["key"], f"End {g['name']}?",
                                                 "Force-closes it: unsaved work in it is lost.")
        if do == "junk":
            return await asyncio.to_thread(pctools.junk_text)
        if do == "clean":
            what = str(args.get("what") or "all")
            what = what if what in (*pctools.JUNK, "all") else "all"
            j = await asyncio.to_thread(pctools.junk)
            items = [i for i in j["items"] if what in ("all", i["id"]) and i["bytes"]]
            if not items:
                return "There's nothing to clean there."
            total = sum(i["bytes"] for i in items)
            return await self.hub.request_pc_fix("clean", what, f"Free {pctools.size_text(total)}?",
                                                 "\n".join(f"{i['label']}: {pctools.size_text(i['bytes'])}"
                                                           for i in items))
        if do == "big_files":
            path = str(args.get("path") or "").strip() or "C:\\"
            if re.fullmatch(r"[a-zA-Z]:?(?: drive)?", path):
                path = path[0].upper() + ":\\"
            return await asyncio.to_thread(pctools.big_text, path)
        if do in ("alerts_on", "alerts_off"):
            return await self.hub.set_pc_alerts(do == "alerts_on")
        return "Say why_slow, busy, end, lower, normal, junk, clean, big_files, alerts_on or alerts_off."
