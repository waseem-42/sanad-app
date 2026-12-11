"""/admin Network tab: router device blocking, open ports (UPnP), Sanad Drive (links, uploads, phone storage).
Split out of main.py (2026-11-22). Core state lives in server.py, reached as S.<name>."""
import asyncio
from phone import device
from drive import drive as drive_mod
from drive import drive_media
import logging
import math
import os
from net import ports as ports_mod
from net import router as router_mod
from drive import share
import shutil
from net import sitefilter
import subprocess
import time
from drive import tls_ip
from config import CREATE_NO_WINDOW, PORT
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

import server as S
from background import spawn, spawn_soon
from routes.routes_share import BadRequest, check_fields, check_upload_name, json_body, upload_length  # noqa: E402

log = logging.getLogger("hub")
router = APIRouter()


# ---------------------------------------------------------------- Network (router device blocking)
def _same_origin(request: Request) -> bool:
    """These endpoints change the router, so refuse requests sent from other websites."""
    origin = request.headers.get("origin")
    return origin is None or origin in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}",
                                        f"http://{request.headers.get('host', '')}")   # /admin opened by LAN IP


async def _router_call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except router_mod.NotLoggedIn:
        return JSONResponse({"ok": False, "login": True, "text": "Router session ended. Log in again."}, status_code=401)
    except Exception as e:
        log.warning("router: %r", e)
        return JSONResponse({"ok": False, "text": router_mod.error_text(e)}, status_code=502)


@router.get("/api/admin/router")
async def admin_router_state():
    if not router_mod.router.logged_in:
        return {"address": router_mod.router.address, "logged_in": False, "saved_user": await asyncio.to_thread(router_mod.saved_user)}
    return await _router_call(router_mod.router.state)


@router.post("/api/admin/router/{cmd}")
async def admin_router_cmd(cmd: str, request: Request):
    if not _same_origin(request) or "application/json" not in request.headers.get("content-type", ""):
        return JSONResponse({"ok": False, "text": "Forbidden"}, status_code=403)
    body = await json_body(request, empty={})     # no body = {} as before; broken JSON / a list = 400
    check_fields(body, address=str, saved=bool, password=str, user=str, remember=bool,
                   macs=list, name=str, label=str)
    macs = body.get("macs", [])
    if cmd in ("rename", "block", "unblock") and (not macs or not all(isinstance(m, str) for m in macs)):
        raise BadRequest("Choose at least one device.")
    r = router_mod.router
    if cmd == "address":
        try:
            value = router_mod.lan.router_address(str(body.get("address", "")))
        except ValueError as e:
            return JSONResponse({"text": str(e)}, status_code=400)
        await S.ui.router_address(value)
        return {"ok": True, "address": r.address}
    if cmd == "login":
        origin = body.get("address", r.address)
        if body.get("saved"):                       # one-click login with the saved password
            return await _router_call(r.sign_in, origin, "", None)
        if not body.get("password"):
            return JSONResponse({"ok": False, "text": "Type the router password."}, status_code=400)
        user = body.get("user") or "root"
        return await _router_call(r.sign_in, origin, user, body["password"], bool(body.get("remember")))
    if cmd == "forget":
        await asyncio.to_thread(router_mod.forget_login)
        return {"ok": True, "text": "Saved router password deleted."}
    if cmd == "logout":
        await asyncio.to_thread(r.logout)
        return {"ok": True, "text": "Logged out of the router."}
    if cmd == "rename":
        if "name" not in body:
            raise BadRequest("Provide a device name.")
        await asyncio.to_thread(router_mod.rename, macs, body["name"])
        return {"ok": True, "text": "Name saved."}
    if cmd not in ("block", "unblock"):
        return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)
    if not r.logged_in:
        return JSONResponse({"ok": False, "login": True, "text": "Log in to the router first."}, status_code=401)
    label = body.get("label", "")
    res = await _router_call(r.block, macs, label) if cmd == "block" else await _router_call(r.unblock, macs)
    if isinstance(res, JSONResponse):
        return res
    name = body.get("name") or label or "the device"
    text = f"Blocked {name}. Its Wi-Fi drops in a few seconds." if cmd == "block" else f"Unblocked {name}. It can connect again."
    await S.ui.event("network", text)
    return {"ok": True, "text": text}


# ---------------------------------------------------------------- Blocked sites (router parental control, sitefilter.py)
@router.get("/api/admin/sites")
async def admin_sites_state():
    if not router_mod.router.logged_in:
        return {"address": router_mod.router.address, "logged_in": False, "saved_user": await asyncio.to_thread(router_mod.saved_user)}
    return await sites_call(sitefilter.sites.state)


async def sites_call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except router_mod.NotLoggedIn:
        return JSONResponse({"ok": False, "login": True, "text": "Router session ended. Log in again."}, status_code=401)
    except Exception as e:
        log.warning("sites: %r", e)
        return JSONResponse({"ok": False, "text": sitefilter.error_text(e)}, status_code=502)


