"""Wi-Fi device blocking on a Huawei HG8145-family router, e.g. stc's HG8145X6-10 (admin → Network).
The router is the PC's default gateway (lan.gateway()); other routers simply can't log in here.

Lists the devices the router knows and adds/removes them from its WLAN MAC
blacklist (router: Security > WLAN MAC Filter), on both Wi-Fi networks at once.

- The router password is typed in /admin each time. It is sent to the router once
  to log in and never stored; only the router's session cookie is kept, in memory.
  The router allows one admin session at a time and logs it out when idle, so
  /admin polls while the tab is open.
- Phones use a different random MAC per network name, so a "device" is a group of
  MACs sharing a nickname or host name, and blocking adds every MAC on SSID-1 (2.4G)
  and SSID-5 (5G). The router holds at most 8 entries per SSID.
- Nicknames live in sanad/data/router_names.json ({MAC: name}).
- Usage: the router has no per-device byte counters. Per device it gives link rate and
  signal; per Wi-Fi network it gives byte totals, turned into Mbps between reads. The
  only device with real usage is this PC (psutil, its network card on the router's /24).
All calls are blocking (urllib); run them with asyncio.to_thread.
"""
from html.parser import HTMLParser
import base64
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from net import lan
from config import ROUTER_LOGIN_FILE, ROUTER_NAMES_FILE

log = logging.getLogger("router")

NAMES_FILE = ROUTER_NAMES_FILE
LOGIN_FILE = ROUTER_LOGIN_FILE      # saved login, encrypted with Windows DPAPI (this Windows user only)
MF_PAGE = "/html/bbsp/wlanmacfilter/wlanmacfilter.asp"
MF_OBJ = "InternetGatewayDevice.X_HW_Security.WLANMacFilter"
MF_QS = "?x=" + MF_OBJ + "&RequestFile=" + MF_PAGE.lstrip("/")
DEV_PAGE = "/html/bbsp/common/GetLanUserDevInfo.asp"
STA_PAGE = "/html/amp/wlaninfo/getassociateddeviceinfo.asp"   # Wi-Fi link rate + signal per connected device
WLAN_PAGE = "/html/amp/wlaninfo/wlaninfo.asp"                 # byte counters per Wi-Fi network (150 KB page)
WLAN_BAND = {"1": "2.4G", "5": "5G"}            # WLANConfiguration.<n> -> band
SSIDS = {"SSID-1": "2.4G", "SSID-5": "5G"}      # filter SSID value -> band
PORT_BAND = {"SSID1": "2.4G", "SSID5": "5G"}    # device port -> band
MAX_PER_SSID = 8                                # router limit (specMacFilterNum)


class NotLoggedIn(Exception):
    pass


class RouterError(Exception):
    pass


UNSUPPORTED = ("Wi-Fi devices and blocked websites need a Huawei HG8145-family router with compatible firmware. "
               "Check the router address. Open ports works separately on routers with UPnP enabled.")

ERRORS = {
    "unsupported": UNSUPPORTED,
    "address_changed": "The router address changed. Refresh before signing in.",
    "full:2.4G": "The 2.4G block list is full (8 addresses max). Unblock another device first.",
    "full:5G": "The 5G block list is full (8 addresses max). Unblock another device first.",
    "verify": "The router didn't save the change. Refresh and try again.",
}


def error_text(e: Exception) -> str:
    if isinstance(e, RouterError):
        return ERRORS.get(str(e), "The router could not complete the change. Refresh and try again.")
    if isinstance(e, (urllib.error.URLError, OSError)):
        return f"Can't reach the router at {router.address}."
    return "Could not read the router response. Check the address and try again."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _unesc(s):
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)


def norm_mac(m):
    return m.strip().upper().replace("-", ":")


class _TokenField(HTMLParser):
    value = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and any((a.get(k) or "").lower() in ("hwonttoken", "onttoken", "x.x_hw_token")
                                  for k in ("id", "name")):
            self.value = a.get("value") or ""


