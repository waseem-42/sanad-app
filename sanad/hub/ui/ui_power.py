"""Confirm-first actions and power (UIHub, split out of server.py, review step 3.2): request_confirm /
resolve_confirm (agents, PC fixes), the voice shutdown countdown (_power, abort_power), night mode
(night_phrase, night_enter / night_leave) and the idle dim of the phone.
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import asyncio
import logging
import time

from pc import actions
from aitools import agent_runner
from phone import kiosk
from phone import night as night_mod
from pc import pctools
from phone import phone
from jarvis import prayer
from jarvis import weather
from background import spawn
from config import DEFAULT_PROFILE
import server as S

log = logging.getLogger("hub")


class PowerMixin:
    async def request_confirm(self, args: dict) -> str:
        cid = str(next(self._ids))
        agent = args.get("agent", "claude")
        profile = args.get("profile") or DEFAULT_PROFILE
        who = "Codex" if agent == "codex" else f"Claude ({profile})"
        where = f" in {args['project']}" if args.get("project") else ""
        self.pending = {cid: {**args, "profile": profile}}       # only the latest request is pending
        await self.send_all({"type": "confirm", "id": cid,
                             "title": f"Send to {who}{where}?", "text": args.get("prompt", "")})
        return f"Confirm on the phone to send this to {who}."

    # ------------------------------------------------------------ "turn off the PC" (confirm, then a 10 s countdown)
    async def request_power(self, kind: str) -> str:
        cid = str(next(self._ids))
        label = "Restart" if kind == "restart" else "Shut down"
        self.pending = {cid: {"kind": "power", "power": kind, "expires": time.time() + 30}}
        await self.send_all({"type": "confirm", "id": cid, "ok": label, "title": f"{label} the PC?",
                             "text": "Save your work first.\nSay “yes” or tap the button (30 s)."})
        spawn(self._expire_confirm(cid, 30))
        return f"{label} the PC? Say yes to confirm."

    # ------------------------------------------------------------ Jarvis: "end Chrome", "clean up my PC" (confirm first)
    async def request_pc_fix(self, do: str, target: str, title: str, text: str) -> str:
        """End task / clean asked by voice: a Yes on the phone (or "yes") first, like power (2026-12-07)."""
        cid = str(next(self._ids))
        self.pending = {cid: {"kind": "pcfix", "do": do, "target": target, "expires": time.time() + 30}}
        ok = "End" if do == "end_app" else "Clean"
        await self.send_all({"type": "confirm", "id": cid, "ok": ok, "title": title,
                             "text": text + "\nSay “yes” or tap the button (30 s)."})
        spawn(self._expire_confirm(cid, 30))
        return title + " Say yes to confirm."

    async def _expire_confirm(self, cid: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        if cid in self.pending:                       # nobody answered: never shut down later by surprise
            self.pending.pop(cid, None)
            await self.send_all({"type": "confirm_done", "id": cid})

    async def _power(self, kind: str) -> str:
        if not await asyncio.to_thread(actions.pc_power, kind):
            await self.say("Windows refused the request.")
            return "Windows refused the request."
        self.power_until = time.time() + actions.POWER_DELAY + 1
        verb = "Restarting" if kind == "restart" else "Shutting down"
        await self.event("power", f"PC {kind} in {actions.POWER_DELAY} s (voice)")
        await self.send_all({"type": "power", "kind": kind, "seconds": actions.POWER_DELAY})
        await self.say(f"{verb} in {actions.POWER_DELAY} seconds. Say cancel to stop.")
        return f"{verb} the PC in {actions.POWER_DELAY} seconds. Say cancel to stop it."

    async def abort_power(self) -> str:
        self.power_until = 0.0
        ok = await asyncio.to_thread(actions.pc_power_abort)
        await self.send_all({"type": "power_done"})
        await self.event("power", "PC shutdown cancelled")
        return "Cancelled. The PC stays on." if ok else "Nothing to cancel."

    # ------------------------------------------------------------ confirm + run agent
    async def resolve_confirm(self, cid: str, ok: bool) -> str:
        """A Yes / No on a pending confirm (voice, the phone's button, a typed yes in Pocket chat) -> what was said."""
        req = self.pending.pop(cid, None)
        await self.send_all({"type": "confirm_done", "id": cid})
        if req is None:
            return ""
        if req.get("kind") == "power":
            if not ok:
                await self.say("Okay, the PC stays on.")
            elif time.time() > req["expires"]:
                await self.say("That request expired. Say it again if you still want it.")
            else:
                return await self._power(req["power"])
            return "Okay, the PC stays on." if not ok else "That request expired. Ask again if you still want it."
        if req.get("kind") == "pcfix":
            if not ok:
                await self.say("Okay, I left it.")
            elif time.time() > req["expires"]:
                await self.say("That request expired. Say it again if you still want it.")
            else:
                fn = pctools.end_app if req["do"] == "end_app" else pctools.clean
                out = await asyncio.to_thread(fn, req["target"])
                await self.event("pc", out)
                await self.say(out)
                return out
            return "Okay, I left it." if not ok else "That request expired. Ask again if you still want it."
        if not ok:
            await self.say("Cancelled.")
            return "Cancelled."
        who = "Codex" if req.get("agent") == "codex" else "Claude"
        await self.say(f"Sent to {who}. I'll tell you when it's done.")
        spawn(self._run_agent(req, who))
        return f"Sent to {who}. The answer will show on the phone."

    async def _run_agent(self, req: dict, who: str) -> None:
        out = await asyncio.to_thread(agent_runner.run, req.get("agent", "claude"), req["prompt"],
                                      req.get("project"), req.get("profile", DEFAULT_PROFILE))
        await self.send_all({"type": "agent_result", "who": who, "prompt": req["prompt"], "text": out[:3000]})
        await self.say(f"{who} finished. The answer is on the screen.")

    # ------------------------------------------------------------ night mode ("good night" / "good morning")
    async def night_phrase(self, text: str) -> None:
        if night_mod.GOOD_MORNING.match(text):
            if not S.night.active:
                await self.say("Good morning. " + await asyncio.to_thread(weather.report, "now"))
                return
            await S.night.leave("voice")
            await asyncio.sleep(1.5)                   # screen + page wake up before the greeting plays
            await self.say("Good morning. " + await asyncio.to_thread(weather.report, "now") + " " + prayer.next_text())
            return
        until = S.night.end_time()
        when = prayer.clock(until) if until else "morning"
        style = S.settings["night"].get("style", "off")
        line = (f"Good night. The panel is off until {when}." if style == "off"
                else f"Good night. I'll keep a dim clock until {when}.")
        await self.send_all({"type": "reply", "text": line})
        seconds = await self.speak(line)
        await asyncio.sleep(seconds + 0.4)             # let it finish before the screen (and its speaker) sleeps
        await S.night.enter("voice")

    async def night_enter(self, style: str, was: bool) -> None:
        if not was:
            await self.adopt_manual_brightness(entering_night=True)
        if S.pc_audio.on:
            await self.phone_audio(False)
        await self.send_all({"type": "night", "on": True, "style": style,
                             "until": prayer.clock(S.night.until) if S.night.until else ""})
        await self.event("night", f"Night mode on ({'screen off' if style == 'off' else 'dim clock'})"
                                  + (f" until {prayer.clock(S.night.until)}" if S.night.until else ""))
        if not self.phone_linked:
            return
        if style == "off":
            await asyncio.to_thread(kiosk.sleep_phone)
        else:
            await asyncio.to_thread(phone.set_brightness, 1)

    async def night_leave(self) -> None:
        await self.send_all({"type": "night", "on": False})
        await self.event("night", "Night mode off")
        if self.phone_linked:
            await asyncio.to_thread(kiosk.wake_phone)
            await asyncio.to_thread(phone.set_brightness, kiosk.BRIGHTNESS)
        self._idle_dimmed = False

    # ------------------------------------------------------------ idle: the phone dims a little
    async def adopt_manual_brightness(self, entering_night: bool = False) -> None:
        """The user may move the brightness slider on the phone (quick panel). Before Sanad changes the
        brightness itself (idle dim, night), keep that value as the new normal so it isn't undone."""
        if getattr(self, "_idle_dimmed", False) or (S.night.active and not entering_night) or not self.phone_linked:
            return
        try:
            now = await asyncio.to_thread(phone.get_brightness)
        except Exception:
            return
        if now and now != kiosk.BRIGHTNESS:
            kiosk.BRIGHTNESS = now
            S.settings["phone"]["brightness"] = now
            S.save_settings(S.settings)
            log.info("phone brightness changed on the phone: %d (kept)", now)

    async def phone_idle(self, idle: bool) -> None:
        if S.night.active or not self.phone_linked or idle == getattr(self, "_idle_dimmed", False):
            return
        if idle:
            await self.adopt_manual_brightness()
        pct = int(S.settings["phone"].get("idle_dim", 50) or 100)
        self._idle_dimmed = idle
        if pct >= 100:
            return
        value = max(1, round(kiosk.BRIGHTNESS * pct / 100)) if idle else kiosk.BRIGHTNESS
        await asyncio.to_thread(phone.set_brightness, value)
        log.info("phone %s: brightness %d", "idle" if idle else "active", value)
