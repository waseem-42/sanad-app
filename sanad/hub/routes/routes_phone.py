"""Phone-facing endpoints: buttons, sounds, AI-agent hooks, media, notify, voice/dictation switches,
the /ws/ui, /ws/mic, /ws/mic-webm and /ws/cam sockets.
Split out of main.py (2026-11-22). Core state lives in server.py, reached as S.<name>."""
from pc import actions
from phone import adb_link
import asyncio
from jarvis import commands as commands_mod
import copy
from pc import deck
import json
import logging
import re
import time
from aitools import aialerts
from aitools import approvals as approval_rules
from jarvis import learn
from aitools.approvals import pc_idle_seconds
from config import BUTTONS_FILE, GIF_DIR, LOG_DIR
from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from jarvis.mic_decoder import WebmDecoder
from pathlib import PurePath
from urllib.parse import urlparse
from phone.webcam import WEBM_MAGIC, cam

import server as S
import setup_guide
from routes import routes_admin
from background import spawn

log = logging.getLogger("hub")
router = APIRouter()


_buttons_cache: tuple[tuple, list] | None = None   # ((path, mtime_ns, size), parsed buttons.json)


def load_buttons() -> list[dict]:
    """buttons.json, read again only when the file changed (it was read on every button-state push and the open
    sometimes stalled the event loop ~200 ms: review step 2.3, 2026-12-10). A copy: callers may change it."""
    global _buttons_cache
    st = BUTTONS_FILE.stat()
    key = (str(BUTTONS_FILE), st.st_mtime_ns, st.st_size)
    if _buttons_cache is None or _buttons_cache[0] != key:
        _buttons_cache = (key, json.loads(BUTTONS_FILE.read_text(encoding="utf-8")))
    return copy.deepcopy(_buttons_cache[1])


def bad(text: str, status: int = 400) -> JSONResponse:
    """A phone-facing request that can't be done: a 4xx with words, never a 500 with a traceback (2026-12-06)."""
    return JSONResponse({"ok": False, "text": text}, status_code=status)


async def json_body(request: Request) -> dict | None:
    """The request's JSON object; None when the body isn't JSON or isn't an object ({} for an empty body)."""
    try:
        raw = await request.body()
        data = json.loads(raw) if raw and raw.strip() else {}
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


STRING_ARGS = {"Bash": ("command",), "PowerShell": ("command",), "Edit": ("file_path", "new_string"),
               "MultiEdit": ("file_path",), "Read": ("file_path",), "NotebookEdit": ("notebook_path",),
               "Write": ("file_path", "content"), "WebFetch": ("url",), "WebSearch": ("query",),
               "ExitPlanMode": ("plan",)}


def buttons_or_error() -> tuple[list | None, JSONResponse | None]:
    """buttons.json, or a clear 503 when it can't be read (hand-edited and broken, or missing)."""
    try:
        buttons = load_buttons()
    except (OSError, ValueError) as e:
        log.warning("can't read %s: %s", BUTTONS_FILE.name, e)
        return None, bad(f"The buttons file can't be read ({type(e).__name__}); fix it in /admin → Buttons.", 503)
    if not isinstance(buttons, list):
        return None, bad("The buttons file isn't a list of buttons; fix it in /admin → Buttons.", 503)
    return buttons, None


# ------------------------------------------------------------------ phone link status (adb_link.keep_alive)
async def link_status(st: dict) -> None:
    """Report the link change using the existing admin activity feed and panel toast."""
    await S.ui.event("phone", st["text"])
    if st.get("toast"):
        await S.ui.toast(st["text"])


adb_link.on_status = link_status


IMAGE_EXT = (".gif", ".webp", ".png", ".jpg", ".jpeg")
VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi")


def list_gifs() -> list[str]:
    """Screensaver media: images/GIFs and (already converted) .mp4 videos."""
    return sorted(p.name for p in GIF_DIR.iterdir() if p.suffix.lower() in IMAGE_EXT + (".mp4",))


