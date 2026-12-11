"""Sanad Pocket → Jarvis tab (2026-12-08, pocket_chat.py): type to Jarvis from the S22 with any model the PC reaches.

GET  /api/pocket/chats?q=        the chat list, newest first (q: search titles and messages), the picker, the switch
GET  /api/pocket/chat?id=        one chat: its messages, and the answer being written if it's this chat's
GET  /api/pocket/chat/models     what the model picker lists (+ idle_minutes: when a loaded local model frees itself)
POST /api/pocket/chat/models/load  {"key", "on"}: load a Bionic model on the PC or unload it (the switch in the picker)
POST /api/pocket/chat            {"chat"?: id (none = a new chat), "text", "model", "actions",
                                  "image"?: "data:image/jpeg;base64,...", "file"?: {"name", "text"}} -> NDJSON: "sent"
                                  (the saved message + the chat {id, title}), then the answer as it's written ("live",
                                  "delta", "tool", "status") and "done" (the saved reply)
POST /api/pocket/chat/retry      {"chat", "model", "actions"}: write the last answer again -> the same NDJSON
GET  /api/pocket/chat/follow?chat=&after=   NDJSON: the answer being written (the page slept or reopened), or "idle"
POST /api/pocket/chat/stop       Stop: the answer ends here (what's written so far is kept)
POST /api/pocket/chats/{id}/rename  {"title"}        POST /api/pocket/chats/{id}/delete
POST /api/pocket/chat/prefs      {"model"?, "actions"?}: remember the picker and the switch
GET  /api/pocket/chat/img/{id}   a photo sent in the chat
POST /api/pocket/chat/hear       16 kHz mono int16 PCM (application/octet-stream, from the app's mic button) -> text

Like every hub endpoint: LAN / tailnet only (server.LanOnly) and same-origin (SameOriginOnly + _post_ok)."""
import asyncio
import base64
import binascii
import json
import logging
import re

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from jarvis import pocket_chat
from routes import routes_share
import server as S

log = logging.getLogger("pocket_chat")
router = APIRouter()
_chat: pocket_chat.Chat | None = None
HEAR_MAX = 16000 * 2 * 65            # bytes: 65 s of audio (the app stops at 60 s)


def chat() -> pocket_chat.Chat:
    global _chat
    if _chat is None:
        _chat = pocket_chat.Chat(S.brain)
        try:                       # once: the old /admin conversation becomes "Hey Jarvis" chats (pocket_chat.import_voice)
            _chat.import_voice(list(getattr(S.ui, "history", []) or []))
        except Exception:
            log.exception("could not copy the old conversation into the chats")
    return _chat


chat_obj = chat           # for handlers whose query parameter is named "chat"

KEEP_DAYS = (0, 1, 7, 30, 90, 365)        # settings chats.delete_after_days: what /admin and Jarvis offer (0 = never)


def prune() -> int:
    """Delete the chats not used for settings chats.delete_after_days (0 = keep them all): when the list is opened,
    when the setting changes and once an hour (loops.chats_prune_loop)."""
    return chat().prune((S.settings.get("chats") or {}).get("delete_after_days", 0))


def _bad(text: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "text": text}, status_code=code)


async def _body(request: Request) -> dict | None:
    if not routes_share._post_ok(request):
        return None
    try:
        data = json.loads(await request.body() or b"{}")
    except (ValueError, RecursionError, ClientDisconnect):
        return None
    return data if isinstance(data, dict) else None


def _ndjson(events) -> StreamingResponse:
    async def gen():
        async for ev in events:
            yield json.dumps(ev, ensure_ascii=False) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/api/pocket/chats")
async def chats_list(request: Request, q: str = ""):
    routes_share.note_pocket(request)
    c = chat()
    try:
        prune()
    except Exception:
        log.exception("could not delete the old chats")
    return {"ok": True, "chats": c.listing(q[:200]), **c.prefs_state, "busy": c.live_chat if c.busy else None}


