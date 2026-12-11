"""/admin page endpoints: config, buttons, settings, GIFs, prayer/adhan, voices, commands, memory, apps, status, logs, phone, webcam snapshot, brain, restart.
Split out of main.py (2026-11-22). Core state lives in server.py, reached as S.<name>."""
from pc import actions
import asyncio
from jarvis import brain as brain_mod
from pc import deck
from drive import drive
import github_sync
from jarvis import github_account
from aitools import agent_registry, aidetect, aisync
from jarvis import providers
from jarvis import models
from jarvis import groq
from jarvis import gemini_live
from phone import adb_link
from phone import device
import json
from phone import kiosk
import logging
import math
from aitools import approvals as approvals_mod
from jarvis import learn
from jarvis import journal
from jarvis import me
from aitools import aiskills
from phone import night as night_mod
import os
from jarvis import pcmic
from phone import phone
from pc import pcstats
from pc import pctools
from jarvis import prayer
from jarvis import reminders
from jarvis import screen
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
from jarvis import tts
from aitools import workspace
import zlib
from jarvis.brain import fix_heard, prayer_answer
from config import APP_DIR, BUTTONS_FILE, GIF_DIR, LOG_DIR, PORT, WEB_DIR
from datetime import datetime
from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pathlib import Path
from starlette.requests import ClientDisconnect
from jarvis.phrases import dictation_request_lang, format_dictation
from phone.webcam import cam

import server as S
from routes import routes_phone
from routes import routes_share
from background import spawn
from routes.routes_share import (BadRequest, check_fields, check_upload_name, json_body, read_body, upload_length)

log = logging.getLogger("hub")
router = APIRouter()


# ============================================================ admin (settings page on the PC)
ADMIN_ACTIONS = sorted([*actions.ACTIONS, *actions.HUB_ACTIONS])     # a new one needs a Jarvis tool (skills.py)