def to_phone_video(src, dst) -> None:
    """Re-encode any video so the old phone (Exynos 7580, Chrome 64) plays it smoothly:
    H.264 main, max 1920 px wide, 30 fps, no audio, faststart."""
    import subprocess
    from config import CREATE_NO_WINDOW
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-vf", "scale='min(1920,iw)':-2,fps=30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-profile:v", "main", "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(dst)],
        capture_output=True, text=True, timeout=300, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-300:] or "ffmpeg failed")


@router.get("/api/buttons")
async def get_buttons():
    """Looks only (deck.phone_view): folders nested, two-state buttons with their current state."""
    buttons, err = buttons_or_error()
    if err:
        return err
    return JSONResponse(deck.phone_view(buttons, S.deck_states(buttons)))


async def run_action(action: str, args: dict, b: dict, via: str, depth: int = 0) -> str:
    """One button action: a folder opens on the phone, "steps" run like a My command, the rest as before."""
    if action == "folder":
        await S.ui.send_all({"type": "open_folder", "id": b["id"]})
        return f"Opened {b.get('label') or 'the folder'}."
    if action == "steps":
        return await run_command({"id": b["id"], "name": b.get("label") or b["id"],
                                  "steps": (args or {}).get("steps") or []}, "", via, depth + 1) or "Done."
    text = await S.special_action(action, args or {})
    if text is None:
        text = await asyncio.to_thread(actions.run, action, args)
    return text


async def run_button(b: dict, via: str = "phone", hold: bool = False, depth: int = 0) -> str:
    on = deck.is_on(b, S.deck_live(), S.toggles)
    step = deck.pick(b, on, hold)
    text = await run_action(step["action"], step.get("args") or {}, b, via, depth)
    if b.get("state") == "toggle" and not hold and not any(w in (text or "").lower() for w in FAIL_WORDS):
        S.toggles.set(b["id"], not on)
    how = (" (voice)" if via == "voice" else "") + (" (long press)" if hold and b.get("hold") else "") + \
        (" (was on)" if on and b.get("on_action") else "")
    log.info("button %s (%s%s) -> %s", b["id"], via, ", hold" if hold else "", text)
    setup_guide.record_button_press(S.settings, S.save_settings, via)     # Setup's "Try a button" step
    await S.ui.event("button", f"{b.get('label') or b['id']}{how}: {text}")
    if b.get("state"):
        spawn(S.push_deck_states())
    return text


FAIL_WORDS = ("couldn't", "could not", "failed", "doesn't exist", "not allowed", "unknown", "isn't open")

# a spoken command that just worked = "Done." (user, 2026-11-19); answers, warnings and failures stay as they are
DONE_ONLY = re.compile(
    r"^(?:opened|closed|pressed|playing|paused|resumed|muted|unmuted|typed|locked|searching the web)\b"
    r"|^webcam (?:on|off)\b|^i'll speak from the|^pc sound is (?:on the phone now|back on the pc)"
    r"|^phone (?:volume|sound)|^volume (?:up|down)|isn't installed, so i opened|^soundboard is open"
    r"|^okay, i(?:'m thinking with|'ll remember| ?'ll tell you when)", re.I)


def done_only(reply: str) -> str:
    return "Done." if reply and DONE_ONLY.search(reply) and not any(w in reply.lower() for w in FAIL_WORDS) else reply


