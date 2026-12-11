"""Sanad Drive, ShareServer (the public server's thread, HTTP or HTTPS), HttpFront (plain-HTTP port: ACME check + redirect to https),
the public link / base URL helpers and the /admin listing.

Split out of drive.py (review step 3.3). drive.py is still the public face (`drive.X` works for every name here);
shared state and constants live in drive.py and are reached as D.<name> at call time (never a copy), so tests
that patch `drive.X` still apply. Import `drive`, not this module."""
import logging
import threading
import time

from drive import drive as D

log = logging.getLogger("drive")


def quiet_resets(loop, context) -> None:
    """Windows Proactor logs a full traceback when a client drops its socket first (phone page reload, hook curl
    timing out, a visitor closing a download): `_call_connection_lost` -> ConnectionResetError 10054. Harmless, so
    skip it; log everything else. Set on the hub's loop (server.lifespan) and on each Drive server's own loop:
    hub.log had 450+ of these tracebacks, all from the Drive threads, until 2026-12-04."""
    if isinstance(context.get("exception"), ConnectionResetError) and "_call_connection_lost" in str(context.get("handle", "")):
        return
    loop.default_exception_handler(context)


class ShareServer:
    def __init__(self, https=False):
        self.server = None
        self.thread = None
        self.port = 0
        self.error = ""
        self.https = https                  # serve with sanad/data/drive_tls/cert.pem + key.pem

    @property
    def running(self):
        return bool(self.server and self.thread and self.thread.is_alive() and self.server.started)

    def start(self, port):
        import uvicorn
        if self.running and self.port == port:
            return
        self.stop()
        self.port, self.error = port, ""
        from drive import tls_ip
        tls = {"ssl_certfile": str(tls_ip.DIR / "cert.pem"), "ssl_keyfile": str(tls_ip.DIR / "key.pem")} if self.https else {}
        cfg = uvicorn.Config(D.build_app() if self.https else D.HttpFront(D.build_app()), host="0.0.0.0", port=port,
                             log_level="warning", access_log=False, server_header=False, proxy_headers=False,
                             timeout_keep_alive=10, **tls)
        self.server = uvicorn.Server(cfg)
        serve = self.server.serve

        async def quiet_serve(sockets=None):     # this thread's own loop: skip the harmless reset tracebacks too
            import asyncio
            asyncio.get_running_loop().set_exception_handler(D.quiet_resets)
            await serve(sockets=sockets)
        self.server.serve = quiet_serve

        def run():
            try:
                self.server.run()
            except BaseException as e:   # bind failure exits via SystemExit
                self.error = f"Couldn't start on port {port}: {e!r}"
            if not self.server.started and not self.error:
                self.error = f"Port {port} is busy (another program uses it)."
            if self.error:
                log.warning("share server: %s", self.error)

        self.thread = threading.Thread(target=run, name="drive-share", daemon=True)
        self.thread.start()
        for _ in range(40):
            if self.server.started or not self.thread.is_alive():
                break
            time.sleep(0.1)
        if self.server.started:
            log.info("share server listening on 0.0.0.0:%d%s", port, " (HTTPS)" if self.https else "")

    def reload_cert(self):
        """New certificate on disk (renewal): new connections use it, open downloads carry on."""
        from drive import tls_ip
        ctx = self.server and getattr(self.server.config, "ssl", None)
        if ctx:
            ctx.load_cert_chain(str(tls_ip.DIR / "cert.pem"), str(tls_ip.DIR / "key.pem"))
            log.info("share server: HTTPS certificate reloaded")

    def stop(self):
        if self.server:
            self.server.should_exit = True
            if self.thread:
                self.thread.join(timeout=5)
            log.info("share server stopped")
        self.server = None
        self.thread = None


def link(public_ip, port, token, name):
    return f"{D.public_base(public_ip, port)}/d/{token}" if public_ip else ""