@router.get("/api/admin/seen/{name}")
async def admin_seen(name: str):
    """A copy of what Jarvis looked at, for his conversation (screen.keep_for_chat). /admin only (LanOnly)."""
    if not screen.SEEN_NAME.match(name) or not (screen.SEEN_DIR / name).is_file():
        return JSONResponse({"ok": False, "text": "That screenshot is gone (only the last 30, for a week)."},
                            status_code=404)
    return FileResponse(screen.SEEN_DIR / name, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=604800"})


@router.get("/admin")
async def admin_page():
    return FileResponse(WEB_DIR / "admin.html", headers={"Cache-Control": "no-store"})


@router.get("/api/admin/system")
async def admin_system():
    d = await asyncio.to_thread(pcstats.dashboard)
    groups = await asyncio.to_thread(pctools.apps)
    return {**d, "disks": d["disks"] + await asyncio.to_thread(pcstats.phone_disks),
            "apps": [{k: g[k] for k in ("name", "key", "count", "cpu", "memory", "protected", "low")}
                     for g in groups if g["key"] not in ("system idle process", "idle")][:30]}


# ---------------------------------------------------------------- System as a tool page (pctools.py, 2026-12-07)
@router.post("/api/admin/system/app")
async def admin_system_app(request: Request):
    """{"name": <app key>, "do": "end" | "lower" | "normal"}: End task / low priority / normal priority."""
    body = await json_body(request)
    name, do = str(body.get("name") or ""), body.get("do")
    if not name or do not in ("end", "lower", "normal"):
        return JSONResponse({"ok": False, "text": 'Send {"name": ..., "do": "end" | "lower" | "normal"}.'},
                            status_code=400)
    text = await asyncio.to_thread(pctools.end_app, name) if do == "end" else         await asyncio.to_thread(pctools.lower_app, name, do == "lower")
    await S.ui.event("pc", text)
    return {"ok": pctools.done(text), "text": text}


@router.get("/api/admin/system/why")
async def admin_system_why():
    return await asyncio.to_thread(pctools.diagnose)


@router.get("/api/admin/system/junk")
async def admin_system_junk():
    return await asyncio.to_thread(pctools.junk)


@router.post("/api/admin/system/clean")
async def admin_system_clean(request: Request):
    what = str((await json_body(request)).get("what") or "")
    if what not in (*pctools.JUNK, "all"):
        return JSONResponse({"ok": False, "text": "Clean temp, recycle, sanad or all."}, status_code=400)
    text = await asyncio.to_thread(pctools.clean, what)
    await S.ui.event("pc", text)
    return {"ok": True, "text": text, "junk": await asyncio.to_thread(pctools.junk)}


_big_seen: set[str] = set()      # paths the last big-files scans showed: only these can be shown in Explorer


@router.get("/api/admin/system/big")
async def admin_system_big(path: str = ""):
    r = await asyncio.to_thread(pctools.big_files, path)
    if r.get("ok"):
        if len(_big_seen) > 2000:
            _big_seen.clear()
        _big_seen.update(x["path"] for x in r["files"] + r["folders"])
    return r


@router.post("/api/admin/system/reveal")
async def admin_system_reveal(request: Request):
    path = str((await json_body(request)).get("path") or "")
    if path not in _big_seen:
        return JSONResponse({"ok": False, "text": "Scan the folder first."}, status_code=403)
    return {"ok": True, "text": await asyncio.to_thread(actions.reveal_path, path)}


@router.get("/api/admin/skills")
async def admin_skills():
    return await asyncio.to_thread(workspace.inventory)


@router.get("/api/admin/config")
async def admin_config():
    try:
        devices = await asyncio.to_thread(S.output_devices)
    except Exception:
        devices = []
    try:
        mics = await asyncio.to_thread(pcmic.input_devices)
        mic_default = await asyncio.to_thread(pcmic.default_input)
    except Exception:
        mics, mic_default = [], ""
    profile = device.current() or {}
    return {
        "buttons": routes_phone.load_buttons(),
        "settings": S.settings,
        "gifs": routes_phone.list_gifs(),
        "actions": ADMIN_ACTIONS + list(deck.BUTTON_ONLY),   # folder / steps: buttons only
        "deck": {"colors": deck.COLORS, "states": deck.LIVE_STATES, "vars": deck.HUB_VARS + deck.PHONE_VARS,
                 "max_steps": deck.MAX_STEPS,
                 "screen": profile.get("screen"),
                 "now": S.deck_states(), "values": S._deck_sent.get("vars") or {}},   # live look for the preview
        "apps": sorted(n.title() for n in (await asyncio.to_thread(actions.start_apps))),
        "audio_devices": devices,
        "mic_devices": mics,
        "mic_default": mic_default,
        "phone_name": profile.get("name") or "phone",
        "sounds": await asyncio.to_thread(S.board.sounds),
        "webcam": {"on": cam.on, "status": cam.status},
        "phone_linked": S.ui.phone_linked,
    }


@router.put("/api/admin/buttons")
async def admin_save_buttons(request: Request):
    items = await json_body(request, list)
    try:
        clean = deck.clean(items, ADMIN_ACTIONS)     # folders, steps, states, long press (deck.py)
    except deck.BadButtons as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    except (TypeError, ValueError, AttributeError) as e:          # e.g. an action that's a list, not a name
        log.info("buttons not saved, bad shape: %r", e)
        return JSONResponse({"ok": False, "text": "Those buttons couldn't be saved: something in them has the "
                             "wrong type."}, status_code=400)
    BUTTONS_FILE.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    await S.ui.send_all({"type": "buttons"})
    log.info("buttons saved (%d, %d with folders)", len(clean), sum(1 for _ in deck.walk(clean)))
    await asyncio.to_thread(S.apply_vocab)
    return {"ok": True, "buttons": clean}


def _bad_settings(patch: dict) -> str | None:
    """Check the patch before saving it or applying any of its side effects."""
    def validate(values, defaults, section=""):
        for name in values.keys() & defaults.keys():
            value, default = values[name], defaults[name]
            path = section + name
            if isinstance(default, dict):
                if not isinstance(value, dict):
                    return f"Settings: {path} must be a group of settings."
                bad = validate(value, default, path + ".")
                if bad:
                    return bad
            elif type(default) in (int, float) or path == "drive.phone_gb" and value != "auto":
                try:
                    if type(value) not in (int, float, str) or not math.isfinite(float(value)):
                        raise ValueError
                    if type(default) is int and not float(value).is_integer():
                        raise ValueError
                except (ValueError, OverflowError):
                    return f"Settings: {path} must be a number."
            elif type(value) is not type(default):
                return f"Settings: invalid value for {path}."
        return None

    bad = validate(patch, S.DEFAULT_SETTINGS)
    if bad:
        return bad
    j = patch.get("jarvis", {})
    if (any(not isinstance(v, str) for v in j.get("aliases", {}).values())
            or any(not isinstance(v, str) for key in ("words", "hidden") for v in j.get(key, []))
            or any(not isinstance(v, dict) or not all(isinstance(v.get(k), str) for k in ("heard", "means"))
                   for v in j.get("corrections", []))):
        return "Settings: provide text for Jarvis's aliases, words, and corrections."
    for section, keys in (("setup", ("skipped", "confirmed")), ("", ("onair_ignore",))):
        values = patch.get(section, {}) if section else patch
        if any(not isinstance(v, str) for key in keys for v in values.get(key, [])):
            return "Settings: expected a list of names."
    days = (patch.get("chats") or {}).get("delete_after_days")
    if days is not None and not 0 <= float(days) <= 3650:
        return "Settings: chats.delete_after_days is 0 (keep them) to 3650 days."
    prayer_patch = patch.get("prayer", {})
    for key, limit in (("lat", 90), ("lon", 180)):
        if key in prayer_patch and not -limit <= float(prayer_patch[key]) <= limit:
            return f"Settings: {key} is out of range."
    return None


@router.put("/api/admin/settings")
async def admin_save_settings(request: Request):
    patch = await json_body(request)
    if "router" in patch:
        return JSONResponse({"text": "Use Network → Save address to change routers."}, status_code=400)
    bad = _bad_settings(patch)
    if bad:
        return JSONResponse({"ok": False, "text": bad}, status_code=400)
    engine = str((patch.get("brain") or {}).get("engine") or "")
    if engine.startswith("provider:") and all(row["id"] != engine[9:] for row in providers.listed()):
        return JSONResponse({"text": "Choose an existing provider."}, status_code=400)
    if (patch.get("screensaver") or {}).get("motion", "drift") not in ("drift", "bounce"):
        return JSONResponse({"text": "Choose Drift or Bounce."}, status_code=400)
    webcam_changed = "webcam" in patch and patch["webcam"] != S.settings["webcam"]
    quota_before = dict(S.settings["quota"])
    for k, v in patch.items():
        if k not in S.DEFAULT_SETTINGS:
            continue
        if isinstance(v, dict):
            S.settings[k].update(v)
        else:
            S.settings[k] = v
    if "quota" in patch:                        # auto off keeps what it followed (Usage + AI Sessions, aisync.py)
        S.settings["quota"] = await asyncio.to_thread(aisync.keep_followed, quota_before, S.settings["quota"])
    b = S.settings["brain"]
    try:                                        # AI models chain: engine = #1 (models.py)
        if isinstance((patch.get("brain") or {}).get("chain"), list):
            models.set_chain(b, patch["brain"]["chain"])
        elif engine:
            models.put_first(b, engine)
    except ValueError as exc:
        return JSONResponse({"text": str(exc)}, status_code=400)
    S.save_settings(S.settings)
    if "prayer" in patch:
        S.apply_prayer()
    await S.ui.push_settings()
    if "brain" in patch and "local_model" in patch["brain"]:
        S.brain.local_model = S.settings["brain"].get("local_model") or ""
        S.brain.model = None
    if "brain" in patch and ({"engine", "chain", "claude_model", "groq_model"} & set(patch["brain"])):
        await asyncio.to_thread(S.apply_brain, True)
        await S.ui.event("brain", f"Brain: {S.brain.engine_label()}")
    if "vision" in patch:
        S.brain.set_vision(S.settings["vision"].get("engine") or "claude")
    if "mic" in patch or "pc_mic_device" in patch:
        S.apply_mic()
        await S.ui.event("voice", "Jarvis listens through the " + ("PC mic" if S.mic_source() == "pc" else "phone mic"))
    if "jarvis" in patch:
        await asyncio.to_thread(S.apply_vocab)
    if "memory" in patch:
        await S.on_learned()
    if "chats" in patch:                        # a shorter keep time deletes the old chats now
        from routes import routes_chat
        await asyncio.to_thread(routes_chat.prune)
    if "tts" in patch:
        spawn(asyncio.to_thread(tts.warm), "tts.warm")   # load the new engine before the next sentence
    if "quota" in patch:
        S.quota.enabled = bool(S.settings["quota"].get("enabled"))
        if not S.quota.enabled:
            S.quota.data.clear()
        S.quota.rescan()                            # read right away when switched on
        await S.on_quota()
        spawn(asyncio.to_thread(aisync.reconcile, S.settings["quota"], True), "ai sync")   # auto on: hook new ones now
    if webcam_changed and cam.on:      # apply new resolution/fps right away
        await S.ui.webcam(True)
    if "phone" in patch and "brightness" in patch["phone"]:
        kiosk.BRIGHTNESS = int(S.settings["phone"]["brightness"])
        S.ui._idle_dimmed = False
        if S.ui.phone_linked and not S.night.active:
            await asyncio.to_thread(phone.set_brightness, kiosk.BRIGHTNESS)
    if "night" in patch:
        if S.night.active and patch["night"].get("style") and patch["night"]["style"] != S.night.style:
            await S.night.enter("style changed", until=S.night.until)
        S.night._was_in_window = None                  # re-read the schedule now (enabling it at night starts it)
        await S.night.tick()
    return {"ok": True, "settings": S.settings}


@router.post("/api/phone/idle")
async def phone_idle(request: Request):
    """The phone page went idle (screensaver / dimmed) or active again: brightness follows."""
    body = await json_body(request)
    if type(body.get("idle")) is not bool:
        raise BadRequest("Send idle as true or false.")
    idle = body["idle"]
    spawn(S.ui.phone_idle(idle))
    return {"ok": True}


@router.post("/api/night/{onoff}")
async def night_toggle(onoff: str):
    if onoff not in ("on", "off"):
        raise BadRequest("Choose on or off.")
    if onoff == "on":
        await S.night.enter("admin/phone")
    else:
        await S.night.leave("admin/phone")
    return {"ok": True, **S.night.status()}


def _saver_upload_target(name: str) -> tuple[str, str] | None:
    filename = re.sub(r"[^\w.-]", "_", re.split(r"[/\\]", name)[-1])
    stem, dot, suffix = filename.rpartition(".")
    ext = dot + suffix.lower()
    if not stem or ext not in routes_phone.IMAGE_EXT + routes_phone.VIDEO_EXT:
        return None
    target_ext = ".mp4" if ext in routes_phone.VIDEO_EXT else dot + suffix
    return stem[:80 - len(target_ext)] + target_ext, ext


@router.post("/api/admin/gifs")
async def admin_upload_gif(request: Request, name: str):
    check_upload_name(name)
    target = _saver_upload_target(name)
    if target is None:
        return JSONResponse({"ok": False, "text": "Only GIF / WebP / PNG / JPG or a video (MP4, WebM, MOV...)"},
                            status_code=400)
    filename, ext = target
    if drive.WIN_RESERVED.fullmatch(filename.split(".")[0].strip()):
        raise BadRequest("Choose a different file name.")
    video = ext in routes_phone.VIDEO_EXT
    limit = 1_000_000_000 if video else 25_000_000
    if (upload_length(request) or 0) > limit:
        raise BadRequest(f"File too big (max {limit // 1_000_000} MB).")
    dst = GIF_DIR / filename
    size = 0
    try:
        # Stage on the destination volume, outside the flat media list, until the file is ready.
        with tempfile.TemporaryDirectory(dir=GIF_DIR, prefix=".upload-") as staging:
            tmp = Path(staging) / ("source" + ext)
            with tmp.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        return JSONResponse({"ok": False, "text": f"File too big (max {limit // 1_000_000} MB)"}, status_code=400)
                    f.write(chunk)
            if not size:
                return JSONResponse({"ok": False, "text": "The file is empty."}, status_code=400)
            if video:
                converted = tmp.with_name("converted.mp4")
                try:
                    await asyncio.to_thread(routes_phone.to_phone_video, tmp, converted)
                except Exception as e:
                    log.warning("video convert failed: %s", e)
                    return JSONResponse({"ok": False, "text": "Couldn't convert this video."}, status_code=400)
                tmp = converted
            saved_size = tmp.stat().st_size
            tmp.replace(dst)
    except ClientDisconnect:
        return JSONResponse({"ok": False, "text": "The upload was cut off. Try again."}, status_code=400)
    except OSError:
        log.exception("screensaver upload could not be saved: %s", filename)
        return JSONResponse({"ok": False, "text": "Couldn't save this file."}, status_code=500)
    if video:
        log.info("screensaver video added: %s (%.1f MB -> %.1f MB)", filename, size / 1e6, saved_size / 1e6)
    await S.ui.push_settings()
    return {"ok": True, "gifs": routes_phone.list_gifs(), "name": filename}


@router.delete("/api/admin/gifs/{name}")
async def admin_delete_gif(name: str):
    check_upload_name(name)
    p = GIF_DIR / name
    if p.parent == GIF_DIR and p.is_file():
        try:
            p.unlink()
        except OSError as e:                          # in use by the phone's player right now
            return JSONResponse({"ok": False, "text": f"Couldn't delete {name}: {e.strerror or e}"}, status_code=409)
    await S.ui.push_settings()
    return {"ok": True, "gifs": routes_phone.list_gifs()}


# ---------------------------------------------------------------- prayer times + adhan
@router.get("/adhan/{name}")
async def adhan_file(name: str):
    check_upload_name(name)
    p = S.ADHAN_DIR / name
    if p.parent != S.ADHAN_DIR or not p.is_file():
        return Response(status_code=404)
    return FileResponse(p)


@router.post("/api/prayer/stop")
async def api_prayer_stop():
    await S.ui.stop_adhan()
    return {"ok": True}


@router.get("/api/admin/prayer")
async def admin_prayer():
    return {**prayer.admin_schedule(datetime.now()),
            "files": S.adhan_files(), "playing": S.adhan_until > time.time(), "settings": S.settings["prayer"]}


@router.post("/api/admin/prayer/test")
async def admin_prayer_test():
    name, at = prayer.upcoming(n=1)[0]
    await S.ui.prayer_alert(name, at, test=True)
    return {"ok": True, "text": f"Test: {prayer.spoken(name)} alert sent."}


@router.post("/api/admin/adhan")
async def admin_upload_adhan(request: Request, name: str):
    check_upload_name(name)
    stem = re.sub(r"[^\w.-]", "_", name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])[:80]
    if not stem.lower().endswith(S.AUDIO_EXT):
        return JSONResponse({"ok": False, "text": "Audio only (MP3, M4A, OGG, WAV...)"}, status_code=400)
    if drive.WIN_RESERVED.fullmatch(stem.split(".")[0].strip()):
        raise BadRequest("Choose a different file name.")
    data = await read_body(request, 30_000_000)
    if data is None:
        return JSONResponse({"ok": False, "text": "File too big (max 30 MB)"}, status_code=400)
    if not data:
        return JSONResponse({"ok": False, "text": "The file is empty."}, status_code=400)
    try:
        (S.ADHAN_DIR / stem).write_bytes(data)
    except OSError as e:
        log.warning("adhan upload not saved: %r", e)
        return JSONResponse({"ok": False, "text": "Couldn't save this file on the PC."}, status_code=500)
    S.settings["prayer"]["file"] = stem
    S.save_settings(S.settings)
    return {"ok": True, "text": f"Adhan set to {stem}.", "file": stem, "files": S.adhan_files()}