@router.post("/api/admin/sites/{cmd}")
async def admin_sites_cmd(cmd: str, request: Request):
    """{site, force}: block / unblock one website for every device at home (login via /api/admin/router/login)."""
    if not _same_origin(request) or "application/json" not in request.headers.get("content-type", ""):
        return JSONResponse({"ok": False, "text": "Forbidden"}, status_code=403)
    if cmd not in ("block", "unblock"):
        return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)
    body = await json_body(request)
    check_fields(body, site=str, force=bool)
    try:
        host = sitefilter.normalize(body.get("site", ""))
    except sitefilter.BadSite as e:
        return JSONResponse({"ok": False, "text": str(e)}, status_code=400)
    if not router_mod.router.logged_in:
        return JSONResponse({"ok": False, "login": True, "text": "Log in to the router first."}, status_code=401)
    warn = sitefilter.overlap_warning(host)
    if cmd == "block" and warn and not body.get("force"):
        return JSONResponse({"ok": False, "confirm": True, "site": host, "text": warn}, status_code=409)
    fn = sitefilter.sites.block if cmd == "block" else sitefilter.sites.unblock
    res = await sites_call(fn, host)
    if isinstance(res, JSONResponse):
        return res
    svc = sitefilter.service_of(host)
    name = svc["name"] if svc else sitefilter.display(host)
    if cmd == "unblock":
        text = f"Unblocked {name}."
    elif not res:
        text = f"{name} is on the website block list."
    else:
        text = f"Blocked {name} on every device at home" + (" (the website and the app)." if svc else ".")
    await S.ui.event("network", text)
    return {"ok": True, "site": host, "text": text}


# ---------------------------------------------------------------- Network: open ports (UPnP) + Sanad Drive
DRIVE_DESC = "Sanad Drive"
HTTPS_DESC = "Sanad Drive HTTPS"         # router 443 -> drive_mod.HTTPS_PORT
CHECK_DESC = "Sanad HTTPS check"         # router 80 -> the plain share port, only while Let's Encrypt checks
drive_status = {"mapped": False, "upnp_error": ""}
_https_try = {"at": 0.0, "fails": 0}


def _fsize(b: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}" if unit in ("B", "KB") else f"{b:.1f} {unit}"
        b /= 1024


_inbox_batch: dict = {}          # request name -> [files, bytes, last name]


def _inbox_received(req_name: str, file_name: str, size: int):
    """Called from the share server's thread when a file finishes; toasts once the sender pauses."""
    if not S.MAIN_LOOP:
        return

    def add():
        b = _inbox_batch.get(req_name)
        if b:
            b[0] += 1
            b[1] += size
            b[2] = file_name
            b[3].cancel()
        else:
            b = _inbox_batch[req_name] = [1, size, file_name, None]
        b[3] = S.MAIN_LOOP.call_later(4, lambda: spawn(flush(), "drive inbox note"))

    async def flush():
        b = _inbox_batch.pop(req_name, None)
        if not b:
            return
        what = f"“{b[2]}” ({_fsize(b[1])})" if b[0] == 1 else f"{b[0]} files ({_fsize(b[1])})"
        text = f"Received {what} · {req_name}"
        await S.ui.toast(text)
        await S.ui.event("drive", text)

    S.MAIN_LOOP.call_soon_threadsafe(add)


drive_mod.on_received = _inbox_received


def _drive_job_done(text: str) -> None:
    """A copy to / from the phone finished (drive worker thread)."""
    spawn_soon(S.MAIN_LOOP, lambda: S.ui.event("drive", text), "drive event")


drive_mod.on_job_done = _drive_job_done


def apply_phone_quota() -> None:
    from drive import phonestore
    v = S.settings["drive"].get("phone_gb", "auto")
    phonestore.QUOTA_AUTO = v == "auto"
    phonestore.QUOTA_ALL = v == "all"
    phonestore.ENCRYPT_CARD = bool(S.settings["drive"].get("card_encrypt", False))
    if v not in ("auto", "all"):
        phonestore.QUOTA = int(float(v) * 1024 ** 3)
    drive_mod.TRASH_DAYS = max(0, int(S.settings["drive"].get("trash_days", 30) or 0))
    drive_media.RAW_BASE = f"http://127.0.0.1:{PORT}/api/admin/drive/raw"     # ffmpeg reads phone files here


apply_phone_quota()


def _post_ok(request: Request, kind="application/json") -> bool:
    return _same_origin(request) and kind in request.headers.get("content-type", "")


def drive_apply(old_port: int | None = None):
    """Blocking: start/stop the public share server and its router forward to match settings."""
    d = S.settings["drive"]
    port = int(d.get("port", 8770))
    igd = ports_mod.igd
    try:
        if old_port and old_port != port:
            igd.delete(old_port, "TCP")
        have = {(m["port"], m["proto"]): m for m in igd.mappings()}
        m = have.get((port, "TCP"))
        if d.get("enabled", True):
            drive_mod.share.start(port)
            pc = ports_mod.lan_ip()
            if m and not m["desc"].startswith("Sanad") and m["client"] != pc:
                raise ports_mod.PortError(f"Port {port} is already forwarded to {m['client']}. Pick another port.")
            if not m or m["client"] != pc or not m["enabled"]:
                igd.add(port, "TCP", pc, DRIVE_DESC)
                log.info("drive: router forward %d/TCP -> %s", port, pc)
            drive_status.update(mapped=True, upnp_error="")
            https_apply(have)
        else:
            drive_mod.share.stop()
            https_stop(have)
            if m and m["desc"].startswith(DRIVE_DESC):
                igd.delete(port, "TCP")
            drive_status.update(mapped=False, upnp_error="")
    except ports_mod.PortError as e:
        drive_status.update(mapped=False, upnp_error=ports_mod.error_text(e))
        log.warning("drive: %s", drive_status["upnp_error"])


