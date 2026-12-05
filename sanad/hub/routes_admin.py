"""/admin page endpoints: config, buttons, settings, GIFs, prayer/adhan, voices, commands, memory, apps, status, logs, phone, webcam snapshot, brain, restart.
Split out of main.py (2026-11-22). Core state lives in server.py, reached as S.<name>."""
import actions
import asyncio
import brain as brain_mod
import commands as commands_mod
import deck
import github_sync
import agent_registry
import providers
import groq
import adb_link
import device
import json
import kiosk
import logging
import approvals as approvals_mod
import learn
import brainbox
import brainvec
import journal
import connections
import memory as memory_mod
import night as night_mod
import os
import pcmic
import phone
import pcstats
import prayer
import reminders
import screen
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tts
import workspace
import zlib
from brain import fix_heard, prayer_answer
from config import APP_DIR, BUTTONS_FILE, GIF_DIR, LOG_DIR, PORT, WEB_DIR
from datetime import datetime
from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path
from phrases import dictation_request_lang
from webcam import cam

import server as S
import routes_phone
import routes_share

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
    return {**d, "disks": d["disks"] + await asyncio.to_thread(pcstats.phone_disks)}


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
    try:
        clean = deck.clean(await request.json(), ADMIN_ACTIONS)     # folders, steps, states, long press (deck.py)
    except deck.BadButtons as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    BUTTONS_FILE.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    await S.ui.send_all({"type": "buttons"})
    log.info("buttons saved (%d, %d with folders)", len(clean), sum(1 for _ in deck.walk(clean)))
    await asyncio.to_thread(S.apply_vocab)
    return {"ok": True, "buttons": clean}


@router.put("/api/admin/settings")
async def admin_save_settings(request: Request):
    patch = await request.json()
    if "router" in patch:
        return JSONResponse({"text": "Use Network → Save address to change routers."}, status_code=400)
    engine = (patch.get("brain") or {}).get("engine", "")
    if engine.startswith("provider:") and all(row["id"] != engine[9:] for row in providers.listed()):
        return JSONResponse({"text": "Choose an existing provider."}, status_code=400)
    if (patch.get("screensaver") or {}).get("motion", "drift") not in ("drift", "bounce"):
        return JSONResponse({"text": "Choose Drift or Bounce."}, status_code=400)
    webcam_changed = "webcam" in patch and patch["webcam"] != S.settings["webcam"]
    for k, v in patch.items():
        if k not in S.DEFAULT_SETTINGS:
            continue
        if isinstance(v, dict):
            S.settings[k].update(v)
        else:
            S.settings[k] = v
    S.save_settings(S.settings)
    if "prayer" in patch:
        S.apply_prayer()
    await S.ui.push_settings()
    if "brain" in patch and "local_model" in patch["brain"]:
        S.brain.local_model = S.settings["brain"].get("local_model") or ""
        S.brain.model = None
    if "brain" in patch and ({"engine", "claude_model", "groq_model"} & set(patch["brain"])):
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
    if "tts" in patch:
        asyncio.create_task(asyncio.to_thread(tts.warm))   # load the new engine before the next sentence
    if "quota" in patch:
        S.quota.enabled = bool(S.settings["quota"].get("enabled"))
        if not S.quota.enabled:
            S.quota.data.clear()
        S.quota._next.clear()                       # read right away when switched on
        await S.on_quota()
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
    idle = bool((await request.json()).get("idle"))
    asyncio.create_task(S.ui.phone_idle(idle))
    return {"ok": True}


@router.post("/api/night/{onoff}")
async def night_toggle(onoff: str):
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
    target = _saver_upload_target(name)
    if target is None:
        return JSONResponse({"ok": False, "text": "Only GIF / WebP / PNG / JPG or a video (MP4, WebM, MOV...)"},
                            status_code=400)
    filename, ext = target
    video = ext in routes_phone.VIDEO_EXT
    limit = 1_000_000_000 if video else 25_000_000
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
    except OSError:
        log.exception("screensaver upload could not be saved: %s", filename)
        return JSONResponse({"ok": False, "text": "Couldn't save this file."}, status_code=500)
    if video:
        log.info("screensaver video added: %s (%.1f MB -> %.1f MB)", filename, size / 1e6, saved_size / 1e6)
    await S.ui.push_settings()
    return {"ok": True, "gifs": routes_phone.list_gifs(), "name": filename}