@router.post("/api/admin/saver-now")
async def admin_saver_now():
    pages = S.ui.clients.copy()
    await S.ui.send_all({"type": "saver_now"})
    return {"ok": True, "pages": len(pages & S.ui.clients)}


@router.post("/api/admin/webcam/{onoff}")
async def admin_webcam(onoff: str):
    text = await S.ui.webcam(onoff == "on")
    return {"ok": True, "text": text, "on": cam.on}


@router.post("/api/admin/test-voice")
async def admin_test_voice():
    await S.ui.say("Hello, this is Jarvis. Can you hear me?")
    return {"ok": True}


@router.get("/api/admin/voices")
async def admin_voices():
    return {"voices": [{"id": k, "name": v} for k, v in tts.VOICES.items()], "selected": tts.config}


@router.post("/api/admin/say")
async def admin_say(request: Request):
    """Make Jarvis say a sentence (PC or phone speaker, per settings)."""
    text = _message_text(await json_body(request), 300)
    if text:
        await S.ui.say(text)
    return {"ok": True}


@router.post("/api/admin/toast")
async def admin_toast(request: Request):
    """Show a message on the phone screen."""
    text = _message_text(await json_body(request), 200)
    if text:
        await S.ui.toast(text)
    return {"ok": True}


def _message_text(body: dict, limit: int) -> str:
    """The text to say / show: "" (nothing happens, as before) when there's none; 400 when it isn't text."""
    check_fields(body, text=str)
    return body.get("text", "").strip()[:limit]


