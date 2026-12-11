"""Sanad Remote (remote_view.py, 2026-12-04): see and control this PC from Sanad itself.

The page /remote (web/remote.*; Pocket -> Remote, a laptop's browser), /api/remote/* (sign in / out) and /ws/remote (the
picture one way, mouse + keys the other). LAN / tailnet only like every hub endpoint (server.LanOnly + SameOriginOnly)
AND signed in with the remote password (an HttpOnly cookie, remote_view.login).

/admin -> PC -> Remote: /api/admin/remote*. The password is write-only: a page can set a new one but never read it (it's
in sanad/data/remote.key; "Open the password file" opens it in Notepad on the PC). Only the PC itself or a signed-in
device may change it: otherwise anyone on the home Wi-Fi could set one and let themselves in.
"""
import asyncio
import json
import logging
import time

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from starlette.requests import ClientDisconnect

import socket

from pc import actions
from net import ports
from pc import remote_view
import server as S
from net import tailnet
from config import WEB_DIR

log = logging.getLogger("remote")
router = APIRouter()
LOOPBACK = ("127.0.0.1", "::1", "localhost")
JUNK_LIMIT = 200                       # bad messages in a row before a remote session is ended
POINTER_EVERY = 0.033                  # s between pointer updates while the picture waits


def _json_post(request: Request) -> bool:
    return "application/json" in request.headers.get("content-type", "")


def _enabled() -> bool:
    return bool(S.settings["remote"].get("enabled", True))


def _ip(conn) -> str:
    return conn.client[0] if conn.client else ""


_own = {"ips": frozenset(), "at": 0.0}


def _own_ips() -> frozenset[str]:
    """This PC's own addresses (LAN, Tailscale, any other adapter), read at most once a minute."""
    if time.monotonic() - _own["at"] > 60:
        ips = set()
        try:
            ips.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        except OSError:
            pass
        for get in (ports.lan_ip, _tailscale_ip):
            try:
                ip = get()
            except Exception:                    # a missing router / Tailscale must never break the remote page
                ip = None
            if ip:
                ips.add(ip)
        _own["ips"], _own["at"] = frozenset(ips), time.monotonic()
    return _own["ips"]


def _same_pc(conn) -> bool:
    """The viewer IS this PC (its browser, or the Sanad window): Remote would stream the screen into itself, an endless
    mirror where every click lands on the remote window (user, 2026-12-04: "I can open remote in the same PC and get
    a loop"). Loopback, or a request from one of this PC's own addresses."""
    ip = _ip(conn)
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    return ip in LOOPBACK or ip.startswith("127.") or ip in _own_ips()


def _trusted(request: Request) -> bool:
    """The PC itself, or a device signed in to Sanad Remote."""
    return _ip(request) in LOOPBACK or remote_view.device_for(request.cookies.get(remote_view.COOKIE)) is not None


_ts = {"ip": None, "at": 0.0}


def _tailscale_ip() -> str | None:
    """This PC's Tailscale address for the laptop link (asked at most once a minute: /admin polls every 5 s)."""
    if time.monotonic() - _ts["at"] > 60:
        _ts["ip"], _ts["at"] = tailnet.self_ip(), time.monotonic()
    return _ts["ip"]


def _state() -> dict:
    return {"ok": True, "enabled": _enabled(), "password_set": remote_view.password_set(),
            "tailscale": _tailscale_ip(), "sessions": remote_view.live(), "devices": remote_view.devices(),
            "fps": remote_view.FPS}


# ------------------------------------------------------------------ Sanad Remote: the page + sign in
@router.get("/remote")
async def remote_page():
    return FileResponse(WEB_DIR / "remote.html", media_type="text/html", headers={"Cache-Control": "no-cache"})


@router.get("/api/remote/me")
async def remote_me(request: Request):
    dev = remote_view.device_for(request.cookies.get(remote_view.COOKIE))
    return {"ok": True, "enabled": _enabled(), "signed_in": dev is not None, "device": (dev or {}).get("name"),
            "password_set": remote_view.password_set(), "locked_for": remote_view.locked_for(),
            "same_pc": _same_pc(request)}


@router.post("/api/remote/login")
async def remote_login(request: Request):
    if not _json_post(request):
        return JSONResponse({"ok": False, "text": "Bad request."}, status_code=400)
    if not _enabled():
        return JSONResponse({"ok": False, "text": "Remote control is off on the PC."}, status_code=403)
    try:
        body = await request.json()
    except (ValueError, ClientDisconnect):
        body = {}
    pw = body.get("password") if isinstance(body, dict) else None
    pw = str(pw)[:200] if isinstance(pw, (str, int)) and not isinstance(pw, bool) else ""   # never a list's repr
    ok, text, token = await asyncio.to_thread(remote_view.login, pw, request.headers.get("user-agent", ""),
                                              _ip(request))
    resp = JSONResponse({"ok": ok, "text": text}, status_code=200 if ok else 401)
    if ok:
        resp.set_cookie(remote_view.COOKIE, token, max_age=remote_view.TOKEN_DAYS * 86400, httponly=True,
                        samesite="strict", path="/")
        await S.ui.event("remote", f"{remote_view.device_name(request.headers.get('user-agent', ''))} signed in to "
                                   f"remote control from {_ip(request)}")
    return resp