@router.get("/api/pocket/chat")
async def chat_get(id: str = ""):
    return chat().view(id if pocket_chat.ID_RE.fullmatch(id) else None)


def _cid(cid: str) -> str:
    if not pocket_chat.ID_RE.fullmatch(cid):
        raise ValueError("That chat isn't here any more.")
    return cid


@router.post("/api/pocket/chats/{cid}/rename")
async def chat_rename(cid: str, request: Request):
    body = await _body(request)
    if body is None or not isinstance(body.get("title"), str):
        return _bad('Send {"title": "..."}.')
    try:
        return chat().rename(_cid(cid), body["title"])
    except ValueError as e:
        return _bad(str(e), 404 if "isn't here" in str(e) else 400)


@router.post("/api/pocket/chats/{cid}/delete")
async def chat_delete(cid: str, request: Request):
    if not routes_share._post_ok(request, ""):
        return _bad("Open Sanad directly.", 403)
    try:
        return await chat().delete(_cid(cid))
    except ValueError as e:
        return _bad(str(e), 404)


@router.get("/api/pocket/chat/models")
async def chat_models():
    idle = float((S.settings.get("brain") or {}).get("idle_unload_minutes", 10) or 0)
    return {"ok": True, "models": await chat().models(), "voice": S.brain.engine_label(), "idle_minutes": idle}


@router.post("/api/pocket/chat/models/load")
async def chat_model_load(request: Request):
    """The switch next to a local model in the picker (2026-12-08, user: "a switch so I can load and unload the local
    model on my PC from my phone"). Loading can take a minute: the answer comes when it's done."""
    body = await _body(request)
    if body is None or not isinstance(body.get("key"), str) or not body["key"].strip() or len(body["key"]) > 300             or not isinstance(body.get("on"), bool):
        return _bad('Send {"key": "<Bionic model key>", "on": true}.')
    key, on = body["key"].strip(), body["on"]
    if not on and chat().answering_with(key):
        return _bad("Jarvis is answering with this model right now. Press Stop first, then unload it.", 409)
    try:
        got = await S.brain.set_loaded(key, on)
    except Exception as e:                          # Bionic went away halfway
        log.warning("load/unload %s failed: %s", key, e)
        return _bad("Bionic didn't answer. Is it still open on the PC?", 502)
    return got if got["ok"] else JSONResponse(got, status_code=400)


@router.post("/api/pocket/chat/prefs")
async def chat_prefs(request: Request):
    body = await _body(request)
    if body is None:
        return _bad('Send {"model": "...", "actions": true or false}.')
    model, actions = body.get("model"), body.get("actions")
    if model is not None and (not isinstance(model, str) or len(model) > 300):
        return _bad("Pick a model from the list.")
    if actions is not None and not isinstance(actions, bool):
        return _bad("actions must be true or false.")
    return chat().prefs(model, actions)


@router.post("/api/pocket/chat/stop")
async def chat_stop(request: Request):
    if not routes_share._post_ok(request, ""):
        return _bad("Open Sanad directly.", 403)
    return {"ok": True, "stopped": await chat().stop()}