@router.post("/api/admin/run")
async def admin_run(request: Request):
    """Run one action with its arguments right now (button test from /admin, nothing is saved)."""
    b = await json_body(request)
    check_fields(b, run=str, hold=(dict, type(None)), on_action=(dict, type(None)))
    which = b.get("run")                                # "hold" / "on": try the long-press / tap-while-on action
    if which in ("hold", "on_action") and isinstance(b.get(which), dict):
        b = {**b, **b[which]}
    check_fields(b, id=str, label=str)
    action, args = b.get("action"), b.get("args") or {}
    if not isinstance(action, str) or not isinstance(args, dict):
        return JSONResponse({"ok": False, "text": "Send an action name and its arguments."}, status_code=400)
    if action not in ADMIN_ACTIONS and action not in deck.BUTTON_ONLY:
        return JSONResponse({"ok": False, "text": f"Action not allowed: {action}"}, status_code=400)
    if action in deck.BUTTON_ONLY:
        try:
            [validated] = deck.clean([{**b, "action": action, "args": args, "hold": None, "on_action": None}], ADMIN_ACTIONS)
        except deck.BadButtons as e:
            return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
        args = validated["args"]
    text = await routes_phone.run_action(action, args, {"id": b.get("id") or "test", "label": b.get("label") or ""}, "admin")
    await S.ui.event("test", f"{b.get('label') or action}: {text}")
    return {"ok": True, "text": text}




# ---------------------------------------------------------------- the Brain = the Me folder (me.py, 2026-12-08)
def _warm_claude() -> None:
    if S.brain.engine == "claude":                       # a kept-open Claude conversation re-reads the prompt
        threading.Thread(target=S.brain.warm_claude, daemon=True).start()


async def _me_state() -> dict:
    data = await asyncio.to_thread(me.galaxy)
    return {**data, "learn": {"mode": learn.mode(), "items": learn.pending()}, "journal": journal.enabled(),
            "backups": me.backups()[:12]}


@router.get("/api/admin/me")
async def admin_me():
    """The Brain page: every star (Me entries, projects, AI skills, conversations, reminders / tasks / commands)."""
    return await _me_state()


@router.post("/api/admin/me/scan")
async def admin_me_scan():
    await asyncio.to_thread(me.scan, True)
    if github_account.connected():                      # the repo list in sanad/data/me/github.md
        await asyncio.to_thread(github_account.refresh)
    return await _me_state()


@router.post("/api/admin/me/entry")
async def admin_me_entry(request: Request):
    """{kind, title, text} adds a fact; with {id, ...} it edits that one."""
    body = await json_body(request)
    check_fields(body, id=str, kind=str, title=str, text=str)
    if body.get("id"):
        e = await asyncio.to_thread(me.edit, body["id"], body.get("text"), body.get("title"), body.get("kind"))
        if not e:
            return JSONResponse({"ok": False, "text": "That entry is gone, or the text is empty."}, status_code=400)
    else:
        text = str(body.get("text") or "").strip()
        if not text:
            return JSONResponse({"ok": False, "text": "Write something first."}, status_code=400)
        kind = me.kind_of(body.get("kind"))
        e, _how = await asyncio.to_thread(me.remember, text if kind == "skill" else me.third_person(text),
                                          kind, str(body.get("title") or ""))
    _warm_claude()
    return {"ok": True, "entry": e, **(await _me_state())}


@router.delete("/api/admin/me/entry/{eid}")
async def admin_me_forget(eid: str):
    gone = await asyncio.to_thread(me.delete, eid)
    if not gone:
        return JSONResponse({"ok": False, "text": "That entry is already gone."}, status_code=404)
    _warm_claude()
    return {"ok": True, "text": "Forgotten.", **(await _me_state())}


@router.post("/api/admin/me/restore")
async def admin_me_restore(request: Request):
    body = await json_body(request)
    check_fields(body, name=str)
    name = body.get("name", "")
    if name:
        check_upload_name(name)
    text = await asyncio.to_thread(me.restore, name)
    await S.ui.event("memory", text)
    _warm_claude()
    return {"ok": text.startswith("Restored"), "text": text, **(await _me_state())}


@router.get("/api/admin/me/file")
async def admin_me_file(path: str = ""):
    """A project's Folder structure.md / README or a skill's SKILL.md from the last scan (no other file)."""
    f = me.readable(path)
    if not f:
        return JSONResponse({"ok": False, "text": "Only files from the Brain's scan can be read."}, status_code=403)
    text = await asyncio.to_thread(lambda: f.read_text(encoding="utf-8", errors="replace")[:200_000])
    return {"ok": True, "path": str(f), "text": text}


@router.post("/api/admin/me/open")
async def admin_me_open(request: Request):
    """{path, how: folder | code}: a project, skill or the Me folder in Explorer or VS Code (from the scan only)."""
    body = await json_body(request)
    check_fields(body, path=str, how=str)
    p = me.openable(body.get("path", "")) or me.readable(body.get("path", ""))
    if not p:
        return JSONResponse({"ok": False, "text": "Only folders from the Brain's scan can be opened."}, status_code=403)
    if body.get("how") == "code":
        text = await asyncio.to_thread(actions.open_in_code, str(p))
    else:
        text = await asyncio.to_thread(actions.reveal_path if p.is_file() else actions.open_path, str(p))
    return {"ok": True, "text": text}


def _profile_refusal(request):
    """Sanad's MCP bridge (agent_bridge.py) on this PC only: forwarded headers never grant access."""
    if not S.LoopbackOnly.allowed(request.scope):
        return PlainTextResponse('Local PC only', status_code=403, headers={'Cache-Control': 'no-store'})
    return None


@router.get('/api/brain/profile')
async def brain_profile(request: Request):
    refused = _profile_refusal(request)
    if refused is not None:
        return refused
    me.ensure()
    text = await asyncio.to_thread(lambda: me.main_file().read_text(encoding="utf-8"))
    return PlainTextResponse(text, headers={'Cache-Control': 'no-store'})


@router.get('/api/brain/search')
async def brain_search(request: Request, q: str = ''):
    refused = _profile_refusal(request)
    if refused is not None:
        return refused
    text = await asyncio.to_thread(me.search, q[:500])
    return PlainTextResponse(text, headers={'Cache-Control': 'no-store'})


@router.get('/api/admin/aiskills')
async def admin_aiskills():
    return {'skills': await asyncio.to_thread(aiskills.scan), 'targets': aiskills.targets()}


@router.get('/api/admin/aiskills/{sid}')
async def admin_aiskill(sid: str):
    try:
        return await asyncio.to_thread(aiskills.read, sid)
    except (ValueError, OSError):
        return JSONResponse({'ok': False, 'text': 'This AI skill could not be read.'}, status_code=404)


