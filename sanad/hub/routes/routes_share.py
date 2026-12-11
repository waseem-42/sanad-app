"""Share endpoints (2026-12-03): the shelf between the PC (/admin -> Share) and the phone (/pocket). See share.py."""
import asyncio
import copy
import ipaddress
import json
import logging
import math
import mimetypes
import os
import socket
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.requests import ClientDisconnect

from pc import actions
from jarvis import assist
from drive import share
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


# ------------------------------------------------------------------ checking what pages / phones / scripts send
# (2026-12-06) Here, not in server.py: this module never imports server, so routes_admin / routes_net use these too
# and their tests (a fake `server`, a fake request with only .json()) still work. server.app answers a BadRequest
# as 4xx {"ok": false, "text": ...}; a router-only test app as {"detail": ...}.
class BadRequest(HTTPException):
    def __init__(self, text: str, status: int = 400):
        super().__init__(status_code=status, detail=text)


JSON_MAX = 8_000_000            # bytes: buttons / commands / the Brain are far smaller
_REQUIRED = object()


def parse_json(raw: bytes | str):
    """JSON that can safely go back out to the pages (no NaN / Infinity, no lone surrogates); else BadRequest."""
    try:
        data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
        pending = [data]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str):
                value.encode("utf-8")
            elif isinstance(value, float) and not math.isfinite(value):
                raise ValueError
    except (ValueError, RecursionError):        # JSONDecodeError, UnicodeDecodeError / UnicodeEncodeError, nesting
        raise BadRequest("The request isn't valid JSON.") from None
    return data


async def read_body(request, limit: int) -> bytes | None:
    """The raw body, read in chunks: None as soon as it passes `limit` bytes (never held in memory whole).
    A test's fake request with only .body() works too."""
    if not isinstance(request, Request):
        raw = await request.body()
        return None if len(raw) > limit else raw
    chunks, size = [], 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
    except ClientDisconnect:
        raise BadRequest("The request was cut off. Try again.") from None
    return b"".join(chunks)


async def json_body(request, kind: type | None = dict, *, empty=_REQUIRED, max_bytes: int | None = None):
    """The request's JSON body, checked: too big -> 413, not JSON -> 400, not a `kind` (dict by default, `list`, or
    None for anything) -> 400. No body at all -> `empty` when given (endpoints that always took that as {}), else 400.
    A test's fake request with only .json() works too."""
    if not isinstance(request, Request):
        data = await request.json()
    else:
        limit = max_bytes or JSON_MAX
        raw = await read_body(request, limit)
        if raw is None:
            raise BadRequest(f"That's too much data at once (max {limit // 1_000_000} MB).", 413)
        data = parse_json(raw) if raw.strip() else None
    if data is None:
        if empty is _REQUIRED:
            raise BadRequest("The request has no data (JSON expected).")
        return copy.deepcopy(empty)
    if kind is not None and not isinstance(data, kind):
        raise BadRequest("Expected a list." if kind is list else "Expected a JSON object.")
    return data


def check_fields(data: dict, **fields) -> None:
    """Fields that are there must have one of these types (bool is not an int here). A null counts as missing: it is
    removed, so `data.get(name, default)` gives the default like `data.get(name) or default` always did."""
    for name, expected in fields.items():
        if name in data and data[name] is None:
            del data[name]
        types = expected if isinstance(expected, tuple) else (expected,)
        if name in data and type(data[name]) not in types:
            raise BadRequest(f"Invalid value for `{name}`.")


def check_upload_name(name: str) -> None:
    """A file name from a page: never a path, a control character or a lone surrogate. Characters Windows can't keep
    (: ? * ...) are fine: every upload cleans those itself (drive.safe_name, the screensaver / adhan names)."""
    if (not isinstance(name, str) or not name.strip(" .") or any(c in "/\\" or ord(c) < 32 for c in name)
            or any(0xD800 <= ord(c) <= 0xDFFF for c in name)):
        raise BadRequest("Choose a file name without a path or special characters.")


def upload_length(request) -> int | None:
    """Content-Length of an upload: None when not sent (or a test's fake request), 400 when broken or 0."""
    headers = getattr(request, "headers", None)
    raw = headers.get("content-length") if headers is not None else None
    if raw is None:
        return None
    try:
        size = int(raw)
    except ValueError:
        raise BadRequest("Invalid upload length.") from None
    if size < 0:
        raise BadRequest("Invalid upload length.")
    if size == 0:
        raise BadRequest("The file is empty.")
    return size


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
    from aitools import aialerts
    note_pocket(request)
    aialerts.polled()                                  # a phone is there to answer Claude (routes_phone.hook_permission)
    if after < 0:
        return dict(aialerts.state(), ok=True, alerts=[])
    got = await aialerts.wait(after, boot, wait)      # off: nothing comes, but the phone still waits (no busy loop)
    return dict(aialerts.state(), ok=True, alerts=got)