def https_stop(have=None):
    drive_mod.share_tls.stop()
    drive_mod.TLS.update(on=False)
    have = have if have is not None else {(m["port"], m["proto"]): m for m in ports_mod.igd.mappings()}
    m = have.get((443, "TCP"))
    if m and m["desc"] == HTTPS_DESC:
        ports_mod.igd.delete(443, "TCP")


def https_apply(have):
    """HTTPS share server + router 443 forward when a certificate for today's public IP is on disk."""
    if not S.settings["drive"].get("https", True):
        return https_stop(have)
    try:
        ip = ports_mod.public_ip()
    except Exception:
        ip = ""
    if not ip or not tls_ip.usable(ip):
        drive_mod.share_tls.stop()
        drive_mod.TLS.update(on=False)
        return
    drive_mod.share_tls.start(drive_mod.HTTPS_PORT)
    pc = ports_mod.lan_ip()
    m = have.get((443, "TCP"))
    if m and m["desc"] != HTTPS_DESC:
        drive_mod.TLS.update(on=False, error=f"Port 443 is already forwarded to {m['client']} ({m['desc']}).")
        return
    if not m or m["client"] != pc or m["internal"] != drive_mod.HTTPS_PORT or not m["enabled"]:
        ports_mod.igd.add(443, "TCP", pc, HTTPS_DESC, internal=drive_mod.HTTPS_PORT)
        log.info("drive: router forward 443/TCP -> %s:%d (HTTPS)", pc, drive_mod.HTTPS_PORT)
    info = tls_ip.cert_info()
    drive_mod.TLS.update(on=drive_mod.share_tls.running, ip=ip, until=info["not_after"].timestamp() if info else None)


def https_renew_if_needed(force=False):
    """Blocking: get a new certificate when there is none for today's IP or it ends within 3 days.
    Failures back off 10 min, 20, 40 … up to 6 h."""
    d = S.settings["drive"]
    if not (d.get("enabled", True) and d.get("https", True)):
        return
    ip = ports_mod.public_ip()
    if not ip or (not force and not tls_ip.needs_renewal(ip)):
        return
    wait = min(6 * 3600, 600 * 2 ** _https_try["fails"]) if _https_try["fails"] else 0
    if not force and time.time() - _https_try["at"] < wait:
        return
    _https_try["at"] = time.time()
    igd, pc, port = ports_mod.igd, ports_mod.lan_ip(), int(d.get("port", 8770))
    m = {(x["port"], x["proto"]): x for x in igd.mappings()}.get((80, "TCP"))
    if m and m["desc"] != CHECK_DESC:
        drive_mod.TLS.update(error=f"Port 80 is forwarded to {m['client']} ({m['desc']}); Let's Encrypt needs it "
                                   "for a few seconds to check this IP.")
        _https_try["fails"] += 1
        return
    try:
        tls_ip.renew(ip, lambda: igd.add(80, "TCP", pc, CHECK_DESC, internal=port), lambda: igd.delete(80, "TCP"))
        _https_try["fails"] = 0
        drive_mod.TLS.update(error="")
        if drive_mod.share_tls.running:
            drive_mod.share_tls.reload_cert()
        https_apply({(x["port"], x["proto"]): x for x in igd.mappings()})
    except Exception as e:
        _https_try["fails"] += 1
        drive_mod.TLS.update(error=f"HTTPS certificate: {e}")
        log.warning("drive: HTTPS certificate failed (try %d): %s", _https_try["fails"], e)


async def net_keep_loop():
    """Keep the share server + router forwards alive (router reboots drop UPnP entries)."""
    await asyncio.sleep(8)
    try:
        await asyncio.to_thread(drive_mod.start_worker)     # copies to the phone + leftovers from before
    except Exception as e:
        log.warning("drive phone worker: %r", e)
    while True:
        try:
            await asyncio.to_thread(drive_apply)
            await asyncio.to_thread(https_renew_if_needed)
            await asyncio.to_thread(ports_mod.ensure)
            await asyncio.to_thread(drive_mod.clean_parts)
            await asyncio.to_thread(drive_mod.trash_empty, True)       # what's been in the trash past its days
            await asyncio.to_thread(drive_media.clean_thumbs)
        except Exception as e:
            log.warning("net keep: %r", e)
        await asyncio.sleep(300)


def _net_err(e: Exception, code=400):
    text = ports_mod.error_text(e) if isinstance(e, ports_mod.PortError) else str(e)
    if not isinstance(e, ports_mod.PortError):
        log.warning("net: %r", e)
    return JSONResponse({"ok": False, "text": text}, status_code=code)


def _bad_type(e: TypeError):
    log.info("net: bad value from the page: %r", e)
    return JSONResponse({"ok": False, "text": "Bad request: a value has the wrong type."}, status_code=400)


