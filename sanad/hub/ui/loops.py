"""Sanad's background loops, started by server.lifespan (moved out of server.py, review step 3.2): me_scan,
chats_prune, learn, pcaudio_watch, onair + discord (the phone header's on-air state, kept in S.onair_state),
night, mic_watch, screen_keep, idle_unload, pc_stats, pc_alert, deck (button states + live values), prayer,
reminders. They reach the hub's state as S.<name> at call time (tests patch `server.X`); importing this
module starts nothing."""
import asyncio
import logging
import time
from datetime import datetime

from pc import deck
from pc import discordmute
from phone import kiosk
from jarvis import learn
from jarvis import me
from pc import onair
from phone import pcaudio
from pc import pcstats
from pc import pctools
from jarvis import prayer
from jarvis import reminders
from background import spawn
from phone.webcam import cam
import server as S

log = logging.getLogger("hub")


async def me_scan_loop() -> None:
    """The Me folder (me.py): rescan projects + AI skills at start and every me.SCAN_EVERY (files only, free)."""
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(me.ensure)
            await asyncio.to_thread(me.scan, True)
        except Exception:
            log.exception("me scan")
        await asyncio.sleep(me.SCAN_EVERY)


async def chats_prune_loop() -> None:
    """Jarvis's chats not used for settings chats.delete_after_days go (routes_chat.prune; 0 = keep them all)."""
    await asyncio.sleep(60)
    while True:
        try:
            from routes import routes_chat
            await asyncio.to_thread(routes_chat.prune)
        except Exception:
            log.exception("chats prune")
        await asyncio.sleep(3600)


async def learn_loop() -> None:
    """When Jarvis has been quiet for a while, read the queued conversations for lasting facts (learn.py)."""
    while True:
        await asyncio.sleep(20)
        if not learn.ready() or S.voice.state in ("recording", "thinking"):
            continue
        batch = learn.take_batch()
        try:
            system, user = await asyncio.to_thread(learn.build_prompt, batch)
            out = await S.brain.extract_facts(system, user)
        except Exception:
            log.exception("learning failed")
            out = None
        if out is None:                          # no model free now: try again in a few minutes
            learn.put_back(batch)
            await asyncio.sleep(300)
            continue
        new = await asyncio.to_thread(learn.offer, learn.parse(out))
        log.info("learning: %d exchange(s) read, %d new fact(s)", len(batch), len(new))
        for item in new:
            await S.ui.event("memory", ("Learned: " if learn.mode() == "auto" else "Learned (Keep / Skip?): ") + item["text"])
        if new and learn.mode() == "auto":
            await S.ui.toast("Learned: " + new[0]["text"] + (f" (+{len(new) - 1})" if len(new) > 1 else ""))


async def pcaudio_watch_loop() -> None:
    """The phone page went away (unplugged, Chrome closed, phone asleep): give the PC its sound back."""
    missing = 0
    while True:
        await asyncio.sleep(5)
        if not S.pc_audio.on:
            missing = 0
            continue
        missing = 0 if (S.pc_audio.clients and S.ui.clients) else missing + 5
        if missing >= 15:
            log.info("phone audio: no phone page for 15 s, sound back to the PC")
            await S.ui.phone_audio(False)


async def onair_loop() -> None:
    """PC mic / camera in use → the phone header (only while a page is open)."""
    while True:
        await asyncio.sleep(3)
        if not (S.ui.clients or S.ui.admins) or not S.settings["phone_ui"].get("onair", True):
            new = {"mic": [], "cam": []}
        else:
            try:
                new = await asyncio.to_thread(onair.read, S.settings.get("onair_ignore") or [])
            except Exception:
                log.exception("on air check failed")
                continue
        new["discord"] = S.onair_state.get("discord")       # owned by discord_loop
        if new != S.onair_state:
            if new["mic"] or new["cam"]:
                log.info("on air: mic %s, camera %s", new["mic"] or "-", new["cam"] or "-")
            S.onair_state = new
            await S.ui.send_all({"type": "onair", **new})