async def run_command(cmd: dict, caught: str = "", via: str = "voice", depth: int = 0) -> str:
    """Runs one of the user's commands step by step. Returns what to say ("" = already said by a say step).
    Stops at the first step that fails and says that step's answer."""
    outs, said = [], False
    for step in cmd.get("steps") or []:
        a, args = step.get("action"), commands_mod.fill(step.get("args") or {}, caught)
        try:
            if a == "wait":
                await asyncio.sleep(max(0.0, min(float(args.get("seconds") or 1), 60)))
                continue
            if a == "say":
                if str(args.get("text") or "").strip():
                    await S.ui.say(str(args["text"]).strip())
                    said = True
                continue
            if a == "jarvis":                    # a sentence for Jarvis, as if you said it (timers, night, built-ins)
                out = await S.brain.handle(str(args.get("text") or ""))
            elif a == "button":
                b = deck.find(load_buttons(), args.get("id"))
                out = (await run_button(b, via, depth=depth + 1) if b and depth < 3
                       else f"Button {args.get('id')} not found.")
            elif a in routes_admin.ADMIN_ACTIONS:
                out = await S.special_action(a, args)
                if out is None:
                    out = await asyncio.to_thread(actions.run, a, args)
            else:
                out = f"Step {a} is not allowed."
        except Exception as e:
            log.exception("command %s step %s failed", cmd.get("id"), a)
            out = f"{a} failed: {e}"
        outs.append(out or "")
        if out and any(w in out.lower() for w in FAIL_WORDS):
            log.info("command %s (%s) stopped at %s: %s", cmd.get("id"), via, a, out)
            await S.ui.event("command", f"{cmd.get('name')}: {out}")
            return out
    reply = commands_mod.fill(cmd.get("reply") or "", caught).strip()
    if not reply and not said:
        reply = outs[-1] if len(outs) == 1 else "Done."
    log.info("command %s (%s%s) -> %s", cmd.get("id"), via, f", words {caught!r}" if caught else "", outs)
    await S.ui.event("command", f"{cmd.get('name')}{' (' + caught + ')' if caught else ''}: {reply or 'done'}")
    return reply


@router.post("/api/button/{bid}")
async def press_button(bid: str, hold: int = 0):
    """hold=1: a long press (runs the button's `hold` action when it has one)."""
    if hold not in (0, 1):
        return bad("Use hold=0 or hold=1.")
    buttons, err = buttons_or_error()
    if err:
        return err
    b = deck.find(buttons, bid)
    if b is None:
        return bad("Unknown button", 404)
    try:
        return {"ok": True, "text": await run_button(b, hold=bool(hold))}
    except Exception:                            # action failure: give the panel a readable response
        log.exception("button %s failed", bid)
        return bad("The button action couldn't run. Check its setup in /admin → Buttons.", 503)


@router.get("/api/sounds")
async def get_sounds():
    return {"sounds": await asyncio.to_thread(S.board.sounds), **S.board.state()}


@router.post("/api/sound/{sid}")
async def api_play_sound(sid: str):
    text = await S.play_sound(sid)
    log.info("sound button %s -> %s", sid, text)
    if text == "Sound not found":
        return bad(text, 404)
    return {"ok": text.startswith(("Playing", "Stopped")), "text": text}


@router.post("/api/sounds/stop")
async def api_stop_sounds():
    return {"ok": True, "text": await S.board.stop()}