@router.delete("/api/admin/gifs/{name}")
async def admin_delete_gif(name: str):
    p = GIF_DIR / name
    if p.parent == GIF_DIR and p.exists():
        p.unlink()
    await S.ui.push_settings()
    return {"ok": True, "gifs": routes_phone.list_gifs()}


# ---------------------------------------------------------------- prayer times + adhan
@router.get("/adhan/{name}")
async def adhan_file(name: str):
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
    stem = re.sub(r"[^\w.-]", "_", name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])[:80]
    if not stem.lower().endswith(S.AUDIO_EXT):
        return JSONResponse({"ok": False, "text": "Audio only (MP3, M4A, OGG, WAV...)"}, status_code=400)
    data = await request.body()
    if len(data) > 30_000_000:
        return JSONResponse({"ok": False, "text": "File too big (max 30 MB)"}, status_code=400)
    (S.ADHAN_DIR / stem).write_bytes(data)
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
    text = str((await request.json()).get("text", "")).strip()[:300]
    if text:
        await S.ui.say(text)
    return {"ok": True}


@router.post("/api/admin/toast")
async def admin_toast(request: Request):
    """Show a message on the phone screen."""
    text = str((await request.json()).get("text", "")).strip()[:200]
    if text:
        await S.ui.toast(text)
    return {"ok": True}


@router.post("/api/admin/run")
async def admin_run(request: Request):
    """Run one action with its arguments right now (button test from /admin, nothing is saved)."""
    b = await request.json()
    which = b.get("run")                                # "hold" / "on": try the long-press / tap-while-on action
    if which in ("hold", "on_action") and isinstance(b.get(which), dict):
        b = {**b, **b[which]}
    action, args = b.get("action"), b.get("args") or {}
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


@router.get("/api/admin/commands")
async def admin_get_commands():
    return {"commands": commands_mod.load(), "examples": commands_mod.EXAMPLES,
            "buttons": [{"id": b["id"], "label": b.get("label") or b["id"]} for b in deck.walk(routes_phone.load_buttons())
                        if b.get("action") != "folder"]}


def _bad_step(items: list) -> str | None:
    for c in items:
        for st in (c or {}).get("steps") or []:
            if st.get("action") not in ADMIN_ACTIONS and st.get("action") not in commands_mod.HUB_STEPS:
                return str(st.get("action"))
    return None


@router.put("/api/admin/commands")
async def admin_save_commands(request: Request):
    items = await request.json()
    if not isinstance(items, list):
        return JSONResponse({"ok": False, "text": "Expected a list"}, status_code=400)
    bad = _bad_step(items)
    if bad:
        return JSONResponse({"ok": False, "text": f"Step not allowed: {bad}"}, status_code=400)
    saved = await asyncio.to_thread(commands_mod.save, items)
    log.info("commands saved (%d)", len(saved))
    if S.brain.engine == "claude":          # its system prompt lists the commands
        threading.Thread(target=S.brain.warm_claude, daemon=True).start()
    return {"ok": True, "commands": saved}


@router.post("/api/admin/commands/run")
async def admin_run_command(request: Request):
    """Run a command now (saved one by id, or the unsaved one being edited)."""
    b = await request.json()
    c = b.get("command") or next((c for c in commands_mod.load() if c["id"] == b.get("id")), None)
    if not c:
        return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=404)
    bad = _bad_step([c])
    if bad:
        return JSONResponse({"ok": False, "text": f"Step not allowed: {bad}"}, status_code=400)
    text = await routes_phone.run_command(c, str(b.get("words") or ""), "admin")
    if text:
        await S.ui.say(text)
    return {"ok": True, "text": text or "Done."}