@router.get("/api/share/where")
async def share_where():
    """The links to open Sanad Pocket on the phone: at home (LAN) and from anywhere (Tailscale)."""
    from net import ports as ports_mod
    from net import tailnet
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
    from net import tailnet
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
    from net import ports as ports_mod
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
    check_upload_name(name)
    want = upload_length(request)
    try:
        if not await asyncio.to_thread(share.room_for, want or 0):
            return _bad("Not enough free space on the PC.", 507)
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
                if size - checked_at >= 4 * 1024 * 1024:     # the disk is asked every 4 MB, not every chunk
                    if not await asyncio.to_thread(share.room_for, len(chunk)):
                        return _bad("Not enough free space on the PC.", 507)
                    checked_at = size
                await asyncio.to_thread(stream.write, chunk)
        if not size:
            return _bad("The file is empty.")
        if want is not None and want != size:
            return _bad("The upload length didn't match the file.")
        if not await asyncio.to_thread(share.room_for, 0):
            return _bad("Not enough free space on the PC.", 507)
        os.replace(tmp, dest)
    except ClientDisconnect:                # the phone lost Wi-Fi / the app was closed mid-upload: nothing is kept
        log.info("share upload %s: cut off after %d bytes", name, size)
        return _bad("The upload was cut off. Try again.")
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
    body = await json_body(request)
    check_fields(body, text=str, side=str)
    text, side = body.get("text", ""), body.get("side", "phone")
    try:
        item = await asyncio.to_thread(share.add_text, text, side)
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


@router.get("/api/share/download")
async def share_download(request: Request, key: str = ""):
    """/admin -> Files "Download" (2026-12-06): any Drive file (private shelf file, file with a link, phone-stored file)
    as an attachment with its real name, to the device viewing /admin. Not the public /d/ link: it never counts as a
    download there. Only keys Drive itself lists (inside DRIVE_DIR or the phone's drive folder)."""
    import re
    from urllib.parse import quote
    from drive import drive as drive_mod
    from starlette.responses import Response
    item = await asyncio.to_thread(drive_mod.own_file, key)
    if item is None:
        return _bad("That file is gone.", 404)
    name = re.sub(r'[\x00-\x1f\x7f"\/:*?<>|]', "_", item.name).strip() or "file"
    if isinstance(item, drive_mod.PhoneItem):
        r = await asyncio.to_thread(drive_mod.phone_raw, request, item.rel)
        if isinstance(r, Response):
            r.headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name)
            r.headers["X-Content-Type-Options"] = "nosniff"
        return r
    return FileResponse(item, media_type="application/octet-stream", filename=name,
                        content_disposition_type="attachment", headers=FILE_HEADERS)


@router.post("/api/share/{cmd}")
async def share_cmd(cmd: str, request: Request):
    """delete / clear / open (on the PC) / reveal (show in folder) / copy (a note to the PC clipboard) /
    clipboard (the PC clipboard's text onto the shelf)."""
    if not _post_ok(request):
        return _bad("Forbidden", 403)
    body = await json_body(request, empty={})
    if cmd == "clear":
        n = await asyncio.to_thread(share.clear)
        return {"ok": True, "text": f"Cleared {n}."}
    if cmd == "clipboard":
        got = await asyncio.to_thread(assist.read_clipboard, share.MAX_TEXT)
        prefix = "Clipboard text: "
        if not got.startswith(prefix):
            return _bad(got)                    # "The clipboard has no text..." / "...is empty."
        try:
            item = await asyncio.to_thread(share.add_text, got[len(prefix):].split(" [cut: ")[0], "pc")
        except ValueError:
            return _bad("The clipboard has no text.")
        return {"ok": True, "item": item}
    if cmd == "folder":                         # the shelf's folder in Explorer (the PC's Share tab)
        share.SHARE_DIR.mkdir(exist_ok=True)
        return {"ok": True, "text": await asyncio.to_thread(actions.open_path, str(share.SHARE_DIR))}
    item_id = body.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        return _bad("Choose an item on the shelf.")
    item = await asyncio.to_thread(share.get, item_id)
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