@router.post("/api/agent-event")
async def agent_event(request: Request, src: str = "default"):
    """Called by Claude Code / Codex hooks (curl, hook JSON on the body). Always 204 + empty body,
    so the hook prints nothing that the agent could read as a decision."""
    try:
        body = (await request.body() or b"{}").decode("utf-8", "replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:   # a hand-made test with raw Windows paths (C:\Users) -> escape lone backslashes
            payload = json.loads(re.sub(r'\\(?![\\/"bfnrtu])', r"\\\\", body))
        await S.agents.hook_event(src, payload)
        S.approvals.agent_event(src, payload)   # answered on the PC / S22: the desk phone's card goes away now
    except Exception as e:
        log.warning("bad agent event from %s: %s", src, e)
    return Response(status_code=204)


@router.post("/api/hooks/permission")
async def hook_permission(request: Request, src: str = "default"):
    """Blocking Claude Code PermissionRequest hook (install_hooks.py). Waits for Allow / Deny from the phone.
    204 + empty body = no decision: Claude Code keeps asking in the terminal as usual."""
    payload = await json_body(request)
    if payload is None:
        return Response(status_code=204)
    tool, ti = payload.get("tool_name"), payload.get("tool_input", {})
    cwd, session = payload.get("cwd", ""), payload.get("session_id", "")
    if (not isinstance(tool, str) or not tool.strip() or not isinstance(ti, dict)
            or not isinstance(cwd, str) or not isinstance(session, str)):
        return Response(status_code=204)
    # Approval rules and notification formatting read these tool arguments as strings (only for the tools that have
    # them: an MCP tool whose own "query" is an object must still reach the phone).
    if any(k in ti and not isinstance(ti[k], str) for k in STRING_ARGS.get(tool, ()) + ("description",)):
        return Response(status_code=204)
    if tool == "WebFetch":
        try:
            if not urlparse(ti.get("url", "")).hostname:
                return Response(status_code=204)
        except ValueError:
            return Response(status_code=204)
    if tool == "AskUserQuestion":
        questions = ti.get("questions")
        if not isinstance(questions, list) or not questions or any(
                not isinstance(q, dict) or not isinstance(q.get("question"), str) or not q["question"].strip()
                or not isinstance(q.get("options", []), list) for q in questions):
            return Response(status_code=204)
    cfg = S.settings["approvals"]
    if cfg.get("enabled", True) and cfg.get("rules", True) and PurePath(cwd or ".").name != ".jarvis":
        rule = await asyncio.to_thread(approval_rules.match_rule, tool, ti, cwd)
        if rule:                                # the user said "always" for this before: no phone needed
            log.info("approval auto-allowed by rule %s (%s)", rule["id"], rule["label"])
            await S.ui.event("approval", f"Auto-allowed: {approval_rules.tool_title(tool)} ({PurePath(cwd or '.').name}), "
                                         f"rule {rule['label']}")
            return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}
    # who can answer: the desk phone's panel (Allow / Deny card) and/or Sanad Pocket on the user's phone
    # (notification buttons, aialerts.py; it also answers Claude's questions). Claude Code shows its own prompt on the
    # PC at the same time (checked in its code, 2.1.318): the first answer wins, the PC never waits for the phone.
    desk = bool(S.ui.clients) and not S.night.active and not cam.on and tool != "AskUserQuestion"
    pocket = aialerts.phone_listening()
    if (not cfg.get("enabled", True) or not (desk or pocket)
            or PurePath(cwd or ".").name == ".jarvis"
            or (cfg.get("only_when_away") and pc_idle_seconds() < 60)):
        return Response(status_code=204)
    timeout = min(max(float(cfg.get("timeout_seconds", 300) or 300), 15), 600)
    info = S.approvals.build(src, payload, timeout)
    if pocket:
        aialerts.attach(src, payload, info)
    try:
        decision = await S.approvals.ask(info, request.is_disconnected, approval_rules.suggest_rule(tool, ti, cwd),
                                         approval_rules.origin_of(src, payload))
    finally:
        aialerts.done(src, payload)
    if decision is None:
        return Response(status_code=204)
    if isinstance(decision, dict):                     # answers to Claude's question, from the phone
        await S.ui.event("approval", f"Answered from the phone: {info['project']}")
        out = {"behavior": "allow", "updatedInput": dict(ti, answers=decision["answers"])}
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": out}}
    await S.ui.event("approval", f"{'Allowed' if decision == 'allow' else 'Denied'}: {info['title']} ({info['project']})")
    out = {"behavior": "allow"} if decision == "allow" else \
          {"behavior": "deny", "message": "The user denied this from their phone (Sanad)."}
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": out}}


@router.post("/api/pcaudio/{onoff}")
async def pcaudio_toggle(onoff: str):
    if onoff not in ("on", "off", "toggle"):
        return bad("Use /api/pcaudio/on, off or toggle.")
    text = await S.ui.phone_audio(None if onoff == "toggle" else onoff == "on")
    return {"ok": True, "text": text, "on": S.pc_audio.on}