@router.post("/api/remote/logout")
async def remote_logout(request: Request):
    if not _json_post(request):
        return JSONResponse({"ok": False, "text": "Bad request."}, status_code=400)
    dev = remote_view.device_for(request.cookies.get(remote_view.COOKIE))
    if dev:
        remote_view.forget(dev["id"])
    resp = JSONResponse({"ok": True, "text": "Signed out."})
    resp.delete_cookie(remote_view.COOKIE, path="/")
    return resp


# ------------------------------------------------------------------ Sanad Remote: the live session
@router.websocket("/ws/remote")
async def remote_ws(ws: WebSocket):
    """Server -> page: {"t":"hello"|"c"(pointer)|"msg"|"bye"} text + JPEG frames as binary. Page -> server: input
    events (remote_view.Session.handle), {"t":"cfg"} (monitor / quality), {"t":"ack"} after drawing a frame: at most
    two frames are on the way, so a slow link gets fewer frames instead of a growing delay."""
    await ws.accept()
    dev = remote_view.device_for(ws.cookies.get(remote_view.COOKIE))
    if not _enabled():
        return await ws.close(4003, "Remote control is off on the PC.")
    if dev is None:
        return await ws.close(4001, "Sign in first.")
    if _same_pc(ws):
        return await ws.close(4010, "This is the PC itself.")
    sess = remote_view.open_session(dev, _ip(ws))
    if sess is None:
        return await ws.close(4009, "Too many people are connected.")
    inflight = 0
    acked = asyncio.Event()

    last_ptr: object = "x"

    async def push_pointer():
        """The pointer goes out on its own ~30 times a second (reading it costs ~0.05 ms), not once per picture:
        it no longer jumps when a frame is slow or the link holds frames back."""
        nonlocal last_ptr
        ptr = sess.pointer()
        if ptr != last_ptr:
            last_ptr = ptr
            await ws.send_text(json.dumps({"t": "c", "p": ptr}))

    async def wait_moving(seconds: float):
        end = time.monotonic() + seconds
        while True:
            await push_pointer()
            left = end - time.monotonic()
            if left <= 0:
                return
            await asyncio.sleep(min(left, POINTER_EVERY))

    async def sender():
        nonlocal inflight
        failed = 0
        while True:
            why = sess.ended or (None if _enabled() else "Remote control was turned off on the PC.")
            if why:
                await ws.send_text(json.dumps({"t": "bye", "text": why}))
                await ws.close(4002, why[:100])
                return
            waited = 0.0
            while inflight >= 2:
                acked.clear()
                try:
                    await asyncio.wait_for(acked.wait(), POINTER_EVERY)
                except asyncio.TimeoutError:
                    waited += POINTER_EVERY
                    await push_pointer()
                    if waited >= 5:
                        inflight = 0                  # a lost ack must not freeze the picture
            t0 = time.monotonic()
            try:
                jpg = await asyncio.to_thread(sess.frame)
                failed = 0
            except Exception as e:                    # the lock screen / a UAC prompt (secure desktop), a monitor gone
                failed += 1
                if failed == 1:
                    log.info("remote: can't capture the screen: %s", e)
                    await ws.send_text(json.dumps({"t": "msg", "text": "Can't see the screen: the PC is locked or "
                                                   "showing a Windows admin prompt."}))
                await asyncio.sleep(1)
                continue
            if jpg:
                inflight += 1
                await ws.send_bytes(jpg)
            wait = (1 / remote_view.FPS if jpg else 0.08) - (time.monotonic() - t0)
            await wait_moving(max(wait, 0.005))

    task = None
    junk_in_row = 0
    ignored: set[str] = set()                         # what was logged already: once per kind and session

    def ignore(why: str) -> None:
        if why not in ignored:
            ignored.add(why)
            log.info("remote session %s: ignored %s", sess.id, why)

    try:                                              # from here on the session is always closed (finally)
        await S.ui.event("remote", f"Remote control started from {dev.get('name')} ({_ip(ws)})")
        log.info("remote session %s from %s (%s)", sess.id, dev.get("name"), _ip(ws))
        hello = {"t": "hello", "device": dev.get("name"), "monitors": await asyncio.to_thread(sess.monitors),
                 "mon": sess.mon, "presets": ["auto", *remote_view.PRESETS]}
        await ws.send_text(json.dumps(hello))
        task = asyncio.create_task(sender())
        while not task.done():
            if junk_in_row > JUNK_LIMIT:              # a page that only sends junk: end it (never a busy loop)
                log.info("remote session %s: ended after %d bad messages in a row", sess.id, junk_in_row)
                break
            recv = asyncio.create_task(ws.receive_text())   # a disconnect raises WebSocketDisconnect
            done, _ = await asyncio.wait({recv, task}, return_when=asyncio.FIRST_COMPLETED)
            if recv not in done:
                recv.cancel()
                break
            junk_in_row += 1
            try:
                raw = recv.result()
            except KeyError:                          # a binary frame (receive_text reads msg["text"]): never sent
                ignore("a binary frame")
                continue
            try:
                msg = json.loads(raw[:10000])
            except ValueError:
                ignore("a message that isn't JSON")
                continue
            if not isinstance(msg, dict):
                ignore("a message that isn't an object")
                continue
            junk_in_row = 0
            t = msg.get("t")
            try:
                if t == "ack":
                    inflight = max(0, inflight - 1)
                    acked.set()
                elif t == "cfg":
                    sess.configure(msg)
                    await ws.send_text(json.dumps({"t": "mon", "monitors": await asyncio.to_thread(sess.monitors),
                                                   "mon": sess.mon}))
                elif t == "sound":                    # the viewer's Sound button: PC audio to this page, or not
                    if msg.get("on"):
                        why = await S.pc_audio.listen(sess.id, ws.send_bytes)
                        await ws.send_text(json.dumps({"t": "sound", "on": not why, "rate": S.pc_audio.remote_rate,
                                                       "text": why}))
                        if not why:
                            await S.ui.event("remote", f"PC sound on {dev.get('name')}")
                    else:
                        await S.pc_audio.unlisten(sess.id)
                        await ws.send_text(json.dumps({"t": "sound", "on": False}))
                elif t == "bye":
                    break
                else:
                    await asyncio.to_thread(sess.handle, msg)
            except (WebSocketDisconnect, RuntimeError):   # the page is gone (RuntimeError: sending after close)
                raise
            except Exception as e:                    # {"t": "cfg", "mon": "x"}, {"t": "d", "b": []}...: skip it
                ignore(f"a bad {str(t)[:10]!r} message ({type(e).__name__})")
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if task is not None:
            task.cancel()
            if task.done() and not task.cancelled() and task.exception() is not None:
                log.info("remote session %s: sending stopped (%r)", sess.id, task.exception())
        try:
            await S.pc_audio.unlisten(sess.id)        # the sound never outlives the session
        finally:
            remote_view.close_session(sess)           # held keys / buttons let go, the viewer slot freed
        log.info("remote session %s ended", sess.id)
        await S.ui.event("remote", f"Remote control ended ({dev.get('name')})")
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect, OSError):     # already closed / the page vanished
            pass