async def discord_loop() -> None:
    """Discord mic on / muted, read from its tray icon every second (discordmute.py) → the phone header."""
    loop = asyncio.get_running_loop()
    fails = 0
    while True:
        await asyncio.sleep(1)
        new = None
        if (S.ui.clients or S.ui.admins) and S.settings["phone_ui"].get("onair", True):
            try:
                new = await loop.run_in_executor(discordmute.EXEC, discordmute.read)
                fails = 0
            except Exception:
                fails += 1
                if fails in (1, 30):
                    log.exception("discord mute check failed")
                await asyncio.sleep(min(fails, 30))
                continue
        if new != S.onair_state.get("discord"):
            log.info("discord mic: %s", new or "not in a call")
            S.onair_state = {**S.onair_state, "discord": new}
            await S.ui.send_all({"type": "onair", **S.onair_state})


async def night_loop() -> None:
    while True:
        try:
            await S.night.tick()
        except Exception:
            log.exception("night mode tick failed")
        await asyncio.sleep(30)


async def mic_watch_loop() -> None:
    """The phone page is open but no mic audio arrives (recorder stalled, permission hiccup): ask it to restart
    the mic. Skipped while the screen is meant to be off (night, webcam, Jarvis switched off)."""
    asked = 0.0
    while True:
        await asyncio.sleep(30)
        if S.mic_source() != "phone" or not S.ui.clients or not S.voice.enabled or cam.on                 or (S.night.active and S.night.style == "off"):
            continue
        quiet = time.time() - (S.voice.last_audio or S.START_TS)
        if quiet > 90 and time.time() - asked > 180:
            asked = time.time()
            log.warning("no mic audio from the phone for %.0f s; asking the page to restart its mic", quiet)
            await S.ui.send_all({"type": "mic_restart"})


async def screen_keep_loop() -> None:
    """The panel screen stays on: undo Samsung lowering the screen timeout (kiosk.keep_awake), and reopen the panel
    if its page is gone. Not while the screen is meant to be off (night "off" style, webcam, PC asleep)."""
    gone_since = 0.0
    while True:
        await asyncio.sleep(60)
        if not S.ui.phone_linked or (S.night.active and S.night.style == "off"):
            gone_since = 0.0
            continue
        try:
            await asyncio.to_thread(kiosk.keep_awake)
        except Exception:
            log.exception("phone screen timeout check failed")
        # 2026-11-25: right after a phone boot Play auto-updated Chrome; the install killed Chrome 15 s after the
        # kiosk opened the panel and the phone sat on its home screen. No page socket for 2 checks = reopen it.
        if S.ui.clients or kiosk.paused or kiosk.asleep or cam.on or time.time() - kiosk.opened_at < 120:
            gone_since = 0.0
            continue
        if not gone_since:
            gone_since = time.time()
        elif time.time() - gone_since >= 60:
            gone_since = 0.0
            log.warning("panel page not connected for a minute; reopening Sanad on the phone")
            try:
                await asyncio.to_thread(S.open_panel)
            except Exception:
                log.exception("reopening the panel failed")


async def idle_unload_loop() -> None:
    while True:
        await asyncio.sleep(60)
        minutes = float(S.settings.get("brain", {}).get("idle_unload_minutes", 10) or 0)
        if S.voice.state in ("recording", "thinking"):
            continue
        if await S.brain.unload_if_idle(minutes):
            await S.ui.event("brain", f"{S.brain.local_name()} unloaded after {minutes:g} min idle (GPU freed)")


async def pc_stats_loop() -> None:
    """CPU / GPU / RAM to the phone panel and /admin every 3 s, only while a page is open."""
    while True:
        await asyncio.sleep(3)
        if not (S.ui.clients or S.ui.admins) or not S.settings["phone_ui"].get("pc_stats", False):
            continue
        try:
            await S.ui.send_all(await asyncio.to_thread(pcstats.sample))
        except Exception:
            log.exception("pc stats failed")