@router.websocket("/ws/pcaudio")
async def ws_pcaudio(ws: WebSocket):
    """PC sound to the phone page: binary frames of mono int16 PCM at pc_audio.rate."""
    await ws.accept()
    S.pc_audio.clients = {ws}                     # newest page wins (one speaker)
    try:
        while True:                               # the page sends nothing we need; any frame type is fine
            msg = await ws.receive()
            if not isinstance(msg, dict) or msg.get("type") == "websocket.disconnect":
                break                             # never spin on something that isn't a real ASGI message
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        S.pc_audio.clients.discard(ws)


@router.post("/api/power/abort")
async def power_abort():
    text = await S.ui.abort_power()
    return {"ok": True, "text": text}


@router.get("/api/pocket/ai")
async def pocket_ai():
    """Sanad Pocket → Control → Claude & Codex (2026-12-05, user: "make the question in the control in the S22 so I
    can see everything there for the AI"): what Claude / Codex wait for (answerable: /api/approval/...) and how each
    session is doing."""
    now = time.time()
    asks = [dict(a, left=max(0, int(a["expires"] - now))) for a in S.approvals.waiting()]
    sessions = [{k: s.get(k, "") for k in ("key", "kind", "profile", "project", "state", "prompt", "ts")}
                for s in S.agents.snapshot()["sessions"]]
    return {"ok": True, "asks": asks, "sessions": sessions, "alerts": aialerts.enabled()}


@router.post("/api/approval/{aid}/answer")
async def approval_answer(aid: str, request: Request):
    """Sanad Pocket answers Claude's question: {"answers": {question: label(s) or typed text}}."""
    body = await json_body(request)
    answers = body.get("answers") if body else None
    if isinstance(answers, dict):              # several picked labels may come as a list
        answers = {q: ", ".join(a) if isinstance(a, list) and all(isinstance(x, str) for x in a) else a
                   for q, a in answers.items()}
    if not isinstance(answers, dict) or not answers or any(
            not q.strip() or not isinstance(a, str) or not a.strip() for q, a in answers.items()):
        return bad('Send {"answers": {"question": "answer"}}.')
    # not pending any more (answered on the PC, timed out) is not bad input: 200 + ok false, as the panel and
    # Sanad Pocket expect (pocket.js `refused` reloads the list)
    if not S.approvals.answer(aid, answers):
        return {"ok": False, "text": "This question is no longer waiting for an answer."}
    return {"ok": True}


@router.post("/api/approval/{aid}/{decision}")
async def approval_decide(aid: str, decision: str):
    if decision not in ("allow", "deny", "skip", "always"):
        return bad("Use allow, deny, skip or always.")
    ok = S.approvals.decide(aid, decision)        # in the loop: it resolves an asyncio future
    if ok and decision == "always":
        await S.ui.send_admins({"type": "approval_rules"})
    return {"ok": True} if ok else {"ok": False, "text": "That request is no longer waiting for an answer."}


@router.post("/api/learned/{fid}/{decision}")
async def learned_decide(fid: str, decision: str):
    """A fact Jarvis learned by himself: keep (into his memory) or skip. fid "all" = every waiting one."""
    if decision not in ("keep", "skip"):
        return JSONResponse({"ok": False, "text": "keep or skip"}, status_code=400)
    n = await asyncio.to_thread(learn.decide, fid, decision == "keep")     # learn tells the phone + /admin
    return {"ok": n > 0, "count": n}


@router.post("/api/media/{cmd}")
async def media_cmd(cmd: str):
    if cmd not in ("prev", "toggle", "next"):
        return bad("Use /api/media/prev, toggle or next.")
    ok = await S.now_playing.control(cmd)
    return {"ok": ok}