def _num(value) -> float:
    """Read a days/GB number, including numbers from text inputs."""
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("That isn't a number.") from None
    if not math.isfinite(n):
        raise ValueError("That isn't a number.")
    return n


@router.get("/api/admin/ports")
async def admin_ports_state():
    try:
        res = await asyncio.to_thread(ports_mod.state)
    except Exception as e:
        return _net_err(e, 502)
    res["others"] = [m for m in res["others"] if not m["desc"].startswith(DRIVE_DESC)]
    res["drive_port"] = int(S.settings["drive"].get("port", 8770)) if S.settings["drive"].get("enabled", True) else 0
    return res


@router.post("/api/admin/ports/{cmd}")
async def admin_ports_cmd(cmd: str, request: Request):
    if not _post_ok(request):
        return JSONResponse({"ok": False, "text": "Forbidden"}, status_code=403)
    body = await json_body(request, empty={})
    check_fields(body, id=str, name=str, ports=(str, int), proto=str, target=str, firewall=bool, on=bool)
    if cmd in ("remove", "enable", "firewall", "test") and not body.get("id", "").strip():
        raise BadRequest("Choose a port rule.")
    if cmd == "enable" and "on" not in body:
        raise BadRequest("Send on as true or false.")
    P = ports_mod
    try:
        if cmd == "add":
            dport = int(S.settings["drive"].get("port", 8770))
            a, b = P.parse_ports(body.get("ports"))
            if S.settings["drive"].get("enabled", True) and a <= dport <= b and body.get("proto") != "UDP":
                raise P.PortError(f"Port {dport} is used by Sanad Drive.")
            rule = await asyncio.to_thread(P.add_rule, body.get("name"), body.get("proto"), body.get("ports"), body.get("target", ""))
            text = f"Opened {rule['name']} ({rule['start']}" + (f"-{rule['end']}" if rule["end"] != rule["start"] else "") + f" {rule['proto'].replace('BOTH', 'TCP+UDP')})."
            warn = ""
            if body.get("firewall"):
                try:
                    await asyncio.to_thread(P.firewall_allow, rule["id"])
                    text += " Windows Firewall allows it."
                except P.PortError as e:
                    warn = "Router done, but Windows Firewall wasn't changed: " + P.error_text(e)
            await S.ui.event("network", text)
            return {"ok": True, "text": text, "warn": warn, "id": rule["id"]}
        rid = str(body.get("id", ""))
        if cmd == "remove":
            rule = await asyncio.to_thread(P.remove_rule, rid)
            warn = ""
            try:
                await asyncio.to_thread(P.firewall_remove, rid, rule["proto"])
            except P.PortError as e:
                warn = "The firewall rule is still there: " + P.error_text(e)
            text = f"Closed {rule['name']}."
            await S.ui.event("network", text)
            return {"ok": True, "text": text, "warn": warn}
        if cmd == "enable":
            rule = await asyncio.to_thread(P.set_enabled, rid, bool(body.get("on")))
            return {"ok": True, "text": f"{rule['name']} {'open' if rule['enabled'] else 'closed (rule kept)'}."}
        if cmd == "firewall":
            await asyncio.to_thread(P.firewall_allow, rid)
            return {"ok": True, "text": "Windows Firewall now allows it."}
        if cmd == "test":
            rule = next((r for r in P.load_rules() if r["id"] == rid), None)
            if not rule:
                raise P.PortError("No such rule.")
            if not rule.get("enabled", True):
                raise P.PortError("Open the port rule before testing it.")
            if rule["proto"] == "UDP":
                return {"ok": True, "reachable": None, "text": "UDP can't be tested from here. Ask a friend to join."}
            ip = await asyncio.to_thread(P.public_ip)
            if not ip:
                raise P.PortError("The router’s outside address is unavailable.")
            ok = await asyncio.to_thread(P.reach_test, ip, rule["start"])
            addr = f"{ip}:{rule['start']}"
            return {"ok": True, "reachable": ok, "ip": ip,
                    "text": f"{addr} answered over TCP from your home network." if ok else
                    f"No TCP response from {addr} on your home network."}
    except (P.PortError, ValueError) as e:
        return _net_err(e)
    except TypeError as e:                  # {"ports": [80]}: a value of the wrong type from the page
        return _bad_type(e)
    except Exception as e:
        return _net_err(e, 502)
    return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)


def phonestore_ok() -> bool:
    from drive import phonestore
    return phonestore.available()