def parse_login_token(raw):
    raw = raw.strip().lstrip("\ufeff").strip()
    field = _TokenField()
    field.feed(raw)
    if field.value:
        raw = field.value
    else:
        try:
            obj = json.loads(raw)
            if isinstance(obj, str):
                raw = obj
            elif isinstance(obj, dict):
                raw = next((v for k, v in obj.items() if k.lower() in ("token", "randcount", "x.x_hw_token")), "")
        except ValueError:
            match = re.fullmatch(r"""(?:var\s+)?(?:token|randcount)\s*=\s*['"]([^'"]+)['"]\s*;?""", raw, re.I)
            raw = match[1] if match else raw.strip("'")
    if isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9_+=/-]{8,256}", raw):
        return raw
    raise RouterError("unsupported")


def _token(html):
    field = _TokenField()
    field.feed(html)
    if field.value:
        return field.value
    m = re.search(r'id="hwonttoken"\s+value="([0-9a-fA-F]+)"', html) or \
        re.search(r'name="onttoken"[^>]*value="([0-9a-fA-F]+)"', html)
    if not m:
        raise RouterError("no token on page")
    return m.group(1)


def parse_filters(html):
    rx = r'new stMacFilter\("([^"]*)","([^"]*)","([^"]*)","([^"]*)"\)'
    return [{"domain": _unesc(a), "ssid": _unesc(b), "name": _unesc(c), "mac": norm_mac(_unesc(d))}
            for a, b, c, d in re.findall(rx, html)]


def parse_filter_settings(html):
    m = re.search(r"var\s+enableFilter\s*=\s*'(\d)'", html)
    policies = re.findall(r'new stAttachConf\("[^"]*","(\d)"\)', html)
    if not policies:
        mode = re.search(r"var\s+Mode\s*=\s*'(\d)'", html)
        policies = [mode.group(1) if mode else "?"]
    return {"enabled": bool(m) and m.group(1) == "1", "blacklist": all(p == "0" for p in policies)}


def parse_devices(txt):
    out = []
    for m in re.finditer(r"new USERDevice\(([^()]*)\)", txt):
        f = [_unesc(x) for x in re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))]
        if len(f) < 10:
            continue
        out.append({"mac": norm_mac(f[2]), "ip": f[1], "port": f[3], "online": f[6] == "Online",
                    "wired": f[7].upper() == "ETH", "host": "" if f[9] in ("", "--") else f[9]})
    return out


def parse_stations(txt):
    """Connected Wi-Fi devices: link rates (Mbps), signal (dBm), connected time (s).
    The router keeps no per-device byte counters, so this is the closest it gets."""
    out = {}
    for m in re.finditer(r"new stAssociatedDevice\(([^()]*)\)", txt):
        f = [_unesc(x) for x in re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))]
        if len(f) < 10:
            continue

        def num(x):
            try:
                return int(x)
            except ValueError:
                return None
        out[norm_mac(f[1])] = {"rx": num(f[3]), "tx": num(f[4]), "rssi": num(f[5]), "uptime": num(f[2]), "mode": f[9]}
    return out


def parse_wlan_bytes(txt):
    """{band: (bytes sent to devices, bytes received from devices)} from the WLAN info page."""
    out = {}
    rx = r'new stPacketInfo\("([^"]*)","(\d+)","\d+","(\d+)","\d+"\)'
    for dom, sent, recv in re.findall(rx, txt):
        band = WLAN_BAND.get(_unesc(dom).rsplit(".", 1)[-1])
        if band:
            out[band] = (int(sent), int(recv))
    return out


def _delta(new, old):
    d = new - old
    if d < 0 and old < 2 ** 32:          # 32-bit counter wrapped
        d += 2 ** 32
    return d if d >= 0 else None         # counters were reset (router reboot / reset stats)


class Rate:
    """Mbps from byte counters sampled whenever the state is read (every ~30 s while /admin is open)."""
    MIN_GAP = 4.0

    def __init__(self):
        self.prev = None        # (time, {key: (down, up)})
        self.last = None        # last result, kept for reads closer than MIN_GAP

    def update(self, counters):
        now = time.monotonic()
        if not counters:
            return None
        if self.prev and now - self.prev[0] < self.MIN_GAP:
            return self.last
        res = None
        if self.prev:
            dt = now - self.prev[0]
            res = {"seconds": round(dt), "bands": {}}
            for k, (dn, up) in counters.items():
                old = self.prev[1].get(k)
                if not old:
                    continue
                a, b = _delta(dn, old[0]), _delta(up, old[1])
                if a is not None and b is not None:
                    res["bands"][k] = {"down": round(a * 8 / dt / 1e6, 2), "up": round(b * 8 / dt / 1e6, 2)}
            if not res["bands"]:
                res = None
        self.prev = (now, counters)
        self.last = res
        return res