@router.post("/api/notify")
async def api_notify(request: Request):
    """Webhook for scripts: {"text": "...", "title": "", "speak": false} or a plain-text body.
    Shows a toast on the phone (and the admin feed); speak=true also says it."""
    raw = await request.body()
    try:
        data = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        if "json" in request.headers.get("content-type", "").lower():
            return bad('Send a JSON object with "text" or "title", or use a plain-text body.')
        data = {"text": raw.decode("utf-8", "replace")}
    if not isinstance(data, dict):
        return bad("Send a JSON object with text or title.")
    text, title, speak = data.get("text", ""), data.get("title", ""), data.get("speak", False)
    if not isinstance(text, str) or not isinstance(title, str) or not isinstance(speak, bool):
        return bad("Text and title must be strings and speak must be true or false.")
    text, title = text.strip(), title.strip()
    if not text and not title:
        return bad("Send notification text or a title.")
    line = f"{title}: {text}" if title and text else (title or text)
    await S.ui.toast(line[:300])
    await S.ui.event("notify", line[:300])
    if speak:
        spawn(S.ui.say(line[:300]))
    return {"ok": True}


@router.get("/api/state")
async def get_state():
    return {**S.agents.snapshot(), "voice": S.voice.state, "voice_enabled": S.voice.enabled, "pending": list(S.ui.pending),
            "now_ms": int(time.time() * 1000)}          # phone has no network/NTP: the page sets its clock from this


@router.post("/api/confirm/{cid}")
async def confirm(cid: str, ok: int = 0):
    if ok not in (0, 1):
        return bad("Use ok=0 or ok=1.")
    await S.ui.resolve_confirm(cid, bool(ok))
    return {"ok": True}


@router.post("/api/open-file")
async def open_file(request: Request):
    body = await json_body(request)
    path = body.get("path") if body else None
    if not isinstance(path, str) or not path.strip():
        return bad('Send {"path": "..."} (a file from the last search).')
    if path not in S.ui.allowed_files:          # only paths from the last search
        return JSONResponse({"ok": False, "text": "Not allowed"}, status_code=403)
    text = await asyncio.to_thread(actions.open_path, path)
    return {"ok": True, "text": text}


@router.post("/api/voice/{onoff}")
async def voice_toggle(onoff: str):
    if onoff not in ("on", "off"):
        return bad("Use /api/voice/on or off.")
    S.voice.enabled = onoff == "on"
    if not S.voice.enabled and S.call.active:            # no mic, no call
        await S.call.stop("listening turned off")
    await S.ui.voice_state(S.voice.state if S.voice.enabled else "off", {})
    await S.ui.event("voice", "Jarvis listening " + ("on" if S.voice.enabled else "off"))
    return {"ok": True, "enabled": S.voice.enabled}


@router.get("/api/ping")
async def ping():
    """Used by the phone's watchdog (Magisk service) to know the PC is alive."""
    return {"ok": True}


@router.post("/api/speech/stop")
async def api_speech_stop():
    """Same as saying "Jarvis" while he talks: silence now (PC + phone), drop the rest of the answer."""
    await S.ui.stop_speaking()
    return {"ok": True, "text": "Stopped talking."}


@router.post("/api/dictation/{onoff}")
async def dictation_toggle(onoff: str):
    if onoff not in ("on", "off", "toggle"):
        return bad("Use /api/dictation/on, off or toggle.")
    text = await S.ui.dictation(onoff == "on" if onoff in ("on", "off") else S.voice.state != "dictating")
    return {"ok": True, "text": text, "on": S.voice.state == "dictating"}


@router.post("/api/live_call/{onoff}")
async def live_call_toggle(onoff: str):
    """A live call with Gemini (gemini_live.LiveCall): on = talk freely, no "Hey Jarvis"; off = hang up.
    The phone's mic button hangs up during a call; /admin → Jarvis → Settings → Talks with starts one."""
    if onoff not in ("on", "off", "toggle"):
        return bad("Use /api/live_call/on, off or toggle.")
    on = onoff == "on" or (onoff == "toggle" and not S.call.active)
    text = await (S.ui.start_call() if on else S.ui.end_call())
    return {"ok": True, "text": text, "on": S.call.active}


