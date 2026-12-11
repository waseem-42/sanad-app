"""Sanad Drive, The public server's routes: build_app() returns the FastAPI app that answers /d/<token> and /u/<token>/... (what the
sender sees; web/drive_upload.html is its page).

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import hmac
import json
import logging
import re
import time

from config import APP_DIR
from drive import phonestore
from drive import zipstream
from drive.phonestore import PhoneError
from drive import drive as D

log = logging.getLogger("drive")


# ---------------------------------------------------------------- public server
def build_app():
    from starlette.applications import Starlette
    from starlette.responses import FileResponse, HTMLResponse, Response
    from starlette.routing import Route

    page = ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Sanad</title><link rel="stylesheet" href="/theme.css"><style>'
            ':root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;'
            'background:var(--s-bg);color:var(--s-text);font:16px/1.5 var(--t-font);text-align:center;padding:16px}'
            'main{width:100%%;max-width:400px;padding:24px;background:var(--s-card);border:1px solid var(--s-line);'
            'border-radius:var(--t-r-card,16px)}h1{font-size:20px;margin:0 0 8px}p{color:var(--s-muted);margin:0}'
            '</style><main>%s</main></html>')
    headers = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}

    async def nothing(request):
        return HTMLResponse(page % "<h1>Link not found</h1><p>Check the link or ask the sender for a new one.</p>",
                            status_code=404, headers=headers)

    # ---- passwords: a link with "pin" asks for it once, then a cookie scoped to the link lets the browser in
    import html as html_mod
    from urllib.parse import parse_qs
    pin_headers = dict(headers, **{"Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                                   "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                                   "X-Content-Type-Options": "nosniff"})
    pin_tpl = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
               '<meta name="robots" content="noindex"><title>%(title)s</title><link rel="stylesheet" href="/theme.css"><style>'
               ':root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;'
               'background:var(--s-bg);color:var(--s-text);font:16px/1.5 var(--t-font);padding:16px}'
               'form{width:100%%;max-width:360px;background:var(--s-card);border:1px solid var(--s-line);border-radius:20px;padding:28px 22px;text-align:center}'
               '.ic{width:52px;height:52px;margin:0 auto 12px;border-radius:50%%;background:var(--s-raised);display:grid;place-items:center}'
               'svg{width:26px;height:26px;fill:none;stroke:var(--s-accent);stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}'
               'h1{font-size:20px;margin:0 0 4px;font-weight:500;letter-spacing:-.02em;overflow-wrap:anywhere}p{margin:0 0 18px;color:var(--s-muted);font-size:14px}'
               'input{width:100%%;font:inherit;font-size:20px;letter-spacing:.15em;text-align:center;padding:12px;border-radius:8px;'
               'border:1px solid var(--s-line-strong);background:var(--s-bg);color:var(--s-text);min-height:48px}'
               ':focus{outline:2px solid var(--s-accent);outline-offset:2px}'
               'button{width:100%%;margin-top:12px;font:inherit;font-weight:500;padding:12px;border:0;border-radius:8px;'
               'background:var(--s-accent);color:var(--s-on-accent);cursor:pointer;min-height:48px}'
               'button:hover{filter:brightness(1.08)}button:active{transform:translateY(1px) scale(.985)}'
               '.err{color:var(--s-bad);font-size:14px;margin:0 0 12px}.ar{direction:rtl;unicode-bidi:isolate}</style></head><body>'
               '<form method="post" autocomplete="off"><div class="ic"><svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="10" rx="2"/>'
               '<path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg></div><h1 dir="auto">%(title)s</h1>'
               '<p>This link needs a password.<br><span class="ar" lang="ar">هالرابط يبي له رقم سري.</span></p>%(msg)s'
               '<input type="password" name="pin" maxlength="%(max)d" autofocus required %(mode)s aria-label="Password"%(error_attr)s>'
               '<button type="submit">Open · افتح</button></form></body></html>')

    def client_ip(request):
        return request.client.host if request.client else "?"

    def pin_ok(request, token, pin):
        if not pin:
            return True
        want = D.pin_auth(token, pin)
        got = request.cookies.get(D.pin_cookie(token), "") or request.query_params.get("a", "")
        return bool(got) and hmac.compare_digest(got, want)

    def pin_form(title, pin, msg="", status=401):
        mode = 'inputmode="numeric"' if pin.isdigit() else ""
        return HTMLResponse(pin_tpl % {"title": html_mod.escape(title or "Sanad"), "max": D.PIN_MAX_LEN, "mode": mode,
                                       "msg": f'<div class="err" id="pin-error" role="alert">{msg}</div>' if msg else "",
                                       "error_attr": ' aria-invalid="true" aria-describedby="pin-error"' if msg else ""},
                            status_code=status, headers=pin_headers)

    def with_cookie(res, token, pin, prefix):
        res.set_cookie(D.pin_cookie(token), D.pin_auth(token, pin), max_age=30 * 86400, path=f"/{prefix}/{token}",
                       httponly=True, samesite="lax")
        return res

    async def pin_gate(request, token, pin, title, prefix):
        """None = go on. Else the password page, or (right password just typed) a redirect that sets the cookie."""
        if pin_ok(request, token, pin):
            return None
        if request.method != "POST":
            return pin_form(title, pin)
        ip = client_ip(request)
        if D.pin_blocked(token, ip):
            log.warning("drive: password attempts blocked for %s on %s %s", ip, prefix, title)
            return pin_form(title, pin, "Too many wrong tries. Wait a while and try again.<br>"
                                        '<span class="ar">دخلت الرقم غلط واجد. انتظر شوي وجرب بعدين.</span>', 429)
        body = await request.body()
        got = (parse_qs(body[:2048].decode("utf-8", "replace")).get("pin") or [""])[0].strip()
        if not hmac.compare_digest(got.encode(), pin.encode()):
            D.pin_failed(token, ip)
            log.info("drive: wrong password from %s for %s %s", ip, prefix, title)
            return pin_form(title, pin, 'Wrong password.<br><span class="ar">الرقم السري غلط.</span>')
        log.info("drive: %s opened %s %s with its password", ip, prefix, title)
        return with_cookie(Response(status_code=303, headers=dict(headers, Location=request.url.path)), token, pin, prefix)

    async def download(request):
        import asyncio
        found = await asyncio.to_thread(D.lookup, request.path_params["token"])
        if not found:
            return HTMLResponse(page % "This link has expired or the file was removed.<br>"
                                       "<span dir=\"rtl\">الرابط انتهى أو الملف انحذف.</span>",
                                status_code=404, headers=headers)
        p, _info, key = found
        gate = await pin_gate(request, request.path_params["token"], _info.get("pin", ""), p.name, "d")
        if gate:
            return gate
        if request.method == "POST":
            return Response(status_code=303, headers=dict(headers, Location=request.url.path))
        if request.query_params.get("t") == "1":                # thumbnail (pictures, videos), not counted
            return await thumb_reply(D.item_thumb, p)
        preview = request.query_params.get("p") == "1"
        if isinstance(p, D.PhoneItem):
            return await serve(request, p, None if preview else key)
        if p.is_dir():
            path, fname = await asyncio.to_thread(D.zip_for, p), p.name + ".zip"
        else:
            path, fname = p, p.name
        rng = request.headers.get("range", "")
        if request.method == "GET" and not preview and (not rng or rng.replace(" ", "").startswith("bytes=0-")):
            await asyncio.to_thread(D.count_download, p.name)
            log.info("download %s by %s", p.name, request.client.host if request.client else "?")
        if p.is_dir():
            return FileResponse(path, filename=fname, headers=headers, content_disposition_type="attachment")
        return await serve(request, p, None)

    async def phone_download(request, item, key, inline=False):
        """Stream a card file through adb, with Range support (resume / video seeking)."""
        from email.utils import formatdate
        from urllib.parse import quote
        import mimetypes
        from starlette.responses import StreamingResponse
        st = await asyncio.to_thread(phonestore.stat, item.rel)
        if not st and await asyncio.to_thread(phonestore.available, True):   # phone is there, the file isn't
            return HTMLResponse(page % "This link has expired or the file was removed.<br>"
                                       "<span dir=\"rtl\">الرابط انتهى أو الملف انحذف.</span>",
                                status_code=404, headers=headers)
        if not st:
            return HTMLResponse(page % "The file isn't reachable right now (it's kept on a phone that is offline). "
                                       "Try again later.<br><span dir=\"rtl\">الملف مو متاح الحين، جرب بعدين.</span>",
                                status_code=503, headers=headers)
        size, mtime = st
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").replace(" ", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), int(m[2]) if m[2] else size - 1
            else:
                start, end = max(0, size - int(m[2])), size - 1
            end = min(end, size - 1)
            if start > end:
                return Response(status_code=416, headers=dict(headers, **{"Content-Range": f"bytes */{size}"}))
            status = 206
        if request.method == "GET" and start == 0 and key:
            await asyncio.to_thread(D.count_download, key)
            log.info("download %s (phone) by %s", item.name, request.client.host if request.client else "?")
        q = quote(item.name)
        kind = "inline" if inline else "attachment"
        disp = f"{kind}; filename*=utf-8''{q}" if q != item.name else f'{kind}; filename="{item.name}"'
        h = dict(headers, **{"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": disp, "Last-Modified": formatdate(mtime, usegmt=True)})
        if status == 206:
            h["Content-Range"] = f"bytes {start}-{end}/{size}"
        mt = mimetypes.guess_type(item.name)[0] or "application/octet-stream"
        if request.method == "HEAD" or size == 0:
            return Response(status_code=status, headers=h, media_type=mt)
        return StreamingResponse(phonestore.stream(item.rel, start, end - start + 1), status_code=status,
                                 headers=h, media_type=mt)

    async def serve(request, t, key):
        """Download (attachment). ?inline=1 shows a PDF in the page's viewer instead (only PDFs: anything that
        could run script in our origin stays an attachment; images/video/audio/text previews don't need it)."""
        inline = request.query_params.get("inline") == "1" and t.name.lower().endswith(".pdf")
        if isinstance(t, D.PhoneItem):
            return await phone_download(request, t, key, inline)
        return FileResponse(t, filename=t.name, headers=dict(headers, **{"X-Content-Type-Options": "nosniff"}),
                            content_disposition_type="inline" if inline else "attachment")

    async def robots(request):
        return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")

    # the shared look (web/theme.css + its local fonts) for the upload and password pages: a fixed list of files,
    # nothing else of web/ is reachable from here
    theme_files = {"theme.css": "text/css; charset=utf-8", "fonts/reddit-sans-latin.woff2": "font/woff2",
                   "fonts/reddit-sans-latin-ext.woff2": "font/woff2", "fonts/jetbrains-mono-latin.woff2": "font/woff2",
                   "fonts/baloo-bhaijaan-2-latin-700.woff2": "font/woff2",     # the Cloud identity (2026-12-03)
                   "fonts/ibm-plex-sans-arabic-400.woff2": "font/woff2", "fonts/ibm-plex-sans-arabic-600.woff2": "font/woff2",
                   # the cloud mark on the shared-folder page (tab icon + the logo tile), drawn by brand.py
                   "brand/icon-32.png": "image/png", "brand/icon-64.png": "image/png", "brand/icon-180.png": "image/png"}

    async def theme_file(request):
        rel = request.url.path.lstrip("/")
        kind = theme_files.get(rel)
        fn = APP_DIR / "web" / rel
        if not kind or not fn.is_file():
            return await nothing(request)
        cache = "public, max-age=2592000" if rel.startswith(("fonts/", "brand/")) else "no-cache"
        return FileResponse(fn, media_type=kind, headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})

    thumb_headers = dict(headers, **{"Cache-Control": "private, max-age=604800", "X-Content-Type-Options": "nosniff"})

    async def thumb_reply(fn, *args):
        """A small JPEG (made now if needed), or 404 so the page shows its plain file tile."""
        try:
            t = await asyncio.to_thread(fn, *args)
        except (KeyError, ValueError):
            t = None
        except PhoneError:
            return Response(status_code=503, headers=headers)
        if not t:
            return Response(status_code=404, headers=headers)
        return FileResponse(t, media_type="image/jpeg", headers=thumb_headers)

    # ---- upload requests: /u/<token> page, /u/<token>/put chunks
    import asyncio
    from starlette.requests import ClientDisconnect
    from starlette.responses import JSONResponse

    gone = ("This upload link is closed or has expired.<br>"
            "<span dir=\"rtl\">رابط الرفع مقفل أو انتهى.</span>")
    up_headers = dict(headers, **{"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                                  "style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; img-src 'self' data: blob:; media-src 'self'; "
                                  "frame-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
                                  "X-Content-Type-Options": "nosniff"})
    busy = set()                       # upload ids being written right now

    def err(code, status, **kw):
        return JSONResponse(dict(ok=False, err=code, **kw), status_code=status, headers=headers)

    async def upload_page(request):
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"], True)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        token = request.path_params["token"]
        gate = await pin_gate(request, token, r.get("pin", ""), r["name"], "u")
        if gate:
            return gate
        if request.method == "POST" or (r.get("pin") and request.query_params.get("a")):
            # a re-post, or /admin's "Open" (?a=): set the cookie and land on the clean URL
            res = Response(status_code=303, headers=dict(headers, Location=request.url.path))
            return with_cookie(res, token, r["pin"], "u") if r.get("pin") else res
        live = D.req_live(r)
        left = await asyncio.to_thread(D.req_left, rid, r) if live else 0
        disk = await asyncio.to_thread(D.disk_left, r) if live else 0
        cfg = {"title": r["name"], "left": disk if left < 0 else min(left, disk), "chunk": 8 * 1024 * 1024,
               "manage": bool(r.get("manage")), "open": live, "limited": left >= 0}
        html_text = (APP_DIR / "web" / "drive_upload.html").read_text(encoding="utf-8")
        html_text = html_text.replace("/*CFG*/null", json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/"))
        return HTMLResponse(html_text, headers=up_headers)

    async def manage_lookup(request, closed_ok=True):
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"], closed_ok)
        if not found or not found[1].get("manage"):
            return None
        if not pin_ok(request, request.path_params["token"], found[1].get("pin", "")):
            return "pin"
        return found

    async def space_left(rid, r):
        if not D.req_live(r):
            return -1
        left = await asyncio.to_thread(D.req_left, rid, r)
        disk = await asyncio.to_thread(D.disk_left, r)
        return disk if left < 0 else min(left, disk)

    async def upload_files(request):
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        try:
            sub = D.clean_sub(request.query_params.get("path", ""))
            folders, files = await asyncio.to_thread(D.req_list, rid, r, sub)
        except (KeyError, ValueError):
            return err("nofolder", 404)
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "path": sub, "folders": folders, "files": files, "open": D.req_live(r),
                             "left": await space_left(rid, r)}, headers=headers)

    async def upload_get(request):
        found = await manage_lookup(request)
        if found == "pin":
            return HTMLResponse(page % "This link needs its password: open the link first.<br>"
                                       '<span dir="rtl">هالرابط يبي له رقم سري، افتح الرابط أول.</span>',
                                status_code=401, headers=headers)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        try:
            t = await asyncio.to_thread(D.req_target, rid, r, request.path_params["name"])
        except (KeyError, ValueError):
            return HTMLResponse(page % "This file was deleted.<br><span dir=\"rtl\">الملف انحذف.</span>",
                                status_code=404, headers=headers)
        except PhoneError:
            return HTMLResponse(page % "The file isn't reachable right now. Try again later.<br>"
                                       "<span dir=\"rtl\">الملف مو متاح الحين، جرب بعدين.</span>", status_code=503, headers=headers)
        return await serve(request, t, None)

    async def upload_mkdir(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)          # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        q = request.query_params
        try:
            name = await asyncio.to_thread(D.req_mkdir, rid, q.get("path", ""), q.get("name", ""))
        except (KeyError, ValueError):
            return err("bad", 400)
        except PhoneError:
            return err("offline", 503)
        except OSError as e:
            log.warning("inbox mkdir: %r", e)
            return err("server", 500)
        return JSONResponse({"ok": True, "name": name}, headers=headers)

    async def upload_color(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)          # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        q = request.query_params
        try:
            color = await asyncio.to_thread(D.req_color, found[0], q.get("path", ""), q.get("color", ""))
        except ValueError:
            return err("bad", 400)
        except KeyError:
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "color": color}, headers=headers)

    async def upload_del(request):
        if request.headers.get("x-sanad") != "1":       # a plain cross-site form can't set it
            return err("bad", 400)
        found = await manage_lookup(request, False)      # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        rid, r = found
        q = request.query_params
        try:
            tid = await asyncio.to_thread(D.req_remove, rid, q.get("path") or q.get("name", ""))
        except (KeyError, ValueError):
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        r = (await asyncio.to_thread(D._rload)).get(rid, r)
        return JSONResponse({"ok": True, "left": await space_left(rid, r), "undo": tid}, headers=headers)

    async def upload_zip(request):
        """A folder (or the whole shared folder) as one .zip, made while it downloads (zipstream)."""
        from urllib.parse import quote
        from starlette.responses import StreamingResponse
        found = await manage_lookup(request)
        if found == "pin":
            return HTMLResponse(page % "This link needs its password: open the link first.<br>"
                                       '<span dir="rtl">هالرابط يبي له رقم سري، افتح الرابط أول.</span>',
                                status_code=401, headers=headers)
        if not found:
            return HTMLResponse(page % gone, status_code=404, headers=headers)
        rid, r = found
        try:
            fname, entries = await asyncio.to_thread(D.req_zip, rid, r, request.query_params.get("path", ""))
        except (KeyError, ValueError):
            return HTMLResponse(page % "This folder is empty or was deleted.<br>"
                                       '<span dir="rtl">المجلد فاضي أو انحذف.</span>', status_code=404, headers=headers)
        except PhoneError:
            return HTMLResponse(page % "The files aren't reachable right now. Try again later.<br>"
                                       "<span dir=\"rtl\">الملفات مو متاحة الحين، جرب بعدين.</span>",
                                status_code=503, headers=headers)
        size = zipstream.total(entries)
        log.info("zip download %s (%d files, %d bytes) by %s", fname, len(entries), size, client_ip(request))
        q = quote(fname)
        h = dict(headers, **{"Content-Length": str(size), "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": f"attachment; filename*=utf-8''{q}" if q != fname
                             else f'attachment; filename="{fname}"'})
        if request.method == "HEAD":
            return Response(headers=h, media_type="application/zip")
        return StreamingResponse(zipstream.stream(entries), headers=h, media_type="application/zip")

    async def upload_thumb(request):
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        return await thumb_reply(D.req_thumb, found[0], found[1], request.path_params["name"],
                                 request.query_params.get("big") == "1")

    async def upload_photos(request):
        """Every picture and video in the shared folder (sub-folders too), with the day it was taken."""
        found = await manage_lookup(request)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        try:
            items, pending = await asyncio.to_thread(D.req_media, found[0], found[1])
        except PhoneError:
            return err("offline", 503)
        return JSONResponse({"ok": True, "items": items, "pending": pending}, headers=headers)

    async def upload_has(request):
        """Before sending: which of these files (size + quick hash) are already in the folder?"""
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        try:
            body = json.loads((await request.body())[:65536] or b"{}")
            ask = [(int(x["size"]), str(x["q"])) for x in body.get("files", [])[:100]]
        except (ValueError, KeyError, TypeError):
            return err("bad", 400)
        if any(s < 0 or not re.fullmatch(r"[0-9a-f]{64}", q) for s, q in ask):
            return err("bad", 400)

        def check():
            out = []
            for s, q in ask:
                hit = D.req_same(rid, r, s, quick=q) if s else ""
                out.append(hit if not hit or r.get("manage") else "*")   # upload-only links: no names
            return out
        try:
            have = await asyncio.to_thread(check)
        except PhoneError:
            have = [""] * len(ask)
        return JSONResponse({"ok": True, "have": have}, headers=headers)

    async def upload_trash(request):
        """What was deleted from this shared folder and can still be put back."""
        found = await manage_lookup(request, False)
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        items = await asyncio.to_thread(D.trash_of, found[0])
        return JSONResponse({"ok": True, "items": [{k: x[k] for k in ("id", "name", "path", "dir", "size", "count", "deleted", "purge_at")}
                                                   for x in items]}, headers=headers)

    async def upload_restore(request):
        if request.headers.get("x-sanad") != "1":
            return err("bad", 400)
        found = await manage_lookup(request, False)      # open links only
        if found == "pin":
            return err("pin", 401)
        if not found:
            return err("gone", 404)
        tid = request.query_params.get("id", "")
        if not re.fullmatch(r"[0-9a-f]{12}", tid):
            return err("bad", 400)
        try:
            await asyncio.to_thread(D.trash_restore, tid, found[0])
        except KeyError:
            return err("missing", 404)
        except PhoneError:
            return err("offline", 503)
        except (ValueError, OSError) as e:
            log.warning("inbox restore: %r", e)
            return err("server", 500)
        r = (await asyncio.to_thread(D._rload)).get(found[0], found[1])
        return JSONResponse({"ok": True, "left": await space_left(found[0], r)}, headers=headers)

    async def upload_left(request):
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        left = await asyncio.to_thread(D.req_left, rid, r)
        disk = await asyncio.to_thread(D.disk_left, r)
        return JSONResponse({"ok": True, "left": disk if left < 0 else min(left, disk)}, headers=headers)

    async def upload_partial(request):
        """GET: unfinished uploads of this link (the page offers to carry on). POST ?id=: forget one."""
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        if request.method == "POST":
            uid = request.query_params.get("id", "")
            if request.headers.get("x-sanad") != "1" or not re.fullmatch(r"[0-9a-f]{16,40}", uid):
                return err("bad", 400)
            if uid in busy:
                return err("busy", 429)
            part = D.PARTS_DIR / f"{rid}_{uid}.part"
            part.unlink(missing_ok=True)
            D.part_meta(part).unlink(missing_ok=True)
            log.info("inbox: %s: an unfinished upload was dropped by the sender", r["name"])
            return JSONResponse({"ok": True}, headers=headers)
        items = [x for x in await asyncio.to_thread(D.partials, rid) if x["id"] not in busy]
        return JSONResponse({"ok": True, "items": items}, headers=headers)

    async def upload_put(request):
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"])
        if not found:
            return err("gone", 404)
        rid, r = found
        if not pin_ok(request, request.path_params["token"], r.get("pin", "")):
            return err("pin", 401)
        q = request.query_params
        uid = q.get("id", "")
        try:
            name = D.safe_name(q.get("name"))
            sub = D.clean_sub(q.get("path", "")) if found[1].get("manage") else ""
            offset, total = int(q.get("offset", "")), int(q.get("total", ""))
        except ValueError:
            return err("bad", 400)
        if not re.fullmatch(r"[0-9a-f]{16,40}", uid) or offset < 0 or total < 0 or offset > total:
            return err("bad", 400)
        if uid in busy:
            return err("busy", 429)
        busy.add(uid)            # before any await: two requests with one id must not both get in
        got, buf = 0, bytearray()
        try:
            D.PARTS_DIR.mkdir(parents=True, exist_ok=True)
            part = D.PARTS_DIR / f"{rid}_{uid}.part"
            have = part.stat().st_size if part.exists() else 0
            if offset != have:
                return err("offset", 409, have=have)
            claimed = None
            if offset:
                try:
                    claimed = int(json.loads(D.part_meta(part).read_text(encoding="utf-8"))["total"])
                except (OSError, ValueError, KeyError, TypeError):
                    claimed = None
            if claimed is not None and claimed != total:
                # a resumed upload keeps the size it reserved, so nobody can claim 1 MB and then send 100 GB
                return err("bad", 400, have=have)
            if claimed is None:
                held = await asyncio.to_thread(D.reserve_part, rid, r, part, name, sub, total)
                if held and held[0] == "quota":
                    log.info("inbox: %s: %s (%d bytes) waits, the link is out of space (%d left)", r["name"], name, total, held[1])
                    return err("quota", 413, left=held[1])
                if held:
                    log.warning("inbox: %s: no disk space for %s (%d bytes)", r["name"], name, total)
                    return err("disk", 507)
            with open(part, "ab") as f:  # noqa: ASYNC230 (opening is instant; writes go to a thread)
                try:
                    async for chunk in request.stream():
                        got += len(chunk)
                        if got > D.CHUNK_MAX or offset + got > total:
                            break
                        buf += chunk
                        if len(buf) >= 1024 * 1024:
                            await asyncio.to_thread(f.write, bytes(buf))
                            buf.clear()
                except ClientDisconnect:
                    pass                 # keep what arrived; the page resumes from there
                if buf and got <= D.CHUNK_MAX and offset + got <= total:
                    await asyncio.to_thread(f.write, bytes(buf))
            if got > D.CHUNK_MAX or offset + got > total:
                if offset:
                    with open(part, "r+b") as f:  # noqa: ASYNC230 (a small truncate)
                        f.truncate(offset)
                else:
                    part.unlink()
                    D.part_meta(part).unlink(missing_ok=True)
                return err("bad", 400, have=offset)
            have = part.stat().st_size
            if have < total:
                return JSONResponse({"ok": True, "have": have}, headers=headers)
            host = request.client.host if request.client else ""
            try:
                dup = await asyncio.to_thread(D.req_dup_of_part, rid, part)
            except (OSError, PhoneError) as e:
                log.info("inbox: same-file check: %r", e)
                dup = ""
            if dup and q.get("dup") != "keep":                 # identical file already there: not kept twice
                part.unlink(missing_ok=True)
                D.part_meta(part).unlink(missing_ok=True)
                log.info("inbox: %s: %s from %s is already there as %s, not kept twice", r["name"], name, host or "?", dup)
                return JSONResponse({"ok": True, "have": have, "done": True, "dup": dup if r.get("manage") else "*",
                                     "name": dup.rpartition("/")[2] if r.get("manage") else name}, headers=headers)
            final = await asyncio.to_thread(D.req_finish, rid, part, name, host, sub)
            D.part_meta(part).unlink(missing_ok=True)
            return JSONResponse({"ok": True, "have": have, "done": True, "name": final}, headers=headers)
        except KeyError:
            return err("gone", 404)
        except OSError as e:
            log.warning("inbox upload %s: %r", name, e)
            return err("server", 500)
        finally:
            busy.discard(uid)

    reports: dict = {}                 # ip -> [times]: at most 30 reports an hour from one sender

    async def upload_report(request):
        """The page says why a file couldn't be sent (the browser couldn't read it, retries ran out, ...).
        Those failures never reach /put, so without this the log shows nothing."""
        found = await asyncio.to_thread(D.req_lookup, request.path_params["token"], True)
        if not found or not pin_ok(request, request.path_params["token"], found[1].get("pin", "")):
            return err("gone", 404)
        ip, now = client_ip(request), time.time()
        recent = [t for t in reports.get(ip, []) if now - t < 3600]
        if len(recent) >= 30:
            return err("busy", 429)
        reports[ip] = recent + [now]
        if len(reports) > 2000:
            reports.clear()
        try:
            body = json.loads((await request.body())[:4096] or b"{}")
        except ValueError:
            return err("bad", 400)

        def clip(v, n):
            return re.sub(r"[\x00-\x1f]", " ", str(v if v is not None else ""))[:n]
        log.warning("inbox: %s: %s couldn't send %s (%s bytes): %s | %s", found[1]["name"], ip, clip(body.get("name"), 200),
                    clip(body.get("size"), 20), clip(body.get("why"), 300), clip(request.headers.get("user-agent"), 160))
        return JSONResponse({"ok": True}, headers=headers)

    return Starlette(routes=[Route("/d/{token}", download, methods=["GET", "HEAD", "POST"]),
                             Route("/d/{token}/{name:path}", download, methods=["GET", "HEAD", "POST"]),
                             Route("/u/{token}", upload_page, methods=["GET", "HEAD", "POST"]),
                             Route("/u/{token}/report", upload_report, methods=["POST"]),
                             Route("/u/{token}/put", upload_put, methods=["POST"]),
                             Route("/u/{token}/left", upload_left, methods=["GET"]),
                             Route("/u/{token}/partial", upload_partial, methods=["GET", "POST"]),
                             Route("/u/{token}/files", upload_files, methods=["GET"]),
                             Route("/u/{token}/f/{name:path}", upload_get, methods=["GET", "HEAD"]),
                             Route("/u/{token}/del", upload_del, methods=["POST"]),
                             Route("/u/{token}/mkdir", upload_mkdir, methods=["POST"]),
                             Route("/u/{token}/color", upload_color, methods=["POST"]),
                             Route("/u/{token}/t/{name:path}", upload_thumb, methods=["GET"]),
                             Route("/u/{token}/zip", upload_zip, methods=["GET", "HEAD"]),
                             Route("/u/{token}/photos", upload_photos, methods=["GET"]),
                             Route("/u/{token}/has", upload_has, methods=["POST"]),
                             Route("/u/{token}/trash", upload_trash, methods=["GET"]),
                             Route("/u/{token}/restore", upload_restore, methods=["POST"]),
                             Route("/robots.txt", robots),
                             Route("/theme.css", theme_file, methods=["GET", "HEAD"]),
                             Route("/fonts/{name}", theme_file, methods=["GET", "HEAD"]),
                             Route("/brand/{name}", theme_file, methods=["GET", "HEAD"]),
                             Route("/{rest:path}", nothing, methods=["GET", "HEAD", "POST"])])