# ------------------------------------------------------------------ /admin -> PC -> Remote
@router.get("/api/admin/remote")
async def remote_status(request: Request):
    state = await asyncio.to_thread(_state)
    state["same_pc"] = await asyncio.to_thread(_same_pc, request)   # /admin on the PC: no "Open the remote screen"
    return state


@router.post("/api/admin/remote/{cmd}")
async def remote_cmd(cmd: str, request: Request):
    if not _json_post(request):
        return JSONResponse({"ok": False, "text": "Bad request."}, status_code=400)
    try:
        body = await request.json()
    except (ValueError, ClientDisconnect):
        body = {}
    body = body if isinstance(body, dict) else {}
    if cmd in ("on", "off"):
        S.settings["remote"]["enabled"] = cmd == "on"
        S.save_settings(S.settings)
        if cmd == "off":
            remote_view.end_sessions(None, "Remote control was turned off on the PC.")
            text = "Remote control is off: nobody can connect."
        else:
            text = "Remote control is on."
    elif cmd == "password":
        if not _trusted(request):
            return JSONResponse({"ok": False, "text": "Change the password at the PC, or from a device that's "
                                 "signed in to remote control."}, status_code=403)
        pw = body.get("password") or ""
        pw = str(pw) if isinstance(pw, int) and not isinstance(pw, bool) else pw
        if not isinstance(pw, str):
            return JSONResponse({"ok": False, "text": "The password must be text."}, status_code=400)
        text = await asyncio.to_thread(remote_view.set_password, pw) if pw else await asyncio.to_thread(
            remote_view.new_password)
    elif cmd == "open-password":
        if not remote_view.password_set():
            return {"ok": False, "text": "No password yet."}
        await asyncio.to_thread(actions.open_path, str(remote_view.KEY_FILE))
        text = "Opened the password file on the PC."
    elif cmd == "forget":
        text = "Signed that device out." if remote_view.forget(str(body.get("id") or "")) else "No such device."
    elif cmd == "end":
        n = remote_view.end_sessions(None, "Ended at the PC.")
        text = f"Ended {n} session{'s' if n != 1 else ''}." if n else "Nobody is connected."
    else:
        return JSONResponse({"ok": False, "text": "Unknown command."}, status_code=404)
    return {**(await asyncio.to_thread(_state)), "text": text}