@router.post('/api/admin/aiskills/{sid}/install')
async def admin_install_aiskill(sid: str, request: Request):
    body = await json_body(request, None)
    if (not isinstance(body, dict) or not isinstance(body.get('target'), str)
            or not isinstance(body.get('overwrite', False), bool)):
        return JSONResponse({'ok': False, 'text': 'Choose a target and an optional overwrite boolean.'}, status_code=400)
    result = await asyncio.to_thread(aiskills.install, sid, body['target'], body.get('overwrite', False))
    if result['ok']:
        await asyncio.to_thread(me.scan, True)       # the galaxy shows the new copy at once
        result['skills'] = await asyncio.to_thread(aiskills.scan)
    return result


@router.delete('/api/admin/aiskills/{sid}/library')
async def admin_unlibrary_aiskill(sid: str):
    """Take one skill out of the skills library (backed up; AIs lose the copies Sanad placed)."""
    result = await asyncio.to_thread(aiskills.remove, sid)
    if result['ok']:
        await asyncio.to_thread(me.scan, True)
    return result if result['ok'] else JSONResponse(result, status_code=400)


@router.get('/api/admin/skill-library')
async def admin_skill_library():
    return await asyncio.to_thread(aiskills.library)


@router.post('/api/admin/skill-library')
async def admin_skill_library_do(request: Request):
    """{do: collect | sync | connect | disconnect | create | favorite | sort | unsort, target?, name?, description?,
    text?, on?}: the Your skills card. favorite: name + on (star / unstar); sort: your local model sorts the skills
    (Bionic only, ~10-30 s); unsort: back to the built-in sort."""
    body = await json_body(request, None)
    if not isinstance(body, dict) or not all(isinstance(body.get(k, ''), str)
                                             for k in ('do', 'target', 'name', 'description', 'text'))             or not isinstance(body.get('on', True), bool):
        return JSONResponse({'ok': False, 'text': 'Send do and text fields only.'}, status_code=400)
    do = body.get('do', '')
    if do == 'collect':
        result = await asyncio.to_thread(aiskills.collect)
    elif do == 'sync':
        r = await asyncio.to_thread(aiskills.sync)
        result = {'ok': True, 'text': ('Updated.' + aiskills._sync_note(r)) if r['ais']
                  else 'No AI uses your library yet: switch one on first.'}
    elif do in ('connect', 'disconnect'):
        result = await asyncio.to_thread(getattr(aiskills, do), body.get('target', ''))
    elif do == 'create' and not body.get('description', '').strip():
        return JSONResponse({'ok': False, 'text': 'Say when an AI should use this skill (a short description).'},
                            status_code=400)
    elif do == 'create':
        result = await asyncio.to_thread(aiskills.create, body.get('name', ''), body.get('description', ''),
                                         body.get('text', ''))
    elif do in ('favorite', 'sort', 'unsort'):          # only the order changes: no rescan
        result = (await asyncio.to_thread(aiskills.favorite, body.get('name', ''), body.get('on', True))
                  if do == 'favorite' else await S.brain.sort_skills() if do == 'sort'
                  else await asyncio.to_thread(aiskills.clear_ai))
        if not result['ok']:
            return JSONResponse(result, status_code=400 if do == 'favorite' else 503)
        result['library'] = await asyncio.to_thread(aiskills.library)
        return result
    else:
        return JSONResponse({'ok': False, 'text': 'Unknown library action.'}, status_code=400)
    if not result['ok']:
        return JSONResponse(result, status_code=400)
    await asyncio.to_thread(me.scan, True)       # the galaxy, skills.md and the MCP listing show it at once
    result['library'] = await asyncio.to_thread(aiskills.library)
    return result


@router.get('/api/brain/skills')
async def brain_skills(request: Request):
    refused = _profile_refusal(request)
    if refused is not None:
        return refused
    text = await asyncio.to_thread(aiskills.listing)
    return PlainTextResponse(text, headers={'Cache-Control': 'no-store'})


@router.get('/api/brain/skill')
async def brain_skill(request: Request, name: str = ''):
    refused = _profile_refusal(request)
    if refused is not None:
        return refused
    try:
        result = await asyncio.to_thread(aiskills.read, name)
    except (ValueError, OSError):
        return PlainTextResponse('This AI skill could not be read.', status_code=404,
                                 headers={'Cache-Control': 'no-store'})
    text = result['text'] + '\n\nOther files (up to 200):\n' + '\n'.join(
        '- ' + f['path'] + f" ({f['bytes']} bytes)" for f in result['files'])
    return PlainTextResponse(text, headers={'Cache-Control': 'no-store'})


@router.get("/api/admin/ai")
async def admin_ai_check():
    """Check for AI: every AI tool on this PC, its sign-in and whether it's in Usage / AI Sessions (aidetect.py)."""
    q = S.settings["quota"]
    return {"rows": await S.ui.ai_check(), "auto": bool(q.get("auto", True)), "usage_on": bool(q.get("enabled"))}


@router.post("/api/admin/ai/usage")
async def admin_ai_usage(request: Request):
    body = await json_body(request)
    return {"text": await S.ui.ai_usage(str(body.get("id") or ""), bool(body.get("on", True)))}


@router.post("/api/admin/agents/{agent}/{feature}")
async def admin_connect_agent(agent: str, feature: str):
    if feature == "hooks" and agent in aisync.LINKED:   # Claude Code / Codex: AI Sessions follows Usage's list
        return {"text": await S.ui.ai_usage(agent, True)}
    try:
        return {"text": await asyncio.to_thread(agent_registry.connect, agent, feature)}
    except ValueError as exc:
        return JSONResponse({"text": str(exc)}, status_code=400)
    except (OSError, subprocess.SubprocessError):
        return JSONResponse({"text": "The agent configuration could not be updated. Check permissions and retry."}, status_code=400)


@router.get("/api/admin/providers")
async def admin_providers():
    return {"providers": providers.listed()}


@router.post("/api/admin/providers/{cmd}")
async def admin_provider(cmd: str, request: Request):
    body = await json_body(request)
    check_fields(body, id=str, label=str, name=str, base_url=str, model=str, key=str, api_key=str)
    try:
        if cmd == "save":
            return {"provider": providers.save(body)}
        pid = body.get("id")
        providers.read(pid)
        if cmd == "test":
            import httpx
            import httpssl
            async with httpx.AsyncClient(verify=httpssl.SSL, timeout=20, follow_redirects=False) as client:
                return {"text": await providers.test(pid, client)}
        if cmd == "remove":
            providers.remove(pid)
            if "provider:" + pid in S.brain.chain or S.brain.engine == "provider:" + pid:
                S.settings["brain"]["chain"] = models.chain(S.settings["brain"])   # drops the removed one
                S.settings["brain"]["engine"] = S.settings["brain"]["chain"][0]
                S.save_settings(S.settings)
                await asyncio.to_thread(S.apply_brain, True)
            return {"ok": True}
        raise ValueError("Choose Save, Test or Remove.")
    except ValueError as exc:
        return JSONResponse({"text": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"text": "Could not save this change on the PC. Check folder permissions."}, status_code=500)


@router.get("/api/admin/brain/journal")
async def admin_brain_journal(q: str = ""):
    """The diary of conversations (journal.py): newest first, optionally only those matching words."""
    rows = await asyncio.to_thread(journal.recent, q[:200], 40)
    return {"rows": rows, "total": await asyncio.to_thread(journal.count), "on": journal.enabled()}