@router.get("/api/admin/memory")
async def admin_get_memory():
    """The Brain: every entry, and its categories (built-in + the user's own: id, label, titled, prompt, help)."""
    return {"facts": memory_mod.load(), "kinds": memory_mod.categories()}


# ---------------------------------------------------------------- the Brain's recall test, backups, export / import
def _brain_tools() -> dict:
    return {"backups": memory_mod.backups()[:12], "semantic": brainvec.status()}


@router.post("/api/admin/agents/{agent}/{feature}")
async def admin_connect_agent(agent: str, feature: str):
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
    body = await request.json()
    try:
        if cmd == "save":
            return {"provider": providers.save(body)}
        pid = body.get("id")
        providers.read(pid)
        if cmd == "test":
            import httpx
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
                return {"text": await providers.test(pid, client)}
        if cmd == "remove":
            if S.brain.engine == "provider:" + pid:
                await S.ui.set_engine("gemma")
            providers.remove(pid)
            return {"ok": True}
        raise ValueError("Choose Save, Test or Remove.")
    except ValueError as exc:
        return JSONResponse({"text": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"text": "Could not save this change on the PC. Check folder permissions."}, status_code=500)


@router.get("/api/admin/brain/tools")
async def admin_brain_tools():
    return _brain_tools()


@router.get("/api/admin/brain/search")
async def admin_brain_search(q: str = ""):
    """What Jarvis would recall for this question (the same ranking that rides with every question): rows with
    why (words / meaning / both) and the exact hint text."""
    q = q.strip()[:300]
    facts = await asyncio.to_thread(memory_mod.load)
    if not q or not facts:
        return {"rows": [], "hint": "", **_brain_tools()}
    cats = {c["id"]: c for c in memory_mod.categories()}
    vec = await brainvec.scores(q, facts, {k: c["label"] for k, c in cats.items()}, timeout=4)
    rows = memory_mod.rank(q, facts, vec, loose=True)[:8]
    return {"rows": [{"id": f["id"], "kind": f["kind"], "label": cats.get(f["kind"], {}).get("label", f["kind"]),
                      "title": f["title"], "text": f["text"][:300], "score": round(s, 1), "why": why,
                      "meaning": round(vec[f["id"]], 3) if vec and f["id"] in vec else None}
                     for s, f, why in rows],
            "hint": memory_mod.relevant_hint(q, vec), **_brain_tools()}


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


@router.post("/api/admin/brain/backups")
async def admin_brain_backups(request: Request):
    """{do: "backup"} makes a copy now; {do: "restore", name} puts one back (the current Brain is copied first)."""
    body = await request.json()
    do = str((body or {}).get("do") or "")
    if do == "backup":
        name = await asyncio.to_thread(memory_mod.backup, "manual")
        text = "Backed up the Brain." if name else "Nothing new to back up: the newest copy is the same."
    elif do == "restore":
        text = await asyncio.to_thread(memory_mod.restore, str(body.get("name") or ""))
        await S.ui.event("memory", text)
        if S.brain.engine == "claude":
            threading.Thread(target=S.brain.warm_claude, daemon=True).start()
    else:
        return JSONResponse({"ok": False, "text": "do must be backup or restore"}, status_code=400)
    return {"ok": not text.startswith(("I can't", "I have no", "That backup")), "text": text,
            "facts": memory_mod.load(), "kinds": memory_mod.categories(), **_brain_tools()}