def _drive_state():
    d = S.settings["drive"]
    port = int(d.get("port", 8770))
    try:
        ip = ports_mod.public_ip()
    except Exception:
        ip = ""
    try:
        import psutil
        exe = psutil.Process().exe().lower()
    except Exception:
        exe = ""
    fwv = ports_mod.firewall_verdict(port, "TCP", exe)
    return {"enabled": bool(d.get("enabled", True)), "port": port, "public_ip": ip,
            "running": drive_mod.share.running, "error": drive_mod.share.error,
            "mapped": drive_status["mapped"], "upnp_error": drive_status["upnp_error"],
            "firewall": fwv == "allowed", "fw_blocked": fwv[8:] if fwv.startswith("blocked:") else "",
            "folder": str(drive_mod.DRIVE_DIR), "files": drive_mod.listing(ip, port),
            "inbox": str(drive_mod.INBOX_DIR), "requests": drive_mod.req_listing(ip, port),
            "free": shutil.disk_usage(drive_mod.DRIVE_DIR).free, "disk_total": shutil.disk_usage(drive_mod.DRIVE_DIR).total,
            "phone": _phone_card_state(),
            "https": {"on": drive_mod.TLS["on"], "until": drive_mod.TLS["until"], "error": drive_mod.TLS["error"],
                      "wanted": bool(d.get("https", True))},
            "jobs": drive_mod.jobs_list(),
            "trash": drive_mod.trash_listing(), "trash_days": drive_mod.TRASH_DAYS}


def set_phone_gb(value) -> str:
    """How much of the desk phone's own storage Drive may use: "auto" (half of it), "all" (all of it, room() still
    leaves INT_RESERVE free for the phone) or any GB up to this phone's size. The /admin dropdown and Jarvis's
    drive_phone_space tool both land here. Raises ValueError for a size the phone doesn't have."""
    from drive import phonestore
    v = str(value).strip().lower()
    if v in ("auto", "half"):
        S.settings["drive"]["phone_gb"] = "auto"
        S.save_settings(S.settings)
        apply_phone_quota()
        return (f"Drive may use half of this phone's storage ({phonestore.quota() / 1024 ** 3:.1f} GB), "
                "and follows the phone if you change it.")
    if v in ("all", "everything", "full", "max"):
        S.settings["drive"]["phone_gb"] = "all"
        S.save_settings(S.settings)
        apply_phone_quota()
        return "Drive may use all of the phone's own storage (it always leaves 1 GB free for the phone itself), plus the memory card."
    try:
        gb = round(float(v.replace("gb", "").strip()), 1)
    except ValueError:
        raise ValueError("Say auto, all, or a number of GB.")
    size = device.current().get("data_gb") or 1024     # this phone's storage, whatever phone it is
    if not 0 <= gb <= size:
        raise ValueError(f"Pick 0 to {size:g} GB (this phone's storage).")
    S.settings["drive"]["phone_gb"] = gb
    S.save_settings(S.settings)
    apply_phone_quota()
    return (f"Drive may use {gb:g} GB of the phone's own storage (plus the memory card)." if gb
            else "Drive won't use the phone's own storage now, only the memory card.")


def _phone_card_state():
    """The phone as Drive storage: its own storage (up to drive.phone_gb) + the microSD."""
    from drive import phonestore
    if not phonestore.available():
        return {"ok": False}
    u = phonestore.usage()
    p = device.current()
    return {"ok": True, "free": max(0, drive_mod.phone_room()), "vols": u, "gb": S.settings["drive"].get("phone_gb", "auto"),
            "auto_gb": round(phonestore.quota() / 1024 ** 3, 1), "phone": p.get("name"), "data_gb": p.get("data_gb")}


@router.get("/api/admin/drive")
async def admin_drive_state():
    return await asyncio.to_thread(_drive_state)


@router.post("/api/admin/drive/upload")
async def admin_drive_upload(request: Request, name: str = "", to: str = "pc", private: int = 0):
    """private=1 (the Files page's one drop zone, 2026-12-07): the file's link is off until Get link, and a PC file
    is on the shelf (Sanad Pocket sees it)."""
    if not _post_ok(request, "application/octet-stream"):
        return JSONResponse({"ok": False, "text": "Forbidden"}, status_code=403)
    check_upload_name(name)
    if to not in ("pc", "phone"):
        raise BadRequest("Choose PC or phone storage.")
    want = upload_length(request)
    tmp, stage_dir = None, None
    size = checked_at = 0
    try:
        limit = None
        if to == "phone":
            limit = await asyncio.to_thread(drive_mod.phone_room)
            if limit <= 0 or (want or 0) > limit:
                raise BadRequest("Not enough space on the phone.", 507)
            dest = drive_mod.stage_upload(name)
            stage_dir = dest.parent
            tmp = dest.with_name(dest.name + ".part")
            stream = tmp.open("xb")
        else:
            dest, tmp, stream = await asyncio.to_thread(share.reserve_upload, name, drive_mod.DRIVE_DIR)
        with stream:
            if not await asyncio.to_thread(share.room_for, want or 0, dest.parent):
                raise BadRequest("Not enough space on the PC.", 507)
            async for chunk in request.stream():
                size += len(chunk)
                if limit is not None and size > limit:
                    raise BadRequest("Not enough space on the phone.", 507)
                if size - checked_at >= 4 * 1024 * 1024:      # the disk is asked every 4 MB, not every chunk
                    if not await asyncio.to_thread(share.room_for, len(chunk), dest.parent):
                        raise BadRequest("Not enough space on the PC.", 507)
                    checked_at = size
                await asyncio.to_thread(stream.write, chunk)
        if not size:
            raise BadRequest("The file is empty.")
        if want is not None and want != size:
            raise BadRequest("The upload length didn't match the file.")
        os.replace(tmp, dest)
        stage_dir = None
    except ClientDisconnect:
        raise BadRequest("The upload was cut off. Try again.") from None
    except ValueError:
        raise BadRequest("Bad file name.") from None
    except OSError as e:
        log.warning("drive upload %s: %r", name, e)
        return JSONResponse({"ok": False, "text": "Upload failed."}, status_code=500)
    finally:
        try:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            if stage_dir is not None:
                stage_dir.rmdir()
        except OSError as e:
            log.warning("Couldn't clean up a partial Drive upload: %s", e.strerror)
    log.info("drive: uploaded %s (%d bytes)%s", dest.name, size, " for the phone" if to == "phone" else "")
    if to == "phone":
        drive_mod.queue_staged(dest, bool(private))
        return {"ok": True, "name": dest.name, "phone": True}
    try:
        same = await asyncio.to_thread(drive_mod.drive_same, dest)
    except OSError:
        same = ""
    if same:                               # the same file is already in Drive: not kept twice
        dest.unlink(missing_ok=True)
        log.info("drive: %s is the same as %s, not kept twice", dest.name, same)
        return {"ok": True, "name": same, "dup": True}
    if private:
        await asyncio.to_thread(share.added, dest, "pc")
    return {"ok": True, "name": dest.name}


