"""Share endpoints (2026-12-03): the shelf between the PC (/admin -> Share) and the phone (/pocket). See share.py."""
import asyncio
import ipaddress
import logging
import mimetypes
import os
import socket
import time

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

import actions
import assist
import share
from config import POCKET_APK, PORT

log = logging.getLogger("hub")
router = APIRouter()
pocket_last_seen: float | None = None
pocket_version = ""             # the app version the phone last reported (its user agent), for "why no update?"


def note_pocket(request: Request) -> None:
    """Track the Pocket WebView, which identifies itself in its user agent."""
    global pocket_last_seen, pocket_version
    for part in request.headers.get("user-agent", "").split():
        if part.startswith("SanadPocket/"):
            pocket_last_seen = time.time()
            if part[12:] != "alerts":
                pocket_version = part[12:]


def _post_ok(request: Request, kind: str = "application/json") -> bool:
    """Same rule as routes_net._post_ok (no server import here, so tests can mount this router alone): a POST from
    another website is refused (no Origin = curl / the tray; else it must be this hub's own page), and the body
    type must be the one this endpoint reads (a plain HTML form can't send it)."""
    origin = request.headers.get("origin")
    same = origin is None or origin in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}",
                                        f"http://{request.headers.get('host', '')}")
    return same and kind in request.headers.get("content-type", "")

# shown in the page (a preview); anything else always downloads. A received .html/.svg never runs in the hub's origin.
INLINE = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "video/", "audio/",
          "application/pdf", "text/plain")
FILE_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache",
                "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; media-src 'self'; "
                                           "style-src 'unsafe-inline'"}


def _bad(text: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "text": text}, status_code=code)


@router.get("/api/share")
async def share_list(request: Request):
    note_pocket(request)
    return {"ok": True, "items": await asyncio.to_thread(share.items)}


@router.get("/pocket.apk")
async def pocket_apk():
    apk = POCKET_APK
    if not apk.is_file():
        return _bad("Build Sanad Pocket first.", 404)
    return FileResponse(apk, media_type="application/vnd.android.package-archive", filename=apk.name, headers=FILE_HEADERS)


_apk_sum: dict = {"key": None, "sha256": ""}