@router.get("/api/admin/brain/export")
async def admin_brain_export():
    """The whole Brain as one file (categories + entries) to keep or move to another PC."""
    data = {"sanad_brain": 1, "exported": time.strftime("%Y-%m-%d %H:%M"),
            "categories": [c for c in memory_mod.categories() if not c["builtin"]], "entries": memory_mod.load()}
    name = f"sanad-brain-{time.strftime('%Y%m%d')}.json"
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/admin/brain/import")
async def admin_brain_import(request: Request):
    """Merge an exported Brain into this one: same entries are updated, nothing here is deleted. Backed up first."""
    raw = await request.body()
    if len(raw) > 5_000_000:
        return JSONResponse({"ok": False, "text": "That file is too big for a Brain (5 MB at most)."}, status_code=413)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception:
        return JSONResponse({"ok": False, "text": "That isn't a Brain file (JSON)."}, status_code=400)
    added, updated, cats = await asyncio.to_thread(memory_mod.import_brain, data)
    if added is None:
        return JSONResponse({"ok": False, "text": "That file has no Brain entries in it."}, status_code=400)
    text = f"Imported: {added} new, {updated} updated" + (f", {cats} new categories" if cats else "") + "."
    await S.ui.event("memory", "Brain " + text.lower())
    if S.brain.engine == "claude":
        threading.Thread(target=S.brain.warm_claude, daemon=True).start()
    return {"ok": True, "text": text, "facts": memory_mod.load(), "kinds": memory_mod.categories(), **_brain_tools()}


# ---------------------------------------------------------------- the Box (brainbox.py): drops Jarvis files himself
def _box_state() -> dict:
    return {"items": brainbox.items(), "engine": brainbox.engine(), "busy": brainbox.busy()}


def _box_start(item_id: str) -> None:
    task = asyncio.create_task(S.brain.organize_box(item_id))
    _warming.add(task)
    task.add_done_callback(_warming.discard)


@router.get("/api/admin/brain-box")
async def admin_box():
    return _box_state()


@router.get("/api/admin/brain-box/{item_id}")
async def admin_box_item(item_id: str):
    d = await asyncio.to_thread(brainbox.details, item_id)
    return d if d else JSONResponse({"ok": False, "text": "Not in the Box"}, status_code=404)


@router.post("/api/admin/brain-box")
async def admin_box_add(request: Request):
    """{text, name?}: paste anything; Jarvis files it right away."""
    body = await request.json()
    if not isinstance(body, dict) or not str(body.get("text") or "").strip():
        return JSONResponse({"ok": False, "text": "Write or paste something first"}, status_code=400)
    item = await asyncio.to_thread(brainbox.add_text, str(body["text"]), str(body.get("name") or ""))
    _box_start(item["id"])
    return {"ok": True, "item": item, **_box_state()}


@router.post("/api/admin/brain-box/file")
async def admin_box_file(request: Request, name: str = ""):
    """The raw file as the body (?name=cv.pdf): PDF, Word, text … up to 15 MB."""
    data = await request.body()
    try:
        item = await asyncio.to_thread(brainbox.add_file, name, data)
    except ValueError as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"ok": False, "text": f"Couldn't read {name}: {e}"}, status_code=400)
    _box_start(item["id"])
    return {"ok": True, "item": item, **_box_state()}


@router.post("/api/admin/brain-box/tidy")
async def admin_box_tidy():
    if brainbox.busy():
        return JSONResponse({"ok": False, "text": "Jarvis is still filing something. Try again when it's done."},
                            status_code=409)
    task = asyncio.create_task(S.brain.tidy_box())
    _warming.add(task)
    task.add_done_callback(_warming.discard)
    return {"ok": True, **_box_state()}


@router.post("/api/admin/brain-box/{item_id}/{cmd}")
async def admin_box_cmd(item_id: str, cmd: str):
    item = brainbox.get(item_id)
    if not item:
        return JSONResponse({"ok": False, "text": "Not in the Box"}, status_code=404)
    if cmd == "organize":
        if item["kind"] in ("tidy", "github"):
            return JSONResponse({"ok": False, "text": "Use Tidy up / Sync now again instead"}, status_code=400)
        if item["status"] == "done" and (item.get("result") or {}).get("created"):
            return JSONResponse({"ok": False, "text": "It's filed already. Undo it first to file it again."},
                                status_code=409)
        _box_start(item_id)
        text = "Filing it…"
    elif cmd == "undo":
        if item["status"] == "working":
            return JSONResponse({"ok": False, "text": "Wait until it's filed"}, status_code=409)
        text = await asyncio.to_thread(brainbox.undo, item_id)
    elif cmd == "remove":
        if item["status"] == "working":
            return JSONResponse({"ok": False, "text": "Wait until it's filed"}, status_code=409)
        await asyncio.to_thread(brainbox.remove, item_id)
        text = "Removed from the Box. What it put in the Brain stays."
    else:
        return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)
    return {"ok": True, "text": text, **_box_state(), "facts": memory_mod.load(), "kinds": memory_mod.categories()}


