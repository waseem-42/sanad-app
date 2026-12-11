"""Jarvis's tools that change Sanad (UIHub, split out of server.py, review step 3.2): router address,
screensaver, AI usage / engine / models / watch, screen looks, buttons and sounds by name, mic, Sanad
Remote, setup / update / GitHub, phone + PC alerts, vision, webcam mode, soundboard, Drive phone space,
old chats, Talk / Type, speaker, PC sound out of the phone speaker.
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import asyncio
import logging
import time

from pc import actions
from aitools import aidetect, aisync
from pc import deck
from jarvis import gemini_live
from jarvis import groq
from jarvis import models
from jarvis import pcmic
from pc import pctools
from pc import remote_view
from net import router as router_mod
from pc import soundboard
from net import tailnet
import updates
from background import spawn
from phone.webcam import cam
import server as S

log = logging.getLogger("hub")


class ControlsMixin:
    async def router_address(self, address=None):
        if address is not None:
            try:
                router_mod.router.configure(address)
            except ValueError as exc:
                return str(exc)
            S.settings["router"]["address"] = router_mod.lan.router_address(address)
            S.save_settings(S.settings)
        return "Router address is " + router_mod.router.address

    async def saver_motion(self, motion):
        if motion not in ("drift", "bounce"):
            return "Choose Drift or Bounce."
        S.settings["screensaver"]["motion"] = motion
        S.save_settings(S.settings)
        await self.push_settings()
        return "The screensaver now uses " + motion + "."

    async def ai_check(self) -> list[dict]:
        """Check for AI (admin → Setup → AI on this PC, voice "check for AI"): a fresh scan, hooks brought in line with
        the followed accounts (aisync.reconcile, failed ones retried now), Usage reads again now."""
        conf = S.settings["quota"]
        if await asyncio.to_thread(aisync.reconcile, conf, True):
            await S.on_quota()
        S.quota.rescan()
        return await asyncio.to_thread(aisync.report, conf)

    async def ai_usage(self, name: str, on: bool) -> str:
        """Follow an AI (or one Claude profile) in Usage and AI Sessions, or stop: one click in /admin, or by voice."""
        rows = await asyncio.to_thread(aidetect.scan, 0)
        hits = aidetect.find(rows, name)
        if not hits:
            return f"I didn't find {name} on this PC. Say 'check for AI' to see what is here."
        ok = [r for r in hits if r["usage"] and (r["signed_in"] or not on)]
        if not ok:
            r = hits[0]
            return (f"{r['name']} isn't signed in, so it has no usage to show." if r["usage"]
                    else f"Sanad can't read {r['name']}'s usage limits.")
        return await self.ai_follow(ok, on)

    async def ai_follow(self, rows: list[dict], on: bool) -> str:
        """aisync.track + everything that hangs on it: settings saved, Usage re-read, the account's open sessions
        dropped on Remove, both lists pushed to the phone and /admin. Used by ai_usage and Setup → hooks."""
        conf, done, failed = await asyncio.to_thread(aisync.track, S.settings["quota"], rows, on)
        if done:
            S.settings["quota"] = conf
            S.save_settings(S.settings)
            S.quota.enabled = bool(conf.get("enabled"))
            S.quota.rescan()
            await self.push_settings()
            await S.on_quota()
            if not on:
                await S.agents.forget({r["id"] for r in done})
        name = lambda r: "Claude " + r["label"] if r["ai"] == "claude" else r["name"]   # noqa: E731
        both = " and AI Sessions" if any(aisync.linked(r) for r in done) else ""
        text = (f"{', '.join(name(r) for r in done)} {'added to' if on else 'removed from'} Usage{both}"
                + (" on the phone." if on else ".") if done else "")
        if failed:
            text += (" " if text else "") + "; ".join(
                f"Couldn't {'add' if on else 'remove'} {name(r)}: its settings file couldn't be changed ({err}), so "
                f"it stays as it was in Usage and AI Sessions." for r, err in failed)
        return text

    async def panel_buttons(self, on) -> str:
        """Voice / admin → Phone: show or hide the button grid on the phone panel (off = more room for the rest)."""
        S.settings["phone_ui"]["buttons"] = bool(on)
        S.save_settings(S.settings)
        await self.push_settings()
        return "The phone shows its buttons again." if on else "Buttons hidden: the phone panel uses the space for the rest."

    async def set_engine(self, engine: str, model: str | None = None) -> str:
        """Voice: "change the model to Gemma" / "switch to Claude" (same as admin → Jarvis → Settings → Brain → Use)."""
        b = S.settings["brain"]
        models.put_first(b, engine)                 # #1 of the AI models chain, the rest keep their order
        if model:
            b["claude_model"] = model
        S.save_settings(S.settings)
        await asyncio.to_thread(S.apply_brain, True)
        await self.event("brain", f"Brain: {S.brain.engine_label()} (voice)")
        if engine.startswith("provider:"):
            return "Jarvis now uses " + S.brain.engine_label() + "."
        if engine == "claude":
            return f"Okay, I'm thinking with Claude {S.brain.claude.model.title()} now."
        if engine == "groq":
            if not groq.ready():
                return "Okay, Groq is selected, but its key is missing, so another brain answers for now."
            return f"Okay, I'm thinking with {groq.name(S.brain.groq_model)} on Groq now."
        if await S.brain.lm_up():
            return f"Okay, I'm thinking with {S.brain.local_name()} now."
        if time.time() - S.brain._bionic_started < 5:
            return f"Okay, {S.brain.local_name()} is starting. It answers in a few seconds."
        return f"Okay, {S.brain.local_name()} is selected. Bionic didn't start, so Claude answers until you open it."

    async def ai_models(self, do: str = "list", eid: str = "") -> str:
        """Voice: "what are your backup models" / "remove Claude from your backups" (= Jarvis → Settings → Brain)."""
        from routes import routes_models
        if do in ("add", "remove"):
            b = S.settings["brain"]
            try:
                (models.add if do == "add" else models.drop)(b, eid)
            except ValueError as e:
                return str(e)
            S.save_settings(S.settings)
            await asyncio.to_thread(S.apply_brain, True)
            await self.push_settings()
        rows = routes_models.state()["chain"]
        names = [r["name"] + ("" if r["status"] == "Ready" else f" ({r['status'].lower()})") for r in rows]
        used = sum(r["today"]["requests"] for r in rows)
        order = names[0] + (", then " + ", then ".join(names[1:]) if names[1:] else "")
        lead = {"add": "Added. ", "remove": "Removed. "}.get(do, "")
        gem = ""
        if gemini_live.ready():
            gem = (" Gemini Live is set up: Talk with Gemini is " + ("on, so I answer with it. " if S.live.on() else "off. ")
                   + "Live calls always use it.")
        return (f"{lead}I think with {order}; Claude Haiku is the last resort. "
                f"{used} question{'s' if used != 1 else ''} today.{gem}")

    def watch_ai(self) -> str:
        working = [s for s in self.agents.snapshot()["sessions"] if s["state"] == "working"] if self.agents else []
        if not working:
            return "No AI is working right now."
        self.ai_watch = {s["key"] for s in working}
        names = " and ".join(sorted({"Codex" if s["kind"] == "codex" else "Claude" for s in working}))
        return f"Okay, I'll tell you when {names} finishes."

    # ------------------------------------------------------------ Jarvis knows himself (skills.py, 2026-11-26)
    def screen_look_msg(self) -> dict:
        return {"type": "screen_look", "active": self.screen_looks > 0}

    async def screen_look(self, active: bool) -> None:
        was_active = self.screen_looks > 0
        self.screen_looks += 1 if active else -1
        if was_active != (self.screen_looks > 0):
            await self.send_all(self.screen_look_msg())

    async def screen_seen(self, name: str, where: str) -> None:
        """What Jarvis looked at, in his conversation in /admin (a small copy, screen.keep_for_chat); not the phone."""
        await self.send_admins({"type": "screen", "text": f"Looked at {where}", "img": name})

    def button_labels(self) -> list[str]:
        """The phone panel's button labels (folders too), for the AI's prompt and press_button."""
        try:
            return [str(b["label"]) for b in deck.walk(S.routes_phone.load_buttons()) if b.get("label")]
        except Exception:
            return []

    def sound_names(self) -> list[str]:
        try:
            return [s["name"] for s in S.board.sounds()]
        except Exception:
            return []

    async def press_button_named(self, label: str) -> str:
        """press_button tool: by label, then voice phrase, then the closest label (≥ 0.75)."""
        import difflib
        q = S.norm_phrase(label)
        buttons = list(deck.walk(S.routes_phone.load_buttons()))
        b = (next((b for b in buttons if S.norm_phrase(b.get("label") or "") == q), None)
             or S.button_for_phrase(label)
             or next((b for b in buttons if q and len(q) > 2 and q in S.norm_phrase(b.get("label") or "")), None))
        if b is None and q:
            near = difflib.get_close_matches(q, [S.norm_phrase(x.get("label") or "") for x in buttons], 1, 0.75)
            b = next((x for x in buttons if near and S.norm_phrase(x.get("label") or "") == near[0]), None)
        if b is None:
            return f"I couldn't find a button called {label}."
        return await S.routes_phone.run_button(b, "voice")

    async def set_mic(self, source: str, device_name: str = "") -> str:
        """set_mic tool: listen with the phone's mic or a PC mic (optionally a named one: 'fifine')."""
        if source == "pc":
            want = (device_name or "").strip().lower()
            if want:
                names = await asyncio.to_thread(pcmic.input_devices)
                hit = next((n for n in names if want in n.lower()), None)
                if not hit:
                    return f"I couldn't find a PC microphone called {device_name}."
                S.settings["pc_mic_device"] = hit
            S.settings["mic"] = "pc"
        else:
            S.settings["mic"] = "phone"
        S.save_settings(S.settings)
        S.apply_mic()
        await self.push_settings()
        where = ("the PC mic " + (S.settings.get("pc_mic_device") or "(Windows default)")) if source == "pc" \
            else "the phone's mic"
        await self.event("voice", f"Jarvis listens through {where} (voice)")
        if source != "pc" and not self.clients:
            return "Okay, I'll listen with the phone's mic, but the phone panel isn't open right now."
        return f"Okay, I'm listening with {where} now."

    async def remote_desktop(self, do: str) -> str:
        """remote_desktop tool: Sanad Remote on/off/status, end the live sessions (remote_view.py; /admin -> PC ->
        Remote too). Never says or changes the password by voice (a new one could lock the user out while away)."""
        rs = S.settings.setdefault("remote", {})
        if do in ("on", "off"):
            rs["enabled"] = do == "on"
            S.save_settings(S.settings)
            await self.push_settings()
            if do == "off":
                remote_view.end_sessions(None, "Remote control was turned off on the PC.")
                text = "Remote control is off. Nobody can see or control this PC from another device."
            else:
                text = "Remote control is on. On your phone open Sanad and tap Remote."
            await self.event("remote", text + " (voice)")
            return text
        if do == "end":
            n = remote_view.end_sessions(None, "Ended at the PC.")
            if n:
                await self.event("remote", f"Ended {n} remote session(s) (voice)")
            return f"Done, I ended {n} remote session{'s' if n != 1 else ''}." if n else "Nobody is connected right now."
        return remote_view.describe(rs.get("enabled", True), await asyncio.to_thread(tailnet.self_ip))

    async def setup_status(self) -> str:
        """setup_guide tool: what's left to set up (Home -> Setup)."""
        from routes import routes_admin
        import setup_guide
        return setup_guide.describe(await routes_admin.setup_items())

    async def sanad_update(self, do: str) -> str:
        """sanad_update tool: is a newer Sanad out (installed copies), and install it."""
        if do == "install":
            text = await asyncio.to_thread(updates.install)
            await self.event("update", text + " (voice)")
            return text
        return updates.describe(await asyncio.to_thread(updates.check))

    async def github(self, do: str) -> str:
        """github tool: Sanad on GitHub (github_sync.py; /admin -> PC -> System -> GitHub too). update restarts the hub
        a few seconds after the reply when the hub's own code changed, so the answer is still spoken."""
        import github_sync
        if do == "status":
            return github_sync.describe(await asyncio.to_thread(github_sync.status))
        if do in ("account", "disconnect"):             # the user's own account in the Brain (github_account.py)
            from jarvis import github_account
            if do == "account":
                return await asyncio.to_thread(github_account.describe)
            try:
                r = await asyncio.to_thread(github_account.disconnect)
            except github_account.GitHubError as e:
                return str(e)
            await self.event("github", r["text"] + " (voice)")
            return r["text"]
        r = await asyncio.to_thread(github_sync.upload if do == "upload" else github_sync.update)
        await self.event("github", r["text"] + " (voice)")
        if r.get("restart"):
            from routes import routes_admin
            asyncio.get_running_loop().call_later(8, lambda: spawn(routes_admin.admin_restart(), "restart after update"))
        return r["text"]

    async def set_phone_alerts(self, on: bool) -> str:
        """phone_alerts tool: Sanad Pocket's notifications when Claude Code / Codex asks the user (aialerts.py)."""
        S.settings.setdefault("approvals", {})["phone_alerts"] = bool(on)
        S.save_settings(S.settings)
        await self.push_settings()
        await self.event("approval", "Phone notifications for AI requests " + ("on" if on else "off") + " (voice)")
        return ("Okay, your phone gets a notification when Claude Code or Codex asks you something." if on
                else "Okay, no more phone notifications when an AI asks something.")

    async def set_pc_alerts(self, on: bool) -> str:
        """pc_health alerts_on / alerts_off: the phone panel's hot / RAM / disk warnings (pctools.Alerts)."""
        S.settings.setdefault("pc_alerts", dict(pctools.ALERT_DEFAULTS))["enabled"] = bool(on)
        S.save_settings(S.settings)
        await self.push_settings()
        await self.event("pc", "PC alerts " + ("on" if on else "off") + " (voice)")
        return ("Okay, the phone panel warns you when the PC runs hot, RAM stays full or a drive is almost full."
                if on else "Okay, no more PC warnings on the phone panel.")

    async def set_vision(self, engine: str) -> str:
        """set_vision tool / "use Codex for the screen": who reads a screenshot (/admin → Jarvis → Settings → Brain → Model settings too)."""
        S.settings.setdefault("vision", {})["engine"] = engine
        S.save_settings(S.settings)
        S.brain.set_vision(engine)
        await self.push_settings()
        name = {"codex": "Codex", "local": "the local model"}.get(engine, "Claude")
        await self.event("brain", f"Jarvis sees the screen with {name} (voice)")
        free = " It's free and stays on this PC." if engine == "local" else ""
        return f"Okay, I'll read your screen with {name}.{free} If it can't, another one will."

    async def webcam(self, on: bool) -> str:
        if on:
            c = S.settings["webcam"]
            await asyncio.to_thread(cam.start_output, c["resolution"], c["fps"])
            cam.on = True
            await self.send_all(self.webcam_msg())
            return "Webcam on. Choose OBS Virtual Camera in your app."
        cam.on = False
        await self.send_all({"type": "webcam", "on": False})
        await asyncio.to_thread(cam.stop_output)
        return "Webcam off."

    async def open_soundboard(self) -> str:
        """Jarvis: "play soundboard" / "open sound board" (server.open_soundboard)."""
        return await S.open_soundboard()

    async def play_sound_named(self, name: str) -> str:
        """Jarvis: "play has has on the soundboard" (server.play_sound_named)."""
        return await S.play_sound_named(name)

    async def has_sound_named(self, name: str) -> bool:
        """Jarvis: is "play has has" (no "soundboard" said) one of Safi's sounds? Near-exact names only, so
        "play despacito" still goes to the AI."""
        sounds = await asyncio.to_thread(S.board.sounds)
        return bool(sounds) and soundboard.sound_number(name) is None and \
            soundboard.find_by_name(name, sounds, min_score=0.85) is not None

    @property
    def soundboard_busy(self) -> bool:
        """A soundboard sound is playing: a plain "stop" is for it, not for the video."""
        return bool(S.board.playing)

    async def stop_sounds(self) -> str:
        """Jarvis: "stop soundboard"."""
        if not S.board.playing:
            return "No sound is playing."
        await S.board.stop()
        return "Stopped the soundboard."

    async def drive_phone_space(self, gb) -> str:
        """Jarvis's drive_phone_space: how much of the desk phone's own storage Drive may use (routes_net.set_phone_gb)."""
        from routes import routes_net
        try:
            return routes_net.set_phone_gb(gb if gb not in (None, "") else "auto")
        except ValueError as e:
            return str(e)

    async def old_chats(self, days) -> str:
        """Jarvis's old_chats: how long his chats are kept when nobody uses them (settings chats.delete_after_days,
        0 = forever; /admin → Jarvis → Settings → Brain → Chats). No days = say the current setting."""
        from routes import routes_chat
        cur = int((S.settings.get("chats") or {}).get("delete_after_days") or 0)
        if days in (None, ""):
            return ("Chats are kept forever." if not cur else
                    f"Chats not used for {cur} day{'s' * (cur != 1)} are deleted.")
        try:
            want = float(days)
        except (TypeError, ValueError):
            return "Say a number of days, or never."
        if not 0 <= want <= 3650:
            return "Pick 0 (keep them forever) to 3650 days."
        S.settings["chats"]["delete_after_days"] = int(round(want))
        S.save_settings(S.settings)
        await self.push_settings()
        gone = await asyncio.to_thread(routes_chat.prune)
        n = S.settings["chats"]["delete_after_days"]
        if not n:
            return "Chats are kept forever now."
        return (f"Chats not used for {n} day{'s' * (n != 1)} will be deleted."
                + (f" {gone} old chat{'s' * (gone != 1)} deleted now." if gone else ""))

    async def set_talk_mode(self, mode: str) -> str:
        """Talk / Type (2026-12-05, user: "change if I talk or type, because sometimes I don't put my headphones on").
        Type = the mic stops listening for "Hey Jarvis" and Jarvis answers in text only (no sound); chimes for timers
        and reminders still play. The tray icon shows which one (tray.py); Talk turns both back on."""
        mode = "type" if str(mode).lower().startswith(("type", "text", "quiet", "silent", "write")) else "talk"
        S.settings["talk_mode"] = mode
        S.save_settings(S.settings)
        S.voice.enabled = mode == "talk"
        if mode == "type":
            self._speech_gen += 1                     # stop anything he's saying now
            await self.send_all({"type": "audio_stop"})
            try:
                S.pc_stop("speech")
            except Exception:
                log.exception("stopping speech for Type mode failed")
        await self.voice_state(S.voice.state if S.voice.enabled else "off", {})
        await self.push_settings()
        await self.event("voice", "Type mode: no mic, answers as text" if mode == "type" else "Talk mode: listening and speaking")
        return ("Okay, type mode: I won't listen or speak, I'll answer in text." if mode == "type"
                else "Okay, talk mode: I'm listening and I'll answer out loud.")

    async def set_speaker(self, where: str) -> str:
        S.settings["speaker"] = "phone" if where == "phone" else "pc"
        S.save_settings(S.settings)
        return "I'll speak from the phone." if S.settings["speaker"] == "phone" else "I'll speak from the PC."

    # ------------------------------------------------------------ PC sound out of the phone speaker
    async def phone_audio(self, on: bool | None = None) -> str:
        """on: True / False / None = toggle."""
        if on is None:
            on = not S.pc_audio.on
        if on and not self.clients:
            return "The phone panel isn't open, so I can't play the sound there."
        text = await (S.pc_audio.start() if on else S.pc_audio.stop())
        actions.MEDIA_HOOK = S.phone_media_key if S.pc_audio.on else None
        await self.send_all(self.pcaudio_msg())
        await self.event("pcaudio", text)
        return text

    def pcaudio_msg(self) -> dict:
        return {"type": "pcaudio", "on": S.pc_audio.on, "rate": S.pc_audio.rate, "device": S.pc_audio.device}
