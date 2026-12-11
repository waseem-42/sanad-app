"""Part of Jarvis's Brain (brain.py): screen, clipboard and mouse: look_at_screen, _read_screen, _see_claude / _see_local, explain_clipboard, where_is_mouse, click_on_screen, set_vision, _codex_once.

Split out of brain.py on 2026-12-09; `class Brain(ScreenMixin, ...)` in brain.py, so self.* is the Brain.
"""
from jarvis.brain_words import *  # noqa: F403  (constants, regexes, helpers and the modules brain uses)
from jarvis.brain_reply import *  # noqa: F403


class ScreenMixin:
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
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=90) as client:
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

    async def _text_local(self, prompt: str, speak=None, max_tokens: int = 400, quiet: bool = False) -> str | None:
        """One plain answer from the local model in Bionic (no tools, no thinking). None = Bionic closed or it
        failed. Tests and the eval replace this. quiet = a page asked (sort my skills): say nothing aloud."""
        if not await self.lm_up():
            await asyncio.to_thread(self.start_bionic)
            if time.time() - self._bionic_started < BIONIC_BOOT_S and not quiet:
                self.hold_on()
            if not await self.wait_bionic():
                return None
        try:
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=90) as client:
                model = await self._lm_model(client, announce="" if quiet else "One moment.")
                if not model:
                    return None
                self.last_used = time.time()
                payload = {"model": model, "temperature": 0.3, "max_tokens": max_tokens, "reasoning_effort": "none",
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
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=90) as client:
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
        sanad/data/.jarvis (agents.py hides that folder's sessions from the phone). Only its last message is kept.
        None = no Codex / it failed. Tests replace this (conftest)."""
        from aitools import agent_runner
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