# ---- Connections: GitHub + folders the Brain reads by itself (connections.py)
def _conn_state(text: str = "", ok: bool = True) -> dict:
    return {"ok": ok, "text": text, "connections": connections.public(), **_box_state(),
            "facts": memory_mod.load(), "kinds": memory_mod.categories()}


@router.get("/api/admin/brain-connections")
async def admin_connections():
    return connections.public()


@router.post("/api/admin/brain-connections/github")
async def admin_conn_github(body: dict):
    """{action: connect | sync | disconnect, private?: bool, forget?: bool}"""
    action = str(body.get("action") or "sync")
    if "private" in body:
        connections._set_github(private=bool(body["private"]))
    if action == "disconnect":
        text = await asyncio.to_thread(connections.disconnect_github, bool(body.get("forget")))
        return _conn_state(text)
    if action not in ("connect", "sync"):
        return JSONResponse({"ok": False, "text": "Unknown action"}, status_code=400)
    r = await connections.sync_github(connect=True)
    return _conn_state(r["text"], r["ok"])


@router.post("/api/admin/brain-connections/folder")
async def admin_conn_folder(body: dict):
    """{action: add | remove | sync, path}"""
    action, path = str(body.get("action") or ""), str(body.get("path") or "")
    if action == "add":
        ok, text = await asyncio.to_thread(connections.add_folder, path)
        if not ok:
            return JSONResponse({"ok": False, "text": text}, status_code=400)
        added = next((f["path"] for f in connections.state()["folders"]
                      if f["path"].lower() == str(connections._norm_path(path).resolve()).lower()), path)
        r = await connections.sync_folders(S.brain.organize_box, only=added)
        return _conn_state(text + " " + r["text"])
    if action == "remove":
        ok = await asyncio.to_thread(connections.remove_folder, path)
        return _conn_state("Disconnected. What Jarvis filed from it stays." if ok else "That folder wasn't connected.", ok)
    if action == "sync":
        r = await connections.sync_folders(S.brain.organize_box, only=path)
        return _conn_state(r["text"], r["ok"])
    return JSONResponse({"ok": False, "text": "Unknown action"}, status_code=400)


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
    items = await request.json()
    if not isinstance(items, list):
        return JSONResponse({"ok": False, "text": "Expected a list"}, status_code=400)
    for r in items:
        if isinstance(r, dict) and not r.get("label"):
            v, proj = str(r.get("value") or ""), str(r.get("project") or "")
            where = f" in {proj}" if proj else " in any project"
            r["label"] = {"command": f"“{v}” commands{where}", "edit": f"Edit files in {v}", "read": f"Read files in {v}",
                          "fetch": f"Fetch pages from {v}", "tool": f"{v}{where}"}.get(r.get("kind"), v)
    rules = await asyncio.to_thread(approvals_mod.save_rules, [r for r in items if isinstance(r, dict)])
    return {"ok": True, "rules": rules}


@router.put("/api/admin/memory")
async def admin_save_memory(request: Request):
    items = await request.json()
    if not isinstance(items, list):
        return JSONResponse({"ok": False, "text": "Expected a list"}, status_code=400)
    facts = await asyncio.to_thread(memory_mod.save, items)
    if S.brain.engine == "claude":
        threading.Thread(target=S.brain.warm_claude, daemon=True).start()
    return {"ok": True, "facts": facts}