@router.delete("/api/admin/brain/journal")
async def admin_brain_journal_clear():
    text = await asyncio.to_thread(journal.clear)
    await S.ui.event("memory", text)
    return {"ok": True, "text": text, "rows": [], "total": 0, "on": journal.enabled()}


@router.get("/api/admin/learned")
async def admin_get_learned():
    """Facts Jarvis learned by himself that wait for Keep / Skip, and the learning mode (off | ask | auto)."""
    return {"mode": learn.mode(), "items": learn.pending()}


@router.get("/api/admin/approval-rules")
async def admin_get_rules():
    return {"rules": approvals_mod.load_rules()}


@router.put("/api/admin/approval-rules")
async def admin_save_rules(request: Request):
    """The whole list (delete = leave it out). New rules from /admin: {kind, value, project}."""
    items = await json_body(request, None)
    if not isinstance(items, list):
        return JSONResponse({"ok": False, "text": "Expected a list"}, status_code=400)
    for r in items:
        if not isinstance(r, dict):
            raise BadRequest("Each approval rule must be an object.")
        check_fields(r, id=str, kind=str, value=str, project=str, label=str, uses=int,
                       created=(float, int), last=(float, int))
        if not r.get("label"):                    # (a rule without a known kind / a value is dropped by save_rules)
            v, proj = str(r.get("value") or ""), str(r.get("project") or "")
            where = f" in {proj}" if proj else " in any project"
            r["label"] = {"command": f"“{v}” commands{where}", "edit": f"Edit files in {v}", "read": f"Read files in {v}",
                          "fetch": f"Fetch pages from {v}", "tool": f"{v}{where}"}.get(r.get("kind"), v)
    try:
        rules = await asyncio.to_thread(approvals_mod.save_rules, items)
    except (TypeError, ValueError) as e:
        log.info("approval rules not saved: %r", e)
        return JSONResponse({"ok": False, "text": "A rule has a value of the wrong type."}, status_code=400)
    return {"ok": True, "rules": rules}


@router.get("/api/admin/models")
async def admin_models():
    return {"models": await S.brain.local_models(), "selected": S.settings["brain"].get("local_model") or "",
            "bionic": await S.brain.lm_up()}


@router.get("/api/admin/apps")
async def admin_apps():
    """What Jarvis knows: installed apps, the Whisper prompt, websites it falls back to."""
    hidden = {h.lower() for h in S.settings["jarvis"].get("hidden") or []}
    all_names = await asyncio.to_thread(lambda: sorted({actions.friendly(actions.real_name(n))
                                                         for n in actions.start_apps()}, key=str.lower))
    known = set(S.brain.apps)
    return {
        "apps": [{"name": n, "known": n in known, "hidden": n.lower() in hidden} for n in all_names],
        "whisper": S.voice.prompt_info(),
        "web_apps": sorted(actions.WEB_APPS),
    }


@router.post("/api/admin/apps/rescan")
async def admin_apps_rescan():
    await asyncio.to_thread(actions.start_apps, True)
    r = await asyncio.to_thread(S.apply_vocab)
    return {"ok": True, "text": f"Found {r['apps']} apps.", **r}


@router.get("/api/admin/apps/match")
async def admin_apps_match(q: str):
    """What saying "<q>" would do, without running anything."""
    said = fix_heard(S.apply_corrections(q))
    typing, first, lang = dictation_request_lang(said)
    if typing:
        first = format_dictation(first)
        return {"q": said, "kind": "app", "text": "Starts typing mode" + (" in Arabic" if lang == "ar" else "")
                + ": everything you say is typed until you say “stop”" + (f" (first types “{first}”)" if first else "")}
    if night_mod.Night.handle_phrase(said):
        return {"q": said, "kind": "app", "text": "Night mode " + ("off" if night_mod.GOOD_MORNING.match(said) else "on")}
    b = S.button_for_phrase(said)
    if b:
        return {"q": said, "kind": "button", "text": f"Runs the button “{b['label']}”"}
    t = S.norm_phrase(said)
    answer = prayer_answer(t)
    if answer:
        return {"q": said, "kind": "app", "text": f"Prayer times, instant: “{answer}”"}
    if S.BUILTIN.search(t):
        return {"q": said, "kind": "app", "text": "Built-in command: runs instantly, no AI needed"}
    keys = next((k for p, k in brain_mod.KEY_INTENTS if re.fullmatch(p, t)), None)
    if keys:
        return {"q": said, "kind": "app", "text": f"Presses {keys} instantly, no AI needed"}
    m = re.match(r"^(?:open|launch|start|run)(?: the| my)?\s+(.+)$", t)
    if not m:   # like brain.py: apps open instantly only after "open/launch/start/run"
        return {"q": said, "kind": "none", "text": "No app or button matches; the AI will decide what to do"}
    t = re.sub(r"\s+(?:web|website|site|app|application|program)$", "", m.group(1).strip())
    hit = await asyncio.to_thread(actions.find_app, t)
    if hit:
        return {"q": said, "kind": "app", "text": f"Opens {actions.friendly(actions.real_name(hit[0]))}"}
    if t in actions.WEB_APPS:
        return {"q": said, "kind": "web", "text": f"Not installed: opens {actions.WEB_APPS[t]}"}
    return {"q": said, "kind": "none", "text": "No app or button matches; the AI will decide what to do"}


@router.get("/api/admin/status")
async def admin_status():
    """Everything the overview needs, in one call."""
    pipe = cam.pipe
    serial = os.environ.get("ANDROID_SERIAL", "")
    upcoming = prayer.upcoming(n=1)
    loaded, ts_ip = await asyncio.gather(S.brain.loaded_state(), asyncio.to_thread(routes_share.tailscale_ip))
    return {
        "uptime_s": int(time.time() - S.START_TS),
        "phone_linked": S.ui.phone_linked,
        "phone_transport": ("wifi" if ":" in serial else "usb") if S.ui.phone_linked else None,
        "pages": len(S.ui.clients),
        "pocket_last_seen": routes_share.pocket_last_seen,
        "pocket_version": routes_share.pocket_version,
        "tailscale_up": bool(ts_ip),
        "next_prayer": {"name": prayer.spoken(upcoming[0][0]), "at": int(upcoming[0][1].timestamp() * 1000)} if upcoming else None,
        "admins": len(S.ui.admins),
        "voice": {"state": S.voice.state, "enabled": S.voice.enabled},
        "brain": {**loaded, "engine": S.brain.engine, "local_model": S.brain.local_model,
                  "claude_model": S.brain.claude.model,
                  "claude_alive": S.brain.claude._alive(),
                  # never the key itself: only whether there is one, and which models wait out a rate limit
                  "engine_name": S.brain.engine_label(), "groq_model": S.brain.groq_model, "groq_ready": groq.ready(),
                  "groq_models": [{"id": m, "name": groq.name(m), "busy_s": round(groq.busy_for(m))}
                                  for m in groq.MODELS]},
        "webcam": {"on": cam.on, "status": cam.status, "frames": pipe.frames if pipe else 0},
        "pending": list(S.ui.pending),
        "mic": {"quiet_s": round(time.time() - S.voice.last_audio, 1) if S.voice.last_audio else None,
                "source": S.mic_source(), "pc": S.pc_mic.status()},
        "night": S.night.status(),
        "timers": S.ui.timers_list(),
        "reminders": reminders.panel_list(),
        "approvals": S.approvals.snapshot(),
        "quota": S.quota.snapshot(),
        "media": S.now_playing.state,
        "onair": S.onair_state,
        "pcaudio": {"on": S.pc_audio.on, "device": S.pc_audio.device, "listeners": len(S.pc_audio.clients)},
        **S.agents.snapshot(),
        "history": list(S.ui.history),
    }


