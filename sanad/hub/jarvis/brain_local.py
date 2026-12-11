"""Part of Jarvis's Brain (brain.py): the local model in Bionic (LM Studio) and Groq: _lm_model, preload, _prefill, set_loaded, unload, _stream_round, _cloud_round, _ask_lmstudio (tool loop + safety nets), remember.

Split out of brain.py on 2026-12-09; `class Brain(LocalMixin, ...)` in brain.py, so self.* is the Brain.
"""
from jarvis.brain_words import *  # noqa: F403  (constants, regexes, helpers and the modules brain uses)
from jarvis.brain_reply import *  # noqa: F403


class LocalMixin:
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
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=180) as client:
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
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=3) as client:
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
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=3) as client:
                r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            return [{"key": m["key"], "name": m.get("display_name") or m["key"],
                     "gb": round((m.get("size_bytes") or 0) / 1e9, 1), "params": m.get("params_string") or "",
                     "loaded": bool(m.get("loaded_instances"))}
                    for m in r.json().get("models", []) if m.get("type") == "llm"]
        except Exception:
            return []

    async def set_loaded(self, model: str, on: bool) -> dict:
        """Load or unload one Bionic model by hand (2026-12-08, user: "a switch so I can load and unload the local
        model on my PC from my phone": the switch next to each local model in Pocket's model picker, and the
        local_model tool). model: Bionic's key or a name ("qwen"); "" = Jarvis's own local model; "all" (unload) =
        every loaded model. Loads with Jarvis's context (so Admin → Jarvis → Settings → Brain' idle unload frees it again);
        unloading frees every instance of it. Returns {ok, text, key, name, loaded}."""
        def out(ok, text, m=None, loaded=None):
            return {"ok": ok, "text": text, "key": (m or {}).get("key", ""),
                    "name": (m or {}).get("display_name") or (m or {}).get("key", ""), "loaded": loaded}
        if not await self.lm_up():
            if not on:
                return out(True, "Bionic is closed, so no local model is loaded.", loaded=False)
            await asyncio.to_thread(self.start_bionic)
            if not await self.wait_bionic():
                return out(False, "Bionic didn't start, so I couldn't load the model.")
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=30) as client:
            r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
            r.raise_for_status()
            llms = [m for m in r.json().get("models", []) if m.get("type") == "llm"]
            want = str(model or "").strip().casefold()
            if want in ("all", "everything", "every model") and not on:
                gone = [m for m in llms if m.get("loaded_instances")]
                for m in gone:
                    for i in m["loaded_instances"]:
                        await client.post(f"{LMSTUDIO_URL}/api/v1/models/unload", json={"instance_id": i["id"]})
                log.info("unloaded every local model (asked)")
                return out(True, "Unloaded " + ", ".join(m.get("display_name") or m["key"] for m in gone)
                           + ": the GPU memory is free." if gone else "No local model is loaded.", loaded=False)
            mine = (self.local_model or "").casefold()

            def named(m):
                return {m["key"].casefold(), (m.get("display_name") or "").casefold()}
            m = (next((m for m in llms if want and want in named(m)), None)
                 or next((m for m in llms if want and any(want in n for n in named(m))), None)
                 or (None if want else next((m for m in llms if mine and m["key"].casefold() == mine), None)
                     or next((m for m in llms if m.get("loaded_instances")), llms[0] if llms else None)))
            if not m:
                names = ", ".join(x.get("display_name") or x["key"] for x in llms) or "none"
                return out(False, f"There's no model called {model} in Bionic. It has: {names}.")
            name = m.get("display_name") or m["key"]
            if not on:
                inst = m.get("loaded_instances") or []
                for i in inst:
                    await client.post(f"{LMSTUDIO_URL}/api/v1/models/unload", json={"instance_id": i["id"]})
                if inst:
                    log.info("unloaded %s (asked)", m["key"])
                return out(True, f"{name} is unloaded: its GPU memory is free." if inst else f"{name} isn't loaded.",
                           m, False)
            if m.get("loaded_instances"):
                return out(True, f"{name} is already loaded.", m, True)
            async with self._load_lock:
                self.loading.add(m["key"])
                t = time.time()
                try:
                    r = await client.post(f"{LMSTUDIO_URL}/api/v1/models/load", timeout=240, json={
                        "model": m["key"], "context_length": JARVIS_CTX, "flash_attention": True, "parallel": 1})
                finally:
                    self.loading.discard(m["key"])
                if r.status_code >= 400:
                    try:
                        why = r.json().get("error")
                        why = why.get("message") if isinstance(why, dict) else why
                    except ValueError:
                        why = r.text
                    log.warning("loading %s failed: %s", m["key"], why)
                    return out(False, f"Bionic couldn't load {name}: {str(why or r.status_code)[:200]}", m, False)
                if m["key"].casefold() == mine:
                    self.model = r.json().get("instance_id", m["key"])
                    self._fresh = True
                self.last_used = time.time()     # the idle unload counts from now
                log.info("loaded %s (asked) in %.1fs", m["key"], time.time() - t)
                return out(True, f"{name} is loaded on the PC ({time.time() - t:.0f} s).", m, True)

    async def local_model_tool(self, args: dict) -> str:
        do = str(args.get("do") or "list")
        if do in ("load", "unload"):              # unload with no name = "free the GPU": every loaded model
            model = str(args.get("model") or "").strip() or ("" if do == "load" else "all")
            return (await self.set_loaded(model, do == "load"))["text"]
        rows = await self.local_models()
        if not rows:
            return "Bionic is closed, so no local model is loaded. It starts by itself when one is needed."
        loaded = [r["name"] for r in rows if r["loaded"]]
        return (("Loaded now: " + ", ".join(loaded) + ". ") if loaded else "No local model is loaded now. ") +             "On the PC: " + ", ".join(f"{r['name']} ({r['gb']} GB)" for r in rows) + "."

    async def unload(self, only_ours: bool = True) -> bool:
        """Free the GPU. only_ours: leave models the user loaded in Bionic with another context alone."""
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=30) as client:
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
                event = json_object(data)
                choices = event.get("choices") if event else None
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    continue
                delta = choices[0].get("delta")
                if not isinstance(delta, dict):
                    continue
                if first is None:
                    first = time.monotonic() - t0
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(reasoning, str):
                    thought += len(reasoning)
                piece = delta.get("content")
                piece = piece if isinstance(piece, str) else ""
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
                pending = delta.get("tool_calls")
                if not isinstance(pending, list):
                    continue
                for tc in pending:
                    if not isinstance(tc, dict) or type(tc.get("index", 0)) is not int:
                        continue
                    c = calls.setdefault(tc.get("index", 0),
                                         {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if isinstance(tc.get("id"), str) and tc["id"]:
                        c["id"] = tc["id"]
                    f = tc.get("function")
                    if isinstance(f, dict):
                        for field in ("name", "arguments"):
                            fragment = f.get(field)
                            if fragment is not None:
                                current = c["function"][field]
                                c["function"][field] = (current + fragment
                                                        if isinstance(current, str) and isinstance(fragment, str)
                                                        else None)
                    elif f is not None:
                        c["function"]["name"] = None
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

    async def _ask_lmstudio(self, text: str, on_sentence=None, cloud: bool = False, use: str = "") -> str:
        """Tool loop with two safety nets (ideas from MultiX0/orion):
        - verify: a failed tool result is reported as is; a claimed action without any tool call is re-asked once.
        - speed: the answer is spoken sentence by sentence while Gemma is still writing (on_sentence).
        cloud: Groq answers instead of Bionic (same prompt and tools). groq.Busy before anything ran or was said =
        the caller lets another brain answer. use: the chain entry being tried (default: engine)."""
        if not cloud:
            self.last_used = time.time()
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=180) as client:
            eng = use or self.engine
            provider = providers.read(eng[9:]) if cloud and eng.startswith("provider:") else None
            if provider:
                model = provider["model"]
            elif cloud:
                if not groq.ready():
                    raise groq.Busy("no Groq key (sanad/data/groq.key)")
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
                        held.append(part)  # noqa: B023 (called inside this round)
                    elif (held or part.startswith(NOT_UNDERSTOOD) or not tools_called and (  # noqa: B023 (same)
                            CLAIM.search(part) or (live_q and LIVE_GUESS.search(part)))):
                        held.append(part)  # noqa: B023 (same)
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
                        f = c["function"]
                        name = f["name"] = f["name"].strip() if isinstance(f["name"], str) else ""
                        if name not in skills.BY_NAME and name not in skills.ALIASES:
                            # a made-up / empty tool name: tell the model and let it answer (never said aloud)
                            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                             "content": unknown_tool_reply(name)})
                            continue
                        raw_args = f.get("arguments", "")
                        args = json_object("{}" if raw_args == "" else raw_args)
                        if args is None:
                            self.streamed = False
                            return BAD_TOOL_ARGS
                        if name == "look_at_screen":
                            # Missing model wording can be filled in with the spoken question.
                            if error := tool_argument_error(name, {"question": self._said, **args}):
                                self.streamed = False
                                return error
                            args = self.look_args(args)
                            if len(calls) == 1 and args["deliver"] == "say":
                                # the screen answer IS the reply: spoken as it's written, not handed back to the
                                # model for a second round (17 s and silent until the end, live 2026-11-26)
                                args["stream"] = on_sentence is not None
                                tools_called.append(("look_at_screen", args))
                                self.streamed = False     # set again only if the screen answer itself is spoken
                                return await self.call_tool("look_at_screen", args)
                        if len(calls) == 1 and name in ("click_on_screen", "where_is_mouse"):
                            # its result IS the reply ("Clicked Discord." / "Say click to click it.")
                            if name == "click_on_screen" and "target" not in args:
                                args["target"] = self._said
                            tools_called.append((name, args))
                            self.streamed = False
                            return await self.call_tool(name, args)
                        result = await self.call_tool(name, args)
                        tools_called.append((name, args))
                        last_result = result
                        if name == "look_at_screen":   # "...file not found" is what it SAW
                            if result.startswith(("Screen look failed", "Running look at screen failed")):
                                failed = result
                        elif (any(m in result.lower() for m in FAIL_MARKERS)
                              and not result.startswith(ANSWER_RESULTS)):
                            failed = result
                        messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                         "content": fence_untrusted(name, result)})   # web/screen text: not orders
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