@router.post("/api/ask")
async def ask_text(request: Request):
    """Type instead of talk (also used for testing): {"text": "...", "quiet": false}. quiet: the answer is shown
    (admin chat, phone) but not spoken (testing at night, 2026-11-26)."""
    body = await json_body(request)
    if body is None:
        return bad('Send {"text": "..."}.')
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return bad("Send non-empty text.")
    quiet = body.get("quiet", False)
    if not isinstance(quiet, bool):
        return bad("Quiet must be true or false.")
    log.info("typed %r%s", text[:300], " (quiet)" if quiet else "")
    spawn(S.ui.heard(text, quiet=quiet))
    return {"ok": True}


@router.websocket("/ws/ui")
async def ws_ui(ws: WebSocket):
    await ws.accept()
    S.ui.clients.add(ws)
    if S.ui._idle_dimmed:                         # a fresh page starts active: undo an idle dim from before
        spawn(S.ui.phone_idle(False))
    try:
        await ws.send_text(json.dumps({"type": "state", **S.agents.snapshot()}))
        await ws.send_text(json.dumps({"type": "voice", "state": S.voice.state if S.voice.enabled else "off"}))
        await ws.send_text(json.dumps(S.ui.settings_msg()))
        await ws.send_text(json.dumps(S.ui.screen_look_msg()))
        await ws.send_text(json.dumps({"type": "approvals", "items": S.approvals.snapshot()}))
        await ws.send_text(json.dumps({"type": "learned", "items": learn.pending()}))
        await ws.send_text(json.dumps({"type": "quota", "profiles": S.quota.snapshot()}))
        await ws.send_text(json.dumps({"type": "media", "media": S.now_playing.state}))
        await ws.send_text(json.dumps({"type": "onair", **S.onair_state}))
        await ws.send_text(json.dumps(S.ui.pcaudio_msg()))
        await ws.send_text(json.dumps({"type": "sounds", **S.board.state()}))
        if S._deck_sent.get("vars"):                    # live values in button labels
            await ws.send_text(json.dumps({"type": "vars", "vars": S._deck_sent["vars"]}))
        if cam.on:
            await ws.send_text(json.dumps(S.ui.webcam_msg()))
        link = adb_link.status()
        if link["code"] == "wifi" or link.get("panel_problem"):
            await ws.send_text(json.dumps({"type": "toast", "text": link["text"]}))
        while True:                                     # keepalives only (server.TextFramesOnly drops everything but "ping")
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except (RuntimeError, OSError) as e:
        log.info("panel socket closed: %s", type(e).__name__)
    finally:
        S.ui.clients.discard(ws)


active_mic: WebSocket | None = None
active_mic_ts = 0.0


@router.websocket("/ws/mic")
async def ws_mic(ws: WebSocket):
    """16 kHz mono int16 PCM from the phone."""
    """Only ONE stream may feed the voice pipeline (mixing two tabs garbles speech).
    The active stream keeps the floor while it sends; another takes over after 2 s of silence."""
    await ws.accept()
    global active_mic, active_mic_ts
    log.info("mic connected (%s)", ws.client)
    t0, n = time.time(), 0
    try:
        while True:
            data = await ws.receive_bytes()
            now = time.time()
            if ws is not active_mic:
                if active_mic is not None and now - active_mic_ts < 2:
                    continue
                active_mic = ws
                log.info("mic stream switched (%s)", ws.client)
            active_mic_ts = now
            n += len(data) // 2
            if S.mic_source() == "phone":       # Jarvis may listen through a PC mic instead (/admin)
                await S.voice.feed(data)
            if time.time() - t0 >= 60:   # should be ~16000 samples/s
                log.info("mic rate %.0f samples/s", n / (time.time() - t0))
                t0, n = time.time(), 0
    except WebSocketDisconnect:
        log.info("mic disconnected")
    except Exception as e:                        # link dropped mid-frame, or a text frame on the audio socket
        log.info("mic socket closed: %s", type(e).__name__)
    finally:
        if ws is active_mic:
            active_mic = None