@router.websocket("/ws/admin")
async def ws_admin(ws: WebSocket):
    await ws.accept()
    S.ui.admins.add(ws)
    try:
        await ws.send_json(S.ui.screen_look_msg())
        await ws.send_json({"type": "talking", "ms": max(0, int((S.ui._speech_until - time.time()) * 1000))})
        while True:                                   # keepalives only (server.TextFramesOnly drops everything but "ping")
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        S.ui.admins.discard(ws)


@router.get("/api/admin/logs")
async def admin_logs(n: int = 400):
    path = LOG_DIR / "hub.log"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        lines = []
    return {"lines": lines[-max(10, min(n, 3000)):]}


@router.get("/api/admin/phone")
async def admin_phone(fresh: int = 0):
    info = await asyncio.to_thread(phone.info, 0 if fresh else 4)
    if isinstance(info, dict):
        info = dict(info, desk=adb_link.desk(), others=other_phones())
    return info


def other_phones() -> list[dict]:
    """Phones on USB that aren't Sanad's (the user's S22 plugged in to do something else): left alone."""
    known = device.saved().get("known") or {}
    return [{"serial": s, "name": (known.get(s) or {}).get("name") or "Another phone"} for s in adb_link.others()]


@router.post("/api/admin/phone/desk")
async def admin_phone_desk(request: Request):
    """Use this phone as Sanad's desk phone (the panel, Drive storage, the webcam...). The old one is then left alone."""
    body = await json_body(request)
    check_fields(body, serial=str)
    serial = body.get("serial", "")
    if not serial or serial not in adb_link.others():
        return JSONResponse({"ok": False, "text": "That phone isn't plugged in."}, status_code=409)
    await asyncio.to_thread(device.set_desk, serial)
    await S.ui.event("phone", f"Sanad's phone is now {serial[-4:]}; the other phone is left alone.")
    return {"ok": True}


@router.get("/api/admin/phone/screenshot")
async def admin_phone_screenshot():
    try:
        png = await asyncio.to_thread(phone.screenshot)
    except Exception as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=503)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/api/admin/timers/cancel")
async def admin_timers_cancel():
    return {"ok": True, "text": await S.ui.cancel_timers()}


@router.post("/api/admin/reminders/{rid}/delete")
async def admin_reminder_delete(rid: int):
    gone = await asyncio.to_thread(reminders.remove, rid)
    if gone:
        await S.ui.reminders_changed()
    return {"ok": bool(gone)}


@router.post("/api/admin/phone/{cmd}")
async def admin_phone_cmd(cmd: str):
    if not S.ui.phone_linked and cmd != "reload":
        return JSONResponse({"ok": False, "text": "Phone is not connected"}, status_code=409)
    if cmd == "open":
        spawn(asyncio.to_thread(kiosk.setup_and_open), "kiosk setup")
        text = "Opening Sanad on the phone (takes ~10 s)."
    elif cmd == "reload":
        await S.ui.send_all({"type": "reload"})
        text = f"Reloading {len(S.ui.clients)} page(s)." if S.ui.clients else "No phone page is connected."
        if S.ui.phone_linked:                 # a reload leaves fullscreen; the kiosk taps it back
            def refullscreen():
                time.sleep(4)
                kiosk.setup_and_open()
            spawn(asyncio.to_thread(refullscreen), "refullscreen")
    elif cmd in ("wake", "sleep"):
        await asyncio.to_thread(phone.screen, cmd == "wake")
        text = "Screen on." if cmd == "wake" else "Screen off."
    else:
        return JSONResponse({"ok": False, "text": f"Unknown command {cmd}"}, status_code=400)
    await S.ui.event("phone", text)
    return {"ok": True, "text": text}


def _png(rgb) -> bytes:
    """Tiny PNG encoder (no Pillow in this venv)."""
    import numpy as np
    h, w, _ = rgb.shape
    raw = np.concatenate([np.zeros((h, 1), np.uint8), rgb.reshape(h, w * 3)], axis=1).tobytes()

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 3)) + chunk(b"IEND", b""))


@router.get("/api/admin/webcam/snapshot")
async def admin_webcam_snapshot():
    frame = cam.pipe.latest if cam.pipe else None
    if frame is None:
        return JSONResponse({"ok": False, "text": "No frame yet"}, status_code=404)
    step = max(1, frame.shape[1] // 640)
    png = await asyncio.to_thread(_png, frame[::step, ::step].copy())
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/api/admin/brain/{cmd}")
async def admin_brain(cmd: str):
    if cmd == "warm":           # typing in the Jarvis chat box: load the model now, like the wake word does
        spawn(S.brain.preload())       # quick when it's loaded already (the page asks <= 1/min)
        return {"ok": True}
    if cmd == "unload":
        ok = await S.brain.unload(only_ours=False)
        text = f"{S.brain.local_name()} unloaded. It loads again (a few seconds) on the next question." if ok else "Nothing was loaded."
    elif cmd == "load":
        if not await S.brain.preload_gemma():
            return JSONResponse({"ok": False, "text": "Couldn't load the local model. Check Bionic and try again."},
                                status_code=503)
        text = f"{S.brain.local_name()} loaded."
    else:
        return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)
    await S.ui.event("brain", text)
    return {"ok": True, "text": text, "brain": await S.brain.loaded_state()}


@router.post("/api/admin/restart")
async def admin_restart():
    """Start a fresh hub (it waits for the port) and exit this one."""
    hub_dir = APP_DIR / "hub"
    exe = hub_dir / ".venv" / "Scripts" / "Sanad.exe"        # make_exe.py: one process named Sanad
    if not exe.exists():
        exe = hub_dir / ".venv" / "Scripts" / "pythonw.exe"
    if not exe.exists():
        exe = sys.executable
    flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen([str(exe), str(hub_dir / "main.py"), "--wait-port"], cwd=hub_dir,  # noqa: ASYNC220 (starts the new hub and returns)
                         creationflags=flags | 0x01000000)          # + CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        subprocess.Popen([str(exe), str(hub_dir / "main.py"), "--wait-port"], cwd=hub_dir, creationflags=flags)  # noqa: ASYNC220 (same)
    log.info("restart requested from /admin")
    asyncio.get_running_loop().call_later(0.7, os._exit, 0)
    return {"ok": True, "text": "Restarting the hub…"}