@router.patch("/api/admin/memory")
async def admin_update_memory(request: Request):
    """Change one fact in the current list, including anything learned since it was opened."""
    patch = await request.json()
    if isinstance(patch, dict) and patch.keys() == {"text"} and isinstance(patch["text"], str) and patch["text"].strip():
        facts, changed = await asyncio.to_thread(memory_mod.remember_fact, patch["text"])
    elif isinstance(patch, dict) and patch.keys() == {"forget"} and isinstance(patch["forget"], str) and patch["forget"]:
        facts, changed = await asyncio.to_thread(memory_mod.forget_id, patch["forget"])
    elif isinstance(patch, dict) and patch.keys() == {"entry"} and isinstance(patch["entry"], dict):
        e = {k: str(patch["entry"].get(k) or "") for k in ("id", "kind", "title", "text", "path")}
        if not memory_mod.kind_of(e["kind"]) or not (e["text"].strip() or e["title"].strip()):
            return JSONResponse({"ok": False, "text": "Pick a kind and write something"}, status_code=400)
        if memory_mod.kind_of(e["kind"]) != "skill":          # "My sister" -> "The user's sister" (not a skill's steps)
            e["text"] = memory_mod.third_person(e["text"])
        facts, new = await asyncio.to_thread(memory_mod.upsert, e)
        changed = bool(new)
    elif isinstance(patch, dict) and patch.keys() == {"category"} and isinstance(patch["category"], dict):
        c = patch["category"]                      # new: {label, titled?, help?}; edit: {id, label?, help?, prompt?}
        if c.get("id"):
            cat = await asyncio.to_thread(memory_mod.edit_category, str(c["id"]), label=c.get("label"),
                                          help=c.get("help"), prompt=c.get("prompt"))
            if not cat:
                return JSONResponse({"ok": False, "text": "Only your own categories can be changed"}, status_code=400)
        else:
            cat, made = await asyncio.to_thread(memory_mod.add_category, str(c.get("label") or ""),
                                                c.get("titled") is not False, str(c.get("prompt") or ""),
                                                str(c.get("help") or ""))
            if not cat:
                return JSONResponse({"ok": False, "text": "Give the category a name (30 at most)"}, status_code=400)
        return {"ok": True, "category": cat, "kinds": memory_mod.categories(), "facts": memory_mod.load()}
    elif isinstance(patch, dict) and patch.keys() == {"remove_category"}:
        removed, moved = await asyncio.to_thread(memory_mod.remove_category, str(patch["remove_category"]))
        if not removed:
            return JSONResponse({"ok": False, "text": "Only your own categories can be deleted"}, status_code=400)
        return {"ok": True, "moved": moved, "kinds": memory_mod.categories(), "facts": memory_mod.load()}
    elif isinstance(patch, dict) and patch.keys() == {"find_projects"}:
        facts, added = await asyncio.to_thread(memory_mod.find_projects)
        changed = bool(added)
        if changed and S.brain.engine == "claude":
            threading.Thread(target=S.brain.warm_claude, daemon=True).start()
        return {"ok": True, "facts": facts, "changed": changed, "added": added}
    else:
        return JSONResponse({"ok": False, "text": "Provide a fact or a fact ID to forget"}, status_code=400)
    if changed and S.brain.engine == "claude":
        threading.Thread(target=S.brain.warm_claude, daemon=True).start()
    return {"ok": True, "facts": facts, "changed": changed}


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
    hit = commands_mod.match(said)
    if hit:
        how = {"exact": "", "words": f" with “{hit[1]}”", "close": " (close match)"}[hit[2]]
        return {"q": said, "kind": "button", "text": f"Runs your command “{hit[0]['name']}”{how}"}
    typing, first, lang = dictation_request_lang(said)
    if typing:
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
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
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
    try:
        serial = str((await request.json()).get("serial") or "")
    except ValueError:
        serial = ""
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
        asyncio.create_task(asyncio.to_thread(kiosk.setup_and_open))
        text = "Opening Sanad on the phone (takes ~10 s)."
    elif cmd == "reload":
        await S.ui.send_all({"type": "reload"})
        text = f"Reloading {len(S.ui.clients)} page(s)." if S.ui.clients else "No phone page is connected."
        if S.ui.phone_linked:                 # a reload leaves fullscreen; the kiosk taps it back
            def refullscreen():
                time.sleep(4)
                kiosk.setup_and_open()
            asyncio.create_task(asyncio.to_thread(refullscreen))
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