_pc_rate = Rate()


def pc_usage():
    """This PC's own traffic (the one device whose real usage we can measure), plus its LAN IPs."""
    try:
        import psutil
        lan = {}                     # NICs on the router's network (its /24) -> their IPs
        for nic, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family.name == "AF_INET" and a.address.startswith(lan.prefix()):
                    lan.setdefault(nic, set()).add(a.address)
        io = psutil.net_io_counters(pernic=True)
        nics = [io[n] for n in lan if n in io]
    except Exception:
        return None, set()
    ips = set().union(*lan.values()) if lan else set()
    if not nics:
        return None, ips
    r = _pc_rate.update({"pc": (sum(n.bytes_recv for n in nics), sum(n.bytes_sent for n in nics))})
    return (dict(r["bands"]["pc"], seconds=r["seconds"]) if r and "pc" in r["bands"] else None), ips


def _label(s):
    s = re.sub(r"[^A-Za-z0-9 _.-]", "", s or "").strip()[:31]
    return s or "blocked"


def build_groups(devices, filters, names, stations=None, pc=None, pc_ips=()):
    blocked = {}
    for f in filters:
        blocked.setdefault(f["mac"], set()).add(SSIDS.get(f["ssid"], f["ssid"]))
    groups = {}

    def group_for(title, mac):
        key = (title or mac).strip().lower()
        if key not in groups:
            groups[key] = {"key": key, "name": title, "named": bool(title), "macs": []}
        return groups[key]

    seen = set()
    for d in devices:
        if d["mac"] in seen:
            continue
        seen.add(d["mac"])
        g = group_for(names.get(d["mac"], "") or d["host"], d["mac"])
        g["macs"].append({"mac": d["mac"], "ip": d["ip"], "band": PORT_BAND.get(d["port"], "wired" if d["wired"] else ""),
                          "online": d["online"], "wired": d["wired"], "host": d["host"],
                          "blocked": sorted(blocked.get(d["mac"], []))})
        if d["online"] and stations and d["mac"] in stations:
            g["macs"][-1]["link"] = stations[d["mac"]]
        if d["online"] and pc and d["ip"] in pc_ips:
            g["macs"][-1]["usage"] = pc
    for f in filters:                       # blocked addresses the router no longer lists
        if f["mac"] in seen:
            continue
        seen.add(f["mac"])
        title = names.get(f["mac"], "") or (f["name"] if f["name"] != "blocked" else "")
        g = group_for(title, f["mac"])
        g["macs"].append({"mac": f["mac"], "ip": "", "band": "", "online": False, "wired": False,
                          "host": "", "blocked": sorted(blocked.get(f["mac"], []))})

    out = []
    for g in groups.values():
        wifi = [m for m in g["macs"] if not m["wired"]]
        full = [m for m in wifi if len(m["blocked"]) == len(SSIDS)]
        some = [m for m in wifi if m["blocked"]]
        g["online"] = any(m["online"] for m in g["macs"])
        g["status"] = "wired" if not wifi else "blocked" if len(full) == len(wifi) else "partial" if some else "open"
        g["hosts"] = sorted({m["host"] for m in g["macs"] if m["host"]})
        links = [m["link"] for m in g["macs"] if m.get("link")]
        g["link"] = max(links, key=lambda l: max(l["rx"] or 0, l["tx"] or 0)) if links else None
        g["usage"] = next((m["usage"] for m in g["macs"] if m.get("usage")), None)
        out.append(g)
    rank = {"blocked": 0, "partial": 0, "open": 1, "wired": 2}
    out.sort(key=lambda g: (not g["online"], rank[g["status"]], not g["named"], g["name"].lower()))
    return out