def public_base(public_ip, port):
    """https://<ip> when HTTPS is on for this IP, else the plain http://<ip>:<port>."""
    if D.TLS["on"] and public_ip and public_ip == D.TLS["ip"]:
        return f"https://{public_ip}"
    return f"http://{public_ip}:{port}"


def _private(host):
    import ipaddress
    try:
        a = ipaddress.ip_address(host)
        return a.is_private or a.is_loopback
    except ValueError:
        return False


class HttpFront:
    """The plain-HTTP share port: answers Let's Encrypt's http-01 check (tls_ip.pending, router 80 -> here while a
    check runs) and, once HTTPS is on, sends visitors from outside to the https:// address of the same path (old
    http links keep working). LAN/loopback (the /admin previews) still get the files over plain HTTP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path.startswith("/.well-known/acme-challenge/"):
            from drive import tls_ip
            body = tls_ip.pending.get(path.rsplit("/", 1)[-1], "").encode()
            await send({"type": "http.response.start", "status": 200 if body else 404,
                        "headers": [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode())]})
            return await send({"type": "http.response.body", "body": body})
        client = (scope.get("client") or ("", 0))[0]
        if D.TLS["on"] and D.TLS["ip"] and not D._private(client):
            qs = scope.get("query_string", b"").decode("latin-1")
            loc = f"https://{D.TLS['ip']}{path}" + (f"?{qs}" if qs else "")
            await send({"type": "http.response.start", "status": 308,
                        "headers": [(b"location", loc.encode("latin-1", "replace")), (b"content-length", b"0")]})
            return await send({"type": "http.response.body", "body": b""})
        return await self.app(scope, receive, send)


def listing(public_ip, port):
    items, phone_files, links = D.sync()
    out = []
    for f in phone_files or []:
        key = D.PHONE + f["name"]
        info = links.get(key, {})
        exp = info.get("expires", 0)
        out.append({"key": key, "name": f["name"], "where": "phone", "vol": f.get("vol", ""), "dir": False, "size": f["size"], "mtime": f["mtime"],
                    "url": D.link(public_ip, port, info.get("token", ""), f["name"]),
                    "local": f"http://127.0.0.1:{port}/d/{info.get('token', '')}",
                    "downloads": info.get("downloads", 0), "last": info.get("last", 0),
                    "pin": info.get("pin", ""), "auth": D.pin_auth(info.get("token", ""), info.get("pin", "")),
                    "expires": exp, "expired": bool(exp and time.time() > exp), "moving": key in D.jobs,
                    "off": bool(info.get("off"))})
    for p in items:
        info = links.get(p.name, {})
        is_dir = p.is_dir()
        try:
            st = p.stat()
            size = D._dir_size(p) if is_dir else st.st_size
        except OSError:
            continue
        exp = info.get("expires", 0)
        out.append({"key": p.name, "name": p.name, "where": "pc", "moving": p.name in D.jobs,
                    "dir": is_dir, "size": size, "mtime": int(st.st_mtime),
                    "url": D.link(public_ip, port, info.get("token", ""), p.name),
                    "local": f"http://127.0.0.1:{port}/d/{info.get('token', '')}",
                    "downloads": info.get("downloads", 0), "last": info.get("last", 0),
                    "pin": info.get("pin", ""), "auth": D.pin_auth(info.get("token", ""), info.get("pin", "")),
                    "expires": exp, "expired": bool(exp and time.time() > exp), "off": bool(info.get("off"))})
    try:                                    # the Share shelf's side of each file: who sent it, its shelf id
        from drive import share
        shelf = {i["name"]: i for i in share.items() if i.get("kind") == "file"}
    except Exception:
        shelf = {}
    for f in out:
        s = shelf.get(f["key"])
        f["from"], f["sid"] = (s.get("from", "pc"), s.get("id", "")) if s else ("pc", "")
    out.sort(key=lambda f: f["mtime"], reverse=True)
    return out