_warming: set = set()


@router.post("/api/admin/brain/{cmd}")
async def admin_brain(cmd: str):
    if cmd == "warm":           # typing in the Jarvis chat box: load the model now, like the wake word does
        task = asyncio.create_task(S.brain.preload())       # quick when it's loaded already (the page asks <= 1/min)
        _warming.add(task)
        task.add_done_callback(_warming.discard)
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
        subprocess.Popen([str(exe), str(hub_dir / "main.py"), "--wait-port"], cwd=hub_dir,
                         creationflags=flags | 0x01000000)          # + CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        subprocess.Popen([str(exe), str(hub_dir / "main.py"), "--wait-port"], cwd=hub_dir, creationflags=flags)
    log.info("restart requested from /admin")
    asyncio.get_running_loop().call_later(0.7, os._exit, 0)
    return {"ok": True, "text": "Restarting the hub…"}


# ------------------------------------------------------------------ /admin -> PC -> System -> GitHub (github_sync.py)
@router.get("/api/admin/github")
async def admin_github():
    return await asyncio.to_thread(github_sync.status)


@router.post("/api/admin/github/{cmd}")
async def admin_github_cmd(cmd: str, request: Request):
    """upload {save: bool, message} | update. JSON only: a plain form from another page can't send it."""
    if "application/json" not in request.headers.get("content-type", ""):
        return JSONResponse({"ok": False, "text": "Bad request."}, status_code=400)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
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
    import ports
    import remote_view
    import routes_share
    import setup_guide
    import shutil
    from config import ADB

    def devices():
        try:
            return adb_link._devices() if ADB.exists() else []
        except Exception:
            return []
    devs, ts_ip, lan, lm = await asyncio.gather(asyncio.to_thread(devices), asyncio.to_thread(routes_share.tailscale_ip),
                                                asyncio.to_thread(ports.lan_ip), S.brain.lm_up())
    mic = S.pc_mic.status()
    return {"adb": ADB.exists(), "devices": devs, "phone_linked": bool(S.ui.phone_linked), "panels": len(S.ui.clients),
            "custom_brain": bool(providers.listed()), "local_brain": lm or brain_mod.BIONIC_EXE.exists(), "groq_ready": groq.ready(),
            "claude_cli": bool(shutil.which("claude")), "mic_source": S.mic_source(),
            "pc_mic_ok": bool(mic.get("on")) and not mic.get("error"),
            "missing_voices": setup_guide.missing_voices(), "ffmpeg": bool(setup_guide.ffmpeg_path()),
            "autostart": setup_guide.autostart_on(), "hooks": setup_guide.hooks_on(), "obs": setup_guide.obs_installed(),
            "pocket_seen": bool(routes_share.pocket_last_seen), "remote_password": remote_view.password_set(),
            "tailscale": bool(ts_ip), "pocket_url": f"http://{lan}:{PORT}/pocket.apk" if lan else ""}


async def setup_items() -> list[dict]:
    import setup_guide
    return setup_guide.steps(await setup_facts(), S.settings)


@router.get("/api/admin/setup")
async def admin_setup():
    import setup_guide
    import updates
    items = await setup_items()
    return {"steps": items, **setup_guide.summary(items), "done": bool((S.settings.get("setup") or {}).get("done")),
            "jobs": dict(setup_guide.jobs), "update": updates.info()}


@router.post("/api/admin/setup/{do}")
async def admin_setup_do(do: str, request: Request):
    import setup_guide
    try:
        body = await request.json()
    except Exception:
        body = {}
    if do == "open_panel":
        return await admin_phone_cmd("open")
    try:
        text = await setup_guide.act(do, body if isinstance(body, dict) else {}, S.settings, S.save_settings)
    except ValueError as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    if do in ("prayer_ok", "skip", "unskip", "finish"):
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