# --------------------------------------------- /admin -> Brain -> GitHub: your account (github_account.py, 2026-12-09)
@router.get("/api/admin/github-account")
async def admin_github_account():
    """Connected? As whom? Asks GitHub again when the last check is old. Never the token."""
    return await asyncio.to_thread(github_account.status)


@router.post("/api/admin/github-account")
async def admin_github_account_connect(request: Request):
    """{token}: checked with GitHub, then saved encrypted. {check: true}: ask GitHub again now."""
    body = await json_body(request)
    check_fields(body, token=str, check=bool)
    if body.get("check"):
        await asyncio.to_thread(github_account.check)
        return await asyncio.to_thread(github_account.refresh)
    try:
        r = await asyncio.to_thread(github_account.connect, body.get("token", ""))
    except (ValueError, github_account.GitHubError) as e:     # messages never contain the token
        return JSONResponse({"ok": False, "text": str(e), **github_account.status(live=False)}, status_code=400)
    await S.ui.event("github", r["text"])
    _warm_claude()
    return {"ok": True, **r}


@router.delete("/api/admin/github-account")
async def admin_github_account_disconnect():
    try:
        r = await asyncio.to_thread(github_account.disconnect)
    except github_account.GitHubError as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=500)
    await S.ui.event("github", r["text"])
    _warm_claude()
    return {"ok": True, **r}


# ------------------------------------------------------------------ /admin -> PC -> System -> GitHub (github_sync.py)
@router.get("/api/admin/github")
async def admin_github():
    return await asyncio.to_thread(github_sync.status)


@router.post("/api/admin/github/{cmd}")
async def admin_github_cmd(cmd: str, request: Request):
    """upload {save: bool, message} | update. JSON only: a plain form from another page can't send it."""
    if "application/json" not in request.headers.get("content-type", ""):
        return JSONResponse({"ok": False, "text": "Bad request."}, status_code=400)
    body = await json_body(request, empty={})
    check_fields(body, save=bool, message=str)
    if cmd == "upload":
        r = await asyncio.to_thread(github_sync.upload, body.get("save", True) is not False, str(body.get("message") or ""))
    elif cmd == "update":
        r = await asyncio.to_thread(github_sync.update)
    else:
        return JSONResponse({"ok": False, "text": "Unknown command."}, status_code=404)
    await S.ui.event("github", r["text"])
    if r.get("restart"):
        await admin_restart()
    return r


@router.get("/api/admin/mic-level")
async def admin_mic_level():
    """Live level of what Jarvis hears (polled ~4 times a second while the Microphone card is on screen)."""
    fresh = bool(S.voice.last_audio) and time.time() - S.voice.last_audio < 1.5
    return {"source": S.mic_source(), "level": S.voice.level if fresh else 0, "live": fresh,
            "pc": S.pc_mic.status()}


# ---------------------------------------------------------------- Setup (setup_guide.py) + updates (updates.py)
async def setup_facts() -> dict:
    """What this PC has, for the Setup checklist. Reads only (no side effects)."""
    from net import firewall, ports
    from pc import remote_view
    from routes import routes_share
    import setup_guide
    import shutil
    from config import ADB

    def devices():
        try:
            return adb_link._devices() if ADB.exists() else []
        except Exception:
            return []
    devs, ts_ip, lan, lm, fw = await asyncio.gather(asyncio.to_thread(devices), asyncio.to_thread(routes_share.tailscale_ip),
                                                    asyncio.to_thread(ports.lan_ip), S.brain.lm_up(),
                                                    asyncio.to_thread(firewall.status))
    mic = S.pc_mic.status()
    return {"adb": ADB.exists(), "devices": devs, "phone_linked": bool(S.ui.phone_linked), "panels": len(S.ui.clients),
            "custom_brain": bool(providers.listed()), "local_brain": lm or brain_mod.BIONIC_EXE.exists(), "groq_ready": groq.ready(),
            "gemini_ready": gemini_live.ready(),
            "github_ready": github_account.connected(),
            "claude_cli": bool(shutil.which("claude")), "mic_source": S.mic_source(),
            "pc_mic_ok": bool(mic.get("on")) and not mic.get("error"),
            "missing_voices": setup_guide.missing_voices(), "ffmpeg": bool(setup_guide.ffmpeg_path()),
            "autostart": setup_guide.autostart_on(), "hooks": setup_guide.hooks_on(), "obs": setup_guide.obs_installed(),
            "pocket_seen": bool(routes_share.pocket_last_seen), "remote_password": remote_view.password_set(),
            "tailscale": bool(ts_ip), "tailscale_ip": ts_ip or "", "lan_ip": lan or "",
            "firewall": fw["state"], "public_lan": fw["public_lan"], "remote_devices": len(remote_view.devices()),
            "pocket_url": f"http://{lan}:{PORT}/pocket.apk" if lan else "",
            "pocket_links": ([{"label": "At home (Wi-Fi)", "url": f"http://{lan}:{PORT}/pocket"}] if lan else [])
            + ([{"label": "From anywhere (Tailscale)", "url": f"http://{ts_ip}:{PORT}/pocket"}] if ts_ip else []),
            "pocket_apk": routes_share.POCKET_APK.is_file()}


async def setup_items() -> list[dict]:
    import setup_guide
    return setup_guide.steps(await setup_facts(), S.settings)


@router.get("/api/admin/setup")
async def admin_setup():
    import setup_guide
    import updates
    items = await setup_items()
    return {"steps": items, **setup_guide.summary(items), "done": bool((S.settings.get("setup") or {}).get("done")),
            "mode_chosen": (S.settings.get("setup") or {}).get("mode") in setup_guide.MODES,
            "jobs": dict(setup_guide.jobs), "update": updates.info()}


@router.post("/api/admin/setup/{do}")
async def admin_setup_do(do: str, request: Request):
    import setup_guide
    body = await json_body(request, empty={})          # most steps are posted with no data
    check_fields(body, key=str, id=str)
    if do in ("skip", "unskip") and not body.get("id", "").strip():
        raise BadRequest("Choose a setup step.")
    if do == "open_panel":
        return await admin_phone_cmd("open")
    try:
        if do == "hooks":                       # every signed-in Claude Code profile + Codex, in Usage and AI Sessions
            rows = [r for r in await asyncio.to_thread(aidetect.scan, 0) if aisync.linked(r) and r["signed_in"]]
            text = (await S.ui.ai_follow(rows, True) if rows
                    else "No signed-in Claude Code or Codex on this PC yet: sign in, then try again.")
        else:
            text = await setup_guide.act(do, body, S.settings, S.save_settings)
    except ValueError as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    if do in ("prayer_ok", "skip", "unskip", "finish", "mode"):
        await S.ui.push_settings()
    if do == "groq_key":
        await S.ui.event("brain", "Groq key saved")
    return {"ok": True, "text": text}


@router.get("/api/admin/update")
async def admin_update(check: int = 0):
    import updates
    return await asyncio.to_thread(updates.check) if check else updates.info()


@router.post("/api/admin/update/install")
async def admin_update_install():
    import updates
    text = await asyncio.to_thread(updates.install)
    await S.ui.event("update", text)
    return {"ok": True, "text": text}