@router.websocket("/ws/mic-webm")
async def ws_mic_webm(ws: WebSocket):
    """MediaRecorder webm/opus from the phone -> ffmpeg -> 16 kHz PCM -> voice.
    Each page (re)starts its recorder on connect, so every connection begins with a webm header."""
    await ws.accept()
    global active_mic, active_mic_ts
    active_mic, active_mic_ts = ws, time.time()   # newest page takes over at once (hidden tabs don't record)
    log.info("mic (webm) connected (%s)", ws.client)
    t0, counted = time.time(), [0]

    async def on_pcm(pcm: bytes) -> None:
        if ws is active_mic:
            counted[0] += len(pcm) // 2
            if S.mic_source() == "phone":       # Jarvis may listen through a PC mic instead (/admin)
                await S.voice.feed(pcm)

    dec = None
    head = b""
    try:
        while True:
            data = await ws.receive_bytes()
            now = time.time()
            if dec is None:
                head += data                      # Chrome may split even the header into tiny chunks
                if len(head) < 4:
                    continue
                if not head.startswith(b"\x1a\x45\xdf\xa3"):      # mid-stream: no webm header
                    log.info("webm stream without header (%s); asking page to restart recorder", head[:4].hex())
                    head = b""
                    await ws.send_text("restart")
                    continue
                dec = WebmDecoder(asyncio.get_running_loop(), on_pcm)
                data, head = head, b""
            if ws is not active_mic:
                if active_mic is not None and now - active_mic_ts < 2:
                    continue
                active_mic = ws
                log.info("mic stream switched (%s)", ws.client)
            active_mic_ts = now
            await asyncio.to_thread(dec.write, data)
            if now - t0 >= 60:
                log.info("mic rate %.0f samples/s (decoded)", counted[0] / (now - t0))
                t0, counted[0] = now, 0
    except WebSocketDisconnect:
        log.info("mic (webm) disconnected")
    except Exception as e:
        log.info("mic (webm) socket closed: %s", type(e).__name__)
    finally:
        if ws is active_mic:
            active_mic = None
        if dec:
            await asyncio.to_thread(dec.close)


@router.post("/api/debug/dump")
async def debug_dump():
    """Save the last ~20 s of phone mic audio to logs/mic_dump.wav."""
    import numpy as np
    from jarvis.voice import RATE, _save_wav
    audio = np.concatenate(list(S.voice.ring)).astype(np.float32) / 32768 if S.voice.ring else np.zeros(1)
    _save_wav(LOG_DIR / "mic_dump.wav", audio)
    return {"ok": True, "seconds": round(len(audio) / RATE, 1)}


@router.websocket("/ws/cam")
async def ws_cam(ws: WebSocket):
    """Phone camera: MediaRecorder webm/vp8 -> ffmpeg -> OBS Virtual Camera."""
    await ws.accept()
    log.info("camera stream connected")
    pipe, head, t0 = None, b"", time.time()
    try:
        while True:
            data = await ws.receive_bytes()
            if pipe is None:
                head += data
                if len(head) < 4:
                    continue
                if not head.startswith(WEBM_MAGIC):
                    head = b""
                    await ws.send_text("restart")
                    continue
                pipe, data, head = cam.new_stream(), head, b""
            await asyncio.to_thread(pipe.write, data)
            if time.time() - t0 >= 30:
                log.info("camera: %d frames decoded, output %s", pipe.frames, cam.status)
                t0 = time.time()
    except WebSocketDisconnect:
        log.info("camera stream disconnected")
    except Exception as e:
        log.info("camera socket closed: %s", type(e).__name__)
    finally:
        if pipe:
            await asyncio.to_thread(cam.end_stream, pipe)