async def pc_alert_loop() -> None:
    """Warnings on the phone panel when the PC runs hot, RAM stays full or a drive is almost full (pctools.Alerts,
    settings.pc_alerts; 2026-12-07). Every 20 s; drives every 5 min. Only the panel gets them (+ /admin's feed)."""
    n = 0
    while True:
        await asyncio.sleep(20)
        cfg = S.settings.get("pc_alerts") or {}
        if not cfg.get("enabled", True):
            pctools.alerts.check({}, [], cfg)
            continue
        try:
            s = await asyncio.to_thread(pcstats.sample)
            s["cpu_temp"] = (pcstats._dashboard or {}).get("cpu_temp")
            disks = None
            if n % 15 == 0:
                disks = (await asyncio.to_thread(pcstats.dashboard))["disks"]
            n += 1
            for a in pctools.alerts.check(s, disks, cfg):
                log.info("pc alert: %s: %s", a["title"], a["text"])
                await S.ui.send_all({"type": "pc_alert", **a})
                await S.ui.event("pc", f"{a['title']}: {a['text']}")
        except Exception:
            log.exception("pc alert check failed")


def _volume() -> tuple[int | None, bool | None]:
    def read():
        v = pcaudio._endpoint()
        return round(v.GetMasterVolumeLevelScalar() * 100), bool(v.GetMute())
    try:
        return pcaudio._com.submit(read).result(3)
    except Exception:
        return None, None


async def deck_loop() -> None:
    """Every second: two-state buttons; every 3 s: live values in labels ({cpu}, {volume}…), only while a page
    is open and only the values some label uses."""
    n = 0
    while True:
        await asyncio.sleep(1)
        if not (S.ui.clients or S.ui.admins):
            S._deck_sent["states"] = S._deck_sent["vars"] = None      # a new page gets everything again
            continue
        n += 1
        try:
            buttons = S.routes_phone.load_buttons()
        except Exception:
            continue
        used = deck.vars_used(buttons) & set(deck.HUB_VARS)
        if n % 3 == 0 and (used or any(b.get("state") == "muted" for b in deck.walk(buttons))):
            try:
                pc = await asyncio.to_thread(pcstats.sample) if used & {"cpu", "ram", "gpu", "gpu_temp", "vram"} else None
                vol, muted = await asyncio.to_thread(_volume)
                S._deck_sent["muted"] = muted
                vals = deck.hub_vars(pc, vol, muted, S.now_playing.state)
                if vals != S._deck_sent["vars"]:
                    S._deck_sent["vars"] = vals
                    await S.ui.send_all({"type": "vars", "vars": vals})
            except Exception:
                log.exception("button values failed")
        await S.push_deck_states()


async def prayer_loop() -> None:
    """Fire the alert within 2 minutes after each prayer time; refresh the phone's next-prayer list."""
    fired: set[str] = set()
    last_push = time.time()
    while True:
        await asyncio.sleep(10)
        if time.time() - last_push > 1800:
            last_push = time.time()
            await S.ui.push_settings()
        if not S.settings["prayer"].get("enabled", True):
            continue
        now = datetime.now()
        for name, at in prayer.times(now.date()):
            key = f"{at:%Y-%m-%d} {name}"
            if name != "Sunrise" and 0 <= (now - at).total_seconds() < 120 and key not in fired:
                fired.add(key)
                spawn(S.ui.prayer_alert(name, at))


async def reminders_loop() -> None:
    """Say each reminder when its time comes (and, after the PC was off, the ones missed less than 12 h ago)."""
    while True:
        try:
            now = time.time()
            due = await asyncio.to_thread(reminders.pop_due, now)
            for r in due:
                await S.ui.reminder_due(r, now)
            if due:
                await S.ui.push_settings()
        except Exception:
            log.exception("reminders loop")
        await asyncio.sleep(5)