@router.get("/api/admin/drive/raw")
async def admin_drive_raw(request: Request, rel: str = "", k: str = ""):
    """A phone file for ffmpeg on this PC (thumbnails, video dates): loopback + this run's key only."""
    import hmac
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1") or not hmac.compare_digest(k, drive_media.RAW_KEY):
        return JSONResponse({"ok": False}, status_code=403)
    try:
        clean = drive_mod.clean_sub(rel)
    except ValueError:
        clean = ""
    if not clean or clean != rel or clean.split("/")[0] not in ("drive", "inbox"):
        return JSONResponse({"ok": False}, status_code=400)
    return await asyncio.to_thread(drive_mod.phone_raw, request, clean)


@router.get("/api/admin/drive/view")
async def admin_drive_view(request: Request, key: str = "", dl: int = 0):
    """/admin's preview / download of one Drive file, also a private one (sent from the phone, no link yet).
    Same-origin /admin only (SameOriginOnly); never the public :8770 server."""
    import mimetypes
    from fastapi.responses import FileResponse
    item = await asyncio.to_thread(drive_mod.own_file, key)
    if item is None:
        return JSONResponse({"ok": False, "text": "That file is gone."}, status_code=404)
    if isinstance(item, drive_mod.PhoneItem):
        return await asyncio.to_thread(drive_mod.phone_raw, request, item.rel)
    kind = mimetypes.guess_type(item.name)[0] or "application/octet-stream"
    if kind in ("text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml"):
        kind = "text/plain"                 # never run a received page or SVG on /admin's own origin
    return FileResponse(item, media_type=kind, filename=item.name,
                        content_disposition_type="attachment" if dl else "inline",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.post("/api/admin/drive/{cmd}")
async def admin_drive_cmd(cmd: str, request: Request):
    if not _post_ok(request):
        return JSONResponse({"ok": False, "text": "Forbidden"}, status_code=403)
    body = await json_body(request, empty={})
    number = (int, float, str)
    check_fields(body, name=str, id=str, on=bool, manage=bool, keep_files=bool, pin=str, to=str, path=str,
                   days=number, max_gb=number, gb=number, port=number)
    name, rid = body.get("name", ""), body.get("id", "")
    if cmd in ("enable", "https", "link", "req-open", "req-manage") and "on" not in body:
        raise BadRequest("Send on as true or false.")
    if (cmd.startswith("req-") and cmd not in ("req-new", "req-show") or cmd in ("trash-restore", "trash-purge")) and not rid:
        raise BadRequest("Choose a shared folder or a trash item.")
    if cmd in ("link", "pin", "relink", "expiry", "delete", "move") and not name.strip():
        raise BadRequest("Provide a name.")
    for command, key in (("trash-days", "days"), ("req-expiry", "days"), ("expiry", "days"),
                         ("req-limit", "max_gb"), ("phone-gb", "gb"), ("port", "port")):
        if cmd == command and key not in body:
            raise BadRequest(f"Provide a value for `{key}`.")
    if (body.get("to") or "pc") not in ("pc", "phone"):          # "" = the page's "no choice": the PC
        raise BadRequest("Choose PC or phone storage.")
    try:
        if cmd == "https":                 # {"on": bool}: turn free HTTPS links on (gets a certificate now) or off
            on = bool(body.get("on", True))
            S.settings["drive"]["https"] = on
            S.save_settings(S.settings)
            if on:
                await asyncio.to_thread(https_renew_if_needed, True)
            await asyncio.to_thread(drive_apply)
            t = drive_mod.TLS
            if on and not t["on"]:
                raise ValueError(t["error"] or "HTTPS didn't start; see the log.")
            return {"ok": True, "text": "Links are https:// now (free Let's Encrypt certificate, renewed by itself)."
                    if on else "HTTPS off: new links are plain http:// again."}
        if cmd == "req-new":
            days, gb = _num(body.get("days", 0)), _num(body.get("max_gb", 0))
            if days < 0 or gb < 0:
                raise ValueError("Bad expiry or size limit.")
            to = "phone" if body.get("to") == "phone" else "pc"
            if to == "phone" and not await asyncio.to_thread(phonestore_ok):
                raise ValueError("The phone isn't reachable right now (unplugged?).")
            rid, r = await asyncio.to_thread(drive_mod.req_create, name.strip(), days, gb, to, body.get("manage", True) is not False,
                                             str(body.get("pin") or ""))
            await S.ui.event("drive", f"Upload link made: {r['name']}")
            return {"ok": True, "id": rid, "text": f"Upload link for “{r['name']}” is ready. Copy it and send it"
                    + (" with its password." if r.get("pin") else ".")}
        if cmd == "req-pin":
            r = await asyncio.to_thread(drive_mod.req_set, rid, pin=str(body.get("pin") or ""))
            return {"ok": True, "text": f"“{r['name']}” now needs the password {r['pin']}. Anyone already in has to type it again."
                    if r.get("pin") else f"“{r['name']}” opens without a password now."}
        if cmd == "link":                  # {"name", "on"}: a shelf file's private link on ("Get link") or off again
            on = bool(body.get("on", True))
            await asyncio.to_thread(drive_mod.set_private, name, not on)
            return {"ok": True, "text": "The link works now. Copy it and send it." if on
                    else "Private again: the link stops working until you pick Get link."}
        if cmd == "pin":
            pin = await asyncio.to_thread(drive_mod.set_pin, name, str(body.get("pin") or ""))
            return {"ok": True, "text": f"The link now needs the password {pin}." if pin else "The link opens without a password now."}
        if cmd == "req-open":
            r = await asyncio.to_thread(drive_mod.req_set, rid, open=bool(body.get("on")))
            return {"ok": True, "text": f"“{r['name']}” is open for uploads." if r["open"] else f"“{r['name']}” is closed: the link stops taking files."}
        if cmd == "req-manage":
            r = await asyncio.to_thread(drive_mod.req_set, rid, manage=bool(body.get("on")))
            return {"ok": True, "text": f"“{r['name']}”: they can see, download and delete what they sent." if r["manage"]
                    else f"“{r['name']}”: upload only, they can't see the files anymore."}
        if cmd == "req-expiry":
            r = await asyncio.to_thread(drive_mod.req_set, rid, days=_num(body.get("days")), open=True)
            return {"ok": True, "text": "Upload link expiry saved."}
        if cmd == "req-limit":
            gb = _num(body.get("max_gb"))
            if gb < 0:
                raise ValueError("Bad size limit.")
            r = await asyncio.to_thread(drive_mod.req_set, rid, max_gb=gb)
            return {"ok": True, "text": f"“{r['name']}” can now send up to {gb:g} GB." if gb else f"“{r['name']}” has no size limit now."}
        if cmd == "req-delete":
            keep = bool(body.get("keep_files"))
            await asyncio.to_thread(drive_mod.req_delete, rid, not keep)
            return {"ok": True, "text": "Link deleted. Its files are still in the folder." if keep
                    else f"Shared folder deleted. It's in the trash for {drive_mod.TRASH_DAYS} days (Restore brings the link back)."
                    if drive_mod.TRASH_DAYS else "Link deleted with its files (PC files went to the Recycle Bin)."}
        if cmd == "req-show":
            if rid and await asyncio.to_thread(drive_mod.req_on_phone, rid):
                raise ValueError("These files are on the phone (Sanad/inbox). Open the link's page to see them.")
            if rid:
                os.startfile(await asyncio.to_thread(drive_mod.req_folder, rid))
            else:
                drive_mod.INBOX_DIR.mkdir(exist_ok=True)
                os.startfile(drive_mod.INBOX_DIR)
            return {"ok": True}
        if cmd == "req-share":          # a file of a shared folder -> Drive, for a download link of its own
            r = drive_mod._rget(drive_mod._rload(), rid)
            t = await asyncio.to_thread(drive_mod.req_target, rid, r, str(body.get("path") or name))
            if isinstance(t, drive_mod.PhoneItem):
                from drive import phonestore
                final = await asyncio.to_thread(phonestore.copy, t.rel, "drive", t.name)
            else:
                dest = drive_mod.unique_path(t.name)
                await asyncio.to_thread(shutil.copy2, t, dest)
                final = dest.name
            return {"ok": True, "name": final, "text": f"Copied {final} to Files with links."}
        if cmd == "open":
            target = drive_mod.DRIVE_DIR
            if name:
                p = drive_mod.item_path(name)
                subprocess.Popen(["explorer", "/select,", str(p)], creationflags=CREATE_NO_WINDOW)  # noqa: ASYNC220 (opens Explorer and returns)
            else:
                os.startfile(target)
            return {"ok": True}
        if cmd == "phone-gb":
            return {"ok": True, "text": set_phone_gb(body.get("gb", 5))}
        if cmd == "move":
            await asyncio.to_thread(drive_mod.move, name, "phone" if body.get("to") == "phone" else "pc")
            return {"ok": True, "text": ("Moving to the phone" if body.get("to") == "phone" else "Moving to this PC")
                    + " in the background. The link stays the same."}
        if cmd == "trash-restore":
            return {"ok": True, "text": await asyncio.to_thread(drive_mod.trash_restore, rid)}
        if cmd == "trash-purge":
            await asyncio.to_thread(drive_mod.trash_purge, rid)
            return {"ok": True, "text": "Deleted for good."}
        if cmd == "trash-empty":
            n = await asyncio.to_thread(drive_mod.trash_empty)
            left = len(await asyncio.to_thread(drive_mod.trash_listing))
            return {"ok": True, "text": f"Emptied the trash ({n} item{'' if n == 1 else 's'})."
                    + (f" {left} on the phone wait until it's connected." if left else "")}
        if cmd == "trash-days":
            days = int(body.get("days") or 0)
            if not 0 <= days <= 365:
                raise ValueError("Pick 0 to 365 days.")
            S.settings["drive"]["trash_days"] = days
            S.save_settings(S.settings)
            apply_phone_quota()
            return {"ok": True, "text": f"Deleted files stay in the trash {days} days, then go for good." if days
                    else "Trash off: deleting removes at once (PC files go to the Recycle Bin)."}
        if cmd == "relink":
            await asyncio.to_thread(drive_mod.relink, name)
            return {"ok": True, "text": "New link made. The old link no longer works."}
        if cmd == "expiry":
            await asyncio.to_thread(drive_mod.set_expiry, name, _num(body.get("days")))
            return {"ok": True, "text": "Link expiry saved."}
        if cmd == "delete":
            await asyncio.to_thread(drive_mod.delete, name)
            if drive_mod.TRASH_DAYS:
                n = name[len(drive_mod.PHONE):] if drive_mod.is_phone(name) else name
                return {"ok": True, "text": f"Moved {n} to the trash ({drive_mod.TRASH_DAYS} days). Restore brings its link back."}
            if drive_mod.is_phone(name):
                return {"ok": True, "text": f"Deleted {name[len(drive_mod.PHONE):]} from the phone."}
            return {"ok": True, "text": f"Moved {name} to the Recycle Bin."}
        if cmd == "enable":
            S.settings["drive"]["enabled"] = bool(body.get("on"))
            S.save_settings(S.settings)
            await asyncio.to_thread(drive_apply)
            return {"ok": True, "text": "Sharing on." if S.settings["drive"]["enabled"] else "Sharing off: links stop working until you turn it back on."}
        if cmd == "port":
            port = int(body.get("port") or 0)
            if not 1024 <= port <= 65535 or port == PORT:
                raise ValueError("Pick a port from 1024 to 65535.")
            if any(r["start"] <= port <= r["end"] and r["proto"] != "UDP" for r in ports_mod.load_rules()):
                raise ValueError(f"Port {port} is in one of your open-port rules.")
            old = int(S.settings["drive"].get("port", 8770))
            S.settings["drive"]["port"] = port
            S.save_settings(S.settings)
            await asyncio.to_thread(drive_apply, old)
            warn = ""
            if ports_mod.fw_name(drive_mod.FW_KEY, "TCP") in ports_mod.firewall_rules(0):
                try:
                    await asyncio.to_thread(ports_mod.run_elevated_netsh,
                                            ports_mod.fw_add_commands(drive_mod.FW_KEY, "TCP", port, port, "Drive"))
                except ports_mod.PortError as e:
                    warn = "Windows Firewall still allows the old port only: " + ports_mod.error_text(e)
            return {"ok": True, "text": f"Drive now uses port {port}. Links you already sent stop working.", "warn": warn}
        if cmd == "firewall":
            port = int(S.settings["drive"].get("port", 8770))
            fixes = await asyncio.to_thread(ports_mod.block_rule_fixes, [(port, "TCP")], await asyncio.to_thread(ports_mod.listening))
            await asyncio.to_thread(ports_mod.run_elevated_netsh,
                                    fixes + ports_mod.fw_add_commands(drive_mod.FW_KEY, "TCP", port, port, "Drive"))
            if ports_mod.fw_name(drive_mod.FW_KEY, "TCP") not in ports_mod.firewall_rules(0):
                raise ports_mod.PortError("The firewall rule wasn't added (admin prompt declined?).")
            return {"ok": True, "text": "Windows Firewall now lets people download."}
        if cmd == "test":
            ip = await asyncio.to_thread(ports_mod.public_ip)
            port = int(S.settings["drive"].get("port", 8770))
            ok = await asyncio.to_thread(ports_mod.reach_test, ip, port)
            return {"ok": True, "reachable": ok, "text": f"{ip}:{port} answers through the router." if ok else
                    f"Nothing answered on {ip}:{port} from inside your network (the router may not loop back; try the link on mobile data)."}
    except KeyError:
        return JSONResponse({"ok": False, "text": "It isn't in the trash anymore." if cmd.startswith("trash-")
                             else "That file isn't in the Drive folder anymore."}, status_code=404)
    except drive_mod.PhoneError as e:
        return _net_err(ValueError(str(e)))
    except (ports_mod.PortError, ValueError, OverflowError) as e:
        return _net_err(e)
    except TypeError as e:
        return _bad_type(e)
    except Exception as e:
        return _net_err(e, 502)
    return JSONResponse({"ok": False, "text": "Unknown command"}, status_code=400)