def pocket_latest() -> dict:
    """The Sanad Pocket build this PC serves at /pocket.apk (2026-12-04, user: "make a thing so I can update it in my
    phone immediately"). android/build.ps1 gives every build a higher versionCode and writes it next to the APK
    (Sanad-Pocket.json); the app compares it with its own and offers "Update now". sha256 lets the app check the
    download before handing it to Android's installer (which also insists on the same signing key)."""
    import hashlib
    import json
    apk, info = POCKET_APK, POCKET_APK.with_suffix(".json")
    try:
        st = apk.stat()
        meta = json.loads(info.read_text(encoding="utf-8"))
        code = int(meta["version_code"])
    except (OSError, ValueError, KeyError, TypeError):
        return {"ok": False, "text": "No Sanad Pocket build on this PC yet (run android/build.ps1)."}
    key = (st.st_mtime_ns, st.st_size)
    if _apk_sum["key"] != key:
        h = hashlib.sha256()
        with open(apk, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _apk_sum.update(key=key, sha256=h.hexdigest())
    return {"ok": True, "version_code": code, "version_name": str(meta.get("version_name") or ""),
            "built": meta.get("built") or "", "size": st.st_size, "sha256": _apk_sum["sha256"], "url": "/pocket.apk"}


@router.get("/api/pocket/latest")
async def pocket_latest_route(request: Request):
    note_pocket(request)
    return await asyncio.to_thread(pocket_latest)


@router.get("/api/pocket/alerts")
async def pocket_alerts(request: Request, after: int = -1, boot: str = "", wait: float = 0):
    """Sanad Pocket's background service asks here for AI alerts (aialerts.py): a long poll that answers at once when
    there is something newer than `after`, else after `wait` seconds (≤ 55) with nothing. after < 0 = "where are we"
    (no old alerts: a phone that just started shouldn't ring for what's long gone)."""
    import aialerts
    note_pocket(request)
    aialerts.polled()                                  # a phone is there to answer Claude (routes_phone.hook_permission)
    if after < 0:
        return dict(aialerts.state(), ok=True, alerts=[])
    got = await aialerts.wait(after, boot, wait)      # off: nothing comes, but the phone still waits (no busy loop)
    return dict(aialerts.state(), ok=True, alerts=got)


@router.get("/api/share/where")
async def share_where():
    """The links to open Sanad Pocket on the phone: at home (LAN) and from anywhere (Tailscale)."""
    import ports as ports_mod
    import tailnet
    from config import PORT
    lan = await asyncio.to_thread(ports_mod.lan_ip)
    ts = await asyncio.to_thread(tailnet.self_ip)
    out = []
    if lan:
        out.append({"label": "At home (Wi-Fi)", "url": f"http://{lan}:{PORT}/pocket"})
    if ts:
        out.append({"label": "From anywhere (Tailscale)", "url": f"http://{ts}:{PORT}/pocket"})
    apk = POCKET_APK
    return {"ok": True, "links": out, "apk": apk.is_file()}


_hello_cache: dict = {"t": 0.0, "ts": None}


def tailscale_ip() -> str | None:
    """This PC's Tailscale IPv4 (a subprocess), cached for a minute: the phone's LAN scan and its health checks
    call /api/share/hello often."""
    import tailnet
    now = time.monotonic()
    if not _hello_cache["t"] or now - _hello_cache["t"] > 60:
        ip = tailnet.self_ip()
        _hello_cache.update(t=now, ts=ip if _is_tailnet(ip) else None)
    return _hello_cache["ts"]


def _is_tailnet(ip: str | None) -> bool:
    try:
        return ipaddress.ip_address(ip or "") in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


@router.get("/api/share/hello")
async def share_hello(request: Request):
    """Sanad Pocket finds the PC with this (2026-12-04): its first-run scan asks every address on the phone's Wi-Fi,
    and its health check asks the address in use. Says which app answers, the PC's name and both ways to reach it,
    so the phone remembers home (LAN) and away (Tailscale) and falls back between them. Same LAN-only rules as
    everything else (LanOnly); nothing private: /api/share/where already shows the same links."""
    import ports as ports_mod
    lan = await asyncio.to_thread(ports_mod.lan_ip)
    ts = await asyncio.to_thread(tailscale_ip)
    note_pocket(request)
    try:
        lan_ok = bool(lan) and ipaddress.ip_address(lan).is_private and not _is_tailnet(lan)
    except ValueError:
        lan_ok = False
    return {"ok": True, "app": "sanad", "api": 1, "pc": socket.gethostname()[:63],
            "lan": f"http://{lan}:{PORT}" if lan_ok else None,
            "tailscale": f"http://{ts}:{PORT}" if ts else None}


@router.post("/api/share/upload")
async def share_upload(request: Request, name: str = "", side: str = "phone"):
    if not _post_ok(request, "application/octet-stream"):
        return _bad("Forbidden", 403)
    try:
        want = int(request.headers.get("content-length") or 0)
    except ValueError:
        return _bad("Invalid upload length.")
    if not await asyncio.to_thread(share.room_for, want):
        return _bad("Not enough free space on the PC.", 507)
    try:
        dest, tmp, stream = share.reserve_upload(name)
    except ValueError:
        return _bad("Bad file name.")
    except OSError:
        return _bad("Could not start the upload.", 500)
    size = 0
    checked_at = 0
    try:
        with stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size - checked_at >= 4 * 1024 * 1024:
                    if not await asyncio.to_thread(share.room_for, len(chunk)):
                        return _bad("Not enough free space on the PC.", 507)
                    checked_at = size
                await asyncio.to_thread(stream.write, chunk)
        if not await asyncio.to_thread(share.room_for, 0):
            return _bad("Not enough free space on the PC.", 507)
        os.replace(tmp, dest)
    except Exception as e:
        log.warning("share upload %s: %r", name, e)
        return _bad("Upload failed.", 500)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    item = await asyncio.to_thread(share.added, dest, side)
    log.info("share: %s (%d bytes) from the %s", dest.name, size, item["from"])
    return {"ok": True, "item": item}


@router.post("/api/share/text")
async def share_text(request: Request):
    if not _post_ok(request):
        return _bad("Forbidden", 403)
    body = await request.json()
    try:
        item = await asyncio.to_thread(share.add_text, body.get("text", ""), body.get("side", "phone"))
    except ValueError:
        return _bad("Nothing to send.")
    log.info("share: a note (%d chars) from the %s", len(item["text"]), item["from"])
    return {"ok": True, "item": item}


@router.get("/api/share/file/{item_id}")
async def share_file(item_id: str, dl: int = 0):
    item = await asyncio.to_thread(share.get, item_id)
    p = share.path_of(item) if item else None
    if not p:
        return _bad("That file is gone.", 404)
    kind = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    inline = not dl and kind.startswith(INLINE)
    return FileResponse(p, media_type=kind if inline else "application/octet-stream", filename=p.name,
                        content_disposition_type="inline" if inline else "attachment", headers=FILE_HEADERS)


@router.post("/api/share/{cmd}")
async def share_cmd(cmd: str, request: Request):
    """delete / clear / open (on the PC) / reveal (show in folder) / copy (a note to the PC clipboard) /
    clipboard (the PC clipboard's text onto the shelf)."""
    if not _post_ok(request):
        return _bad("Forbidden", 403)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if cmd == "clear":
        n = await asyncio.to_thread(share.clear)
        return {"ok": True, "text": f"Cleared {n}."}
    if cmd == "clipboard":
        got = await asyncio.to_thread(assist.read_clipboard, share.MAX_TEXT)
        prefix = "Clipboard text: "
        if not got.startswith(prefix):
            return _bad(got)                    # "The clipboard has no text..." / "...is empty."
        item = await asyncio.to_thread(share.add_text, got[len(prefix):].split(" [cut: ")[0], "pc")
        return {"ok": True, "item": item}
    if cmd == "folder":                         # the shelf's folder in Explorer (the PC's Share tab)
        share.SHARE_DIR.mkdir(exist_ok=True)
        return {"ok": True, "text": await asyncio.to_thread(actions.open_path, str(share.SHARE_DIR))}
    item = await asyncio.to_thread(share.get, str(body.get("id", "")))
    if item is None:
        return _bad("That's not on the shelf any more.", 404)
    if cmd == "delete":
        await asyncio.to_thread(share.delete, item["id"])
        return {"ok": True}
    if cmd == "copy":
        if item.get("kind") != "text":
            return _bad("Only notes can be copied.")
        return {"ok": True, "text": await asyncio.to_thread(assist.copy_to_clipboard, item["text"])}
    p = share.path_of(item)
    if cmd in ("open", "reveal") and not p:
        return _bad("That file is gone.", 404)
    if cmd == "open":
        if share.risky(item):                   # programs and scripts are never run by a tap
            text = await asyncio.to_thread(actions.reveal_path, str(p))
            return {"ok": True, "text": "That's a program or script, so it's only shown in its folder. " + text}
        return {"ok": True, "text": await asyncio.to_thread(actions.open_path, str(p))}
    if cmd == "reveal":
        return {"ok": True, "text": await asyncio.to_thread(actions.reveal_path, str(p))}
    return _bad("Unknown command", 404)