def load_names():
    try:
        return {norm_mac(k): v for k, v in json.loads(NAMES_FILE.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return {}


def rename(macs, name):
    names = load_names()
    name = (name or "").strip()[:40]
    for m in macs:
        if name:
            names[norm_mac(m)] = name
        else:
            names.pop(norm_mac(m), None)
    tmp = NAMES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, NAMES_FILE)


def save_login(user, password, origin=None):
    """Remember the login for one-click sign-in. DPAPI ties the blob to this Windows account."""
    import win32crypt
    data = json.dumps({"user": user, "password": password, "origin": origin or router.address}).encode("utf-8")
    LOGIN_FILE.write_bytes(win32crypt.CryptProtectData(data, "Sanad router login", None, None, None, 0))
    log.info("router login saved (encrypted) for %s", user)


def load_login():
    try:
        blob = LOGIN_FILE.read_bytes()
    except OSError:
        return None
    try:
        import win32crypt
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        d = json.loads(data.decode("utf-8"))
        if d.get("origin", "http://" + lan.gateway()) == router.address:
            return d["user"], d["password"]
        return None
    except Exception as e:
        log.warning("saved router login unreadable: %r", e)
        return None


def saved_user():
    login = load_login()
    return login[0] if login else None


def forget_login():
    try:
        LOGIN_FILE.unlink()
        log.info("saved router login deleted")
    except FileNotFoundError:
        pass


class Router:
    def __init__(self):
        self.lock = threading.RLock()
        self.address = "http://" + lan.gateway()
        self.opener = urllib.request.build_opener(_NoRedirect)
        self.cookies = {}                   # every cookie the router sets, by name
        self.logged_in = False
        self.wifi_rate = Rate()

    def configure(self, address):
        address = lan.router_address(address) or "http://" + lan.gateway()
        with self.lock:
            if self.address != address:
                self.cookies.clear()
                self.logged_in = False
                self.wifi_rate = Rate()
                self.address = address

    def _req(self, method, path, data=None, timeout=20):
        body = None
        if data is not None:
            body = (data if isinstance(data, str) else urllib.parse.urlencode(data)).encode()
        req = urllib.request.Request(self.address + path, data=body, method=method)
        req.add_header("User-Agent", "Mozilla/5.0 (Sanad)")
        req.add_header("Referer", self.address + "/index.asp")
        if body is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        if self.cookies:
            req.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in self.cookies.items()))
        try:
            resp = self.opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:   # redirects are disabled, so 3xx arrive here
            resp = e
        for h in resp.headers.get_all("Set-Cookie") or []:
            name, _, value = h.split(";", 1)[0].strip().partition("=")
            if name:
                self.cookies[name] = value
        return resp.read().decode("utf-8-sig", "replace")

    def _protected(self, path, marker, method="GET"):
        txt = self._req(method, path, "" if method == "POST" else None)
        if marker not in txt:
            self.logged_in = False
            raise NotLoggedIn()
        return txt

    # ---- session -------------------------------------------------------
    def login(self, user, password):
        with self.lock:
            self.logged_in = False
            self.cookies = {"Cookie": "body:Language:english:id=-1"}   # what the login page sets
            token = parse_login_token(self._req("POST", "/asp/GetRandCount.asp", ""))
            pre = dict(self.cookies)
            resp = self._req("POST", "/login.cgi", {
                "UserName": user,
                "PassWord": base64.b64encode(password.encode("utf-8")).decode(),
                "Language": "english",
                "x.X_HW_Token": token,
            })
            changed = sorted(k for k in self.cookies if self.cookies[k] != pre.get(k))
            # the block-list page only opens for a logged-in session, so it is the real test
            if "hwonttoken" in self._req("GET", MF_PAGE):
                self.logged_in = True
                log.info("router login ok (cookies set: %s)", changed)
                return {"ok": True}
            page = self._req("GET", "/")

            def var(n):
                m = re.search(r"var\s+%s\s*=\s*'([^']*)'" % n, page)
                return m.group(1) if m else "?"
            left = int(var("LockLeftTime")) if var("LockLeftTime").isdigit() else 0
            log.info("router login failed: cookies set=%s resp_len=%d LoginTimes=%s FailStat=%s lock=%s",
                     changed, len(resp), var("LoginTimes"), var("FailStat"), left)
            return {"ok": False, "locked_seconds": left, "attempts": var("LoginTimes")}

    def sign_in(self, address, user, password, remember=False):
        with self.lock:
            if address != self.address:
                raise RouterError("address_changed")
            if password is None:
                return self.login_saved()
            result = self.login(user, password)
            if result["ok"] and remember:
                save_login(user, password, self.address)
            return result

    def login_saved(self):
        """One-click login with the saved password. A rejected saved password is deleted
        so it can't keep using up the router's 5 tries."""
        login = load_login()
        if not login:
            return {"ok": False, "no_saved": True}
        res = self.login(*login)
        if not res["ok"] and not res.get("locked_seconds"):
            forget_login()
            res["saved_rejected"] = True
        return res

    def logout(self):
        with self.lock:
            try:
                if self.logged_in:
                    tok = _token(self._req("GET", MF_PAGE))
                    self._req("POST", "/logout.cgi?RequestFile=html/logout.html", {"x.X_HW_Token": tok})
            except Exception as e:  # best effort
                log.info("router logout: %s", e)
            finally:
                self.cookies = {}
                self.logged_in = False

    # ---- reading -------------------------------------------------------
    def state(self):
        with self.lock:
            mf = self._protected(MF_PAGE, "hwonttoken")
            dv = self._protected(DEV_PAGE, "USERDevice", "POST")
            try:            # extras: a failure here must not hide the device list
                sta = parse_stations(self._req("POST", STA_PAGE, ""))
                traffic = self.wifi_rate.update(parse_wlan_bytes(self._req("GET", WLAN_PAGE)))
            except Exception as e:
                log.info("router traffic read failed: %r", e)
                sta, traffic = {}, None
        pc, pc_ips = pc_usage()
        filters = parse_filters(mf)
        counts = {band: sum(1 for f in filters if f["ssid"] == s) for s, band in SSIDS.items()}
        return {"logged_in": True,
                "groups": build_groups(parse_devices(dv), filters, load_names(), sta, pc, pc_ips),
                "traffic": traffic,
                "filter": parse_filter_settings(mf),
                "capacity": {"used": counts, "max": MAX_PER_SSID}}

    # ---- changes -------------------------------------------------------
    def block(self, macs, label):
        macs = [norm_mac(m) for m in macs]
        with self.lock:
            mf = self._protected(MF_PAGE, "hwonttoken")
            filters = parse_filters(mf)
            have = {(f["mac"], f["ssid"]) for f in filters}
            todo = [(m, s) for m in macs for s in SSIDS if (m, s) not in have]
            for s, band in SSIDS.items():
                total = sum(1 for f in filters if f["ssid"] == s) + sum(1 for t in todo if t[1] == s)
                if total > MAX_PER_SSID:
                    raise RouterError("full:" + band)
            for mac, ssid in todo:
                self._req("POST", "/add.cgi" + MF_QS, {
                    "x.SourceMACAddress": mac,
                    "x.SSIDName": ssid,
                    "x.DeviceName": _label(label),
                    "x.Enable": "1",
                    "x.X_HW_Token": _token(mf),
                })
                time.sleep(0.8)
                mf = self._protected(MF_PAGE, "hwonttoken")
            have = {(f["mac"], f["ssid"]) for f in parse_filters(mf)}
            missing = [t for t in todo if t not in have]
            log.info("router block %s: added %d, missing %d", label, len(todo) - len(missing), len(missing))
            if missing:
                raise RouterError("verify")

    def unblock(self, macs):
        macs = {norm_mac(m) for m in macs}
        with self.lock:
            mf = self._protected(MF_PAGE, "hwonttoken")
            doms = [f["domain"] for f in parse_filters(mf) if f["mac"] in macs]
            if not doms:
                return
            data = [(d, "") for d in doms] + [("x.X_HW_Token", _token(mf))]
            self._req("POST", "/del.cgi" + MF_QS, data)
            time.sleep(0.8)
            mf = self._protected(MF_PAGE, "hwonttoken")
            left = [f for f in parse_filters(mf) if f["mac"] in macs]
            log.info("router unblock: removed %d entries, %d left", len(doms) - len(left), len(left))
            if left:
                raise RouterError("verify")


router = Router()