@router.post("/api/pocket/chat")
async def chat_send(request: Request):
    routes_share.note_pocket(request)
    body = await _body(request)
    if body is None:
        return _bad('Send {"text": "...", "model": "...", "actions": false}.')
    text, model, actions = body.get("text"), body.get("model"), body.get("actions", False)
    cid = body.get("chat")
    if cid is not None and (not isinstance(cid, str) or not pocket_chat.ID_RE.fullmatch(cid)):
        cid = None                                # a chat that's gone: a new one
    image, file = body.get("image"), body.get("file")
    if not isinstance(text, str) or len(text) > pocket_chat.TEXT_MAX:
        return _bad(f"Send a message of up to {pocket_chat.TEXT_MAX} characters.")
    if not isinstance(model, str) or not model or len(model) > 300:
        return _bad("Pick a model first.")
    if not isinstance(actions, bool):
        return _bad("actions must be true or false.")
    jpeg = None
    if image is not None:
        m = re.fullmatch(r"data:image/jpeg;base64,([A-Za-z0-9+/=\s]+)", image) if isinstance(image, str) else None
        try:
            jpeg = base64.b64decode(m[1], validate=False) if m else None
        except (binascii.Error, ValueError):
            jpeg = None
        if not jpeg or not jpeg.startswith(b"\xff\xd8") or len(jpeg) > pocket_chat.IMAGE_MAX:
            return _bad("That photo couldn't be read. Try another one.")
    if file is not None:
        if (not isinstance(file, dict) or not isinstance(file.get("name"), str) or not isinstance(file.get("text"), str)
                or not file["name"].strip() or len(file["name"]) > 200):
            return _bad("That file couldn't be read.")
        if len(file["text"]) > pocket_chat.FILE_MAX:
            return _bad(f"That file is too long: up to {pocket_chat.FILE_MAX // 1000}k characters.")
        file = {"name": file["name"].strip()[:120], "text": file["text"]}
    if not text.strip() and not jpeg and not file:
        return _bad("Type a message first.")
    try:
        msg, entry = await chat().send(cid, text.strip(), model, actions, jpeg, file)
    except pocket_chat.Busy as e:
        return _bad(str(e), 409)
    except ValueError as e:
        return _bad(str(e))
    log.info("pocket chat (%s, actions %s): %r", model, "on" if actions else "off", text[:200])

    return _answer(msg, entry)


def _answer(msg: dict, entry: dict) -> StreamingResponse:
    async def events():
        yield {"type": "sent", "message": msg, "chat": {"id": entry["id"], "title": entry["title"]}}
        async for ev in chat().follow(after=msg["id"], chat_id=entry["id"]):
            yield ev
    return _ndjson(events())


@router.post("/api/pocket/chat/retry")
async def chat_retry(request: Request):
    body = await _body(request)
    if body is None or not isinstance(body.get("model"), str) or not isinstance(body.get("actions", False), bool):
        return _bad('Send {"chat": "...", "model": "...", "actions": false}.')
    try:
        cid = _cid(str(body.get("chat") or ""))
        msg = await chat().retry(cid, body["model"], body.get("actions", False))
    except pocket_chat.Busy as e:
        return _bad(str(e), 409)
    except ValueError as e:
        return _bad(str(e))
    return _answer(msg, chat().entry(cid))


@router.get("/api/pocket/chat/follow")
async def chat_follow(chat: str = "", after: str = ""):
    cid = chat if pocket_chat.ID_RE.fullmatch(chat) else None
    return _ndjson(_chat_follow(after[:20], cid))


def _chat_follow(after, cid):
    return chat_obj().follow(after=after, chat_id=cid)


@router.get("/api/pocket/chat/img/{iid}")
async def chat_img(iid: str):
    if not re.fullmatch(r"[0-9a-f]{12}", iid):
        return _bad("No such photo.", 404)
    path = pocket_chat.img_path(iid)
    if not path.is_file():
        return _bad("No such photo.", 404)
    return FileResponse(path, media_type="image/jpeg", headers=routes_share.FILE_HEADERS)


@router.post("/api/pocket/chat/hear")
async def chat_hear(request: Request):
    if not routes_share._post_ok(request, "application/octet-stream"):
        return _bad("Send the recording as application/octet-stream.", 415)
    try:
        pcm = await request.body()
    except ClientDisconnect:
        return _bad("The recording didn't arrive.")
    if not pcm or len(pcm) > HEAR_MAX:
        return _bad("Send up to 60 seconds of speech.")
    try:
        text = await asyncio.to_thread(pocket_chat.transcribe, S.voice, pcm)
    except RuntimeError as e:
        return _bad(str(e), 503)
    except Exception:
        log.exception("pocket chat: speech recognition failed")
        return _bad("Speech recognition failed on the PC. Try again.", 500)
    log.info("pocket chat heard %r", text[:200])
    return {"ok": True, "text": text}
