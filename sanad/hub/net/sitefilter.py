"""Blocked websites for the whole home network (admin → Blocked sites).

The stc Huawei HG8145X6-10 has no plain "URL filter" page; its website filter lives in
Security > Parental Control. Sanad keeps one parental-control template named "Sanad" with:
- the time limit OFF (DurationRight 0) and the website filter ON in BLACKLIST mode
  (UrlFilterPolicy 0, UrlFilterRight 1), so only the listed sites are blocked;
- the list of blocked sites (Templates.<n>.UrlFilter.<m>.UrlAddress, 128 max per template);
- one binding to "All devices" (ParentalCtrl.MAC entry with MAC FF:FF:FF:FF:FF:FF).
The router filters by DNS (`urlfilterByDns = 1` on its pages): a device that asks the router
for a blocked name gets no answer, so https is blocked too, but a device with its own DNS
(Private DNS, a VPN, DoH in a browser) is not. The match is "the name CONTAINS the entry"
(tested 2026-11-23: 'example.com' blocked www./sub.example.com but also notexample.com and
example.com.au; '.example.com' blocked only subdomains), so one entry per site covers www.
Apps use other names than their website (tested 2026-11-23 on the J6: youtube.com blocked, yet the YouTube
app's youtubei.googleapis.com, googlevideo.com and ytimg.com still answered), so a known service (SERVICES)
is blocked and unblocked as one group and shows as one row.
The router is the source of truth; sanad/data/blocked_sites.json only remembers when each site was added.
All calls are blocking (urllib); run them with asyncio.to_thread.
"""
import ipaddress
import json
import logging
import os
import re
import time

from net import router as R
from config import BLOCKED_SITES_FILE

log = logging.getLogger("router")

INFO_PAGE = "/html/bbsp/common/parentalctrlinfo.asp"      # templates, bindings and every URL, as JS
URL_PAGE = "/html/bbsp/parentalctrl/parentalctrlurl.asp"   # carries the session token (hwonttoken)
TPL_OBJ = "InternetGatewayDevice.X_HW_Security.ParentalCtrl.Templates"
MAC_OBJ = "InternetGatewayDevice.X_HW_Security.ParentalCtrl.MAC"
NOFILE = "&RequestFile=html/ipv6/not_find_file.asp"       # what the router's own pages use for ajax saves
ALL_DEVICES = "FF:FF:FF:FF:FF:FF"
TEMPLATE = "Sanad"
MAX_SITES = 128          # per template (router help text + UrlListMax on its page)
MAX_TEMPLATES = 8
NOTES_FILE = BLOCKED_SITES_FILE

ERRORS = {
    "full": f"The router's block list is full ({MAX_SITES} sites). Unblock a site first.",
    "templates": "The router already has 8 parental control templates. Delete one in the router first.",
    "other_template": "The router's parental control already applies another template to all devices. "
                      "Remove that in the router (Security > Parental Control) to use this list.",
    "per_device": "The router's parental control is set up for single devices. Sanad blocks sites for "
                  "all devices, so remove those in the router first (Security > Parental Control).",
    "whitelist": "The Sanad template on the router is in whitelist mode and would block everything. "
                 "Sanad didn't turn it on.",
    "verify": "The router didn't save the change. Refresh and try again.",
}


def error_text(e: Exception) -> str:
    if isinstance(e, R.RouterError) and str(e) in ERRORS:
        return ERRORS[str(e)]
    return R.error_text(e)


# ---------------------------------------------------------------- input
class BadSite(ValueError):
    pass


_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def normalize(text: str) -> str:
    """'HTTPS://www.TikTok.com:443/@x?y' -> 'tiktok.com'. Raises BadSite with a plain reason."""
    s = (text or "").strip().lower()
    if not s:
        raise BadSite("Type a website address, like tiktok.com.")
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)           # scheme
    s = re.split(r"[/?#\\\s]", s, 1)[0]                     # path, query, anything after a space
    s = s.rsplit("@", 1)[-1]                                # user:pass@
    if s.startswith("["):
        raise BadSite("IP addresses can't be blocked by the router. Type the site's name.")
    s = re.sub(r":\d*$", "", s)                             # port
    s = s.strip(".")
    while s.startswith("*."):
        s = s[2:]
    if s.startswith("www.") and s.count(".") >= 2:
        s = s[4:]                                           # the site, not just its www name
    try:
        ipaddress.ip_address(s)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip:
        raise BadSite("IP addresses can't be blocked by the router. Type the site's name.")
    try:
        s = s.encode("idna").decode("ascii")                # عربي.com -> xn--ngbrx4e.com
    except UnicodeError:
        raise BadSite("That doesn't look like a website address.") from None
    labels = s.split(".")
    if len(labels) < 2 or len(s) > 253 or not all(_LABEL.match(x) for x in labels) or labels[-1].isdigit():
        raise BadSite("That doesn't look like a website address. Type it like tiktok.com.")
    return s


def display(host: str) -> str:
    """Punycode back to letters for the list ('xn--ngbrx4e.com' -> 'عربي.com')."""
    try:
        return host.encode("ascii").decode("idna")
    except UnicodeError:
        return host


def entry_host(url: str) -> str:
    """A router entry (maybe typed in the router's own page, like 'http://www.x.com/') -> its site."""
    try:
        return normalize(url)
    except BadSite:
        return (url or "").strip().lower()


def overlap_warning(host: str) -> str:
    """The router blocks every name that CONTAINS the entry (tested: 'example.com' also blocked
    www.example.com, notexample.com and example.com.au). Short names catch real sites."""
    if len(host.rsplit(".", 1)[0]) > 4:          # 'x', 'fb', 't', 'bit', 'kick' (+ the ending) are risky
        return ""
    return (f"The router blocks every address that contains “{display(host)}”, so this also blocks other "
            f"sites whose names end that way (for x.com: netflix.com, dropbox.com…). Block anyway?")


# ---------------------------------------------------------------- apps: a service's app uses more names than its website
# Only names the router can match safely go in "hosts" (more than 4 letters before the ending, see overlap_warning).
# "aliases" start the group when typed but are never added by themselves (x.com would also block netflix.com).
# "note" = what else stops working, shown on the row.
SERVICES = [
    {"name": "YouTube", "hosts": ["youtube.com", "youtu.be", "youtube-nocookie.com", "youtubekids.com",
                                  "youtubei.googleapis.com", "youtube.googleapis.com", "googlevideo.com", "ytimg.com",
                                  "yt3.ggpht.com"],
     "note": "Videos inside Google Drive and Google Photos stop playing too (they stream from googlevideo.com)."},
    {"name": "TikTok", "hosts": ["tiktok.com", "tiktokv.com", "tiktokv.us", "tiktokv.eu", "tiktokw.us", "tiktokcdn.com",
                                 "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokd.net", "tiktokd.org", "ttwstatic.com",
                                 "byteoversea.com", "ibytedtos.com", "ibyteimg.com", "muscdn.com", "musical.ly",
                                 "tik-tokapi.com", "byteintlapi.com", "bytefcdn-oversea.com",
                                 # the app's own DNS-over-HTTPS (TTNet "HTTPDNS") goes around the router's DNS filter;
                                 # J6 2026-11-23: dig.bdurl.net, dig.zjurl.cn, mon.isnssdk.com answered with TikTok blocked
                                 "bdurl.net", "zjurl.cn", "snssdk.com", "byteoversea.net", "ttlivecdn.com"]},
    {"name": "Instagram", "hosts": ["instagram.com", "cdninstagram.com", "instagr.am"]},
    {"name": "Snapchat", "hosts": ["snapchat.com", "sc-cdn.net", "sc-static.net", "snapkit.co", "snap-dev.net",
                                   "feelinsonice-hrd.appspot.com"]},
    {"name": "Netflix", "hosts": ["netflix.com", "netflix.net", "nflxvideo.net", "nflximg.net", "nflximg.com",
                                  "nflxext.com", "nflxso.net"]},
    {"name": "Twitch", "hosts": ["twitch.tv", "ttvnw.net", "jtvnw.net", "twitchsvc.net", "twitchcdn.net"]},
    {"name": "X (Twitter)", "hosts": ["twitter.com", "twimg.com"], "aliases": ["x.com"]},
    {"name": "Reddit", "hosts": ["reddit.com", "redditmedia.com", "redditstatic.com"]},
    {"name": "Roblox", "hosts": ["roblox.com", "rbxcdn.com", "robloxlabs.com"]},
    {"name": "Discord", "hosts": ["discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.media"]},
]


def _under(host, name):
    return host == name or host.endswith("." + name)


def service_of(host):
    """The SERVICES entry a site belongs to (youtube.com, m.youtube.com, x.com...), else None."""
    return next((s for s in SERVICES if any(_under(host, h) for h in s["hosts"] + s.get("aliases", []))), None)


def group_hosts(host):
    """What blocking `host` adds to the router: the site, plus its app's names for a known service."""
    svc = service_of(host)
    if not svc:
        return [host]
    return list(svc["hosts"]) if any(_under(host, h) for h in svc["hosts"]) else [host] + svc["hosts"]


# ---------------------------------------------------------------- router pages
def _args(inner):
    return [R._unesc(x) for x in re.findall(r'"((?:[^"\\]|\\.)*)"', inner)]


def parse_info(js: str) -> dict:
    """parentalctrlinfo.asp -> templates, bindings and URLs."""
    templates = []
    for m in re.finditer(r"new TemplatesListClass\(([^()]*)\)", js):
        f = _args(m.group(1))
        if len(f) < 8:
            continue
        templates.append({"domain": f[0], "id": f[0].rsplit(".", 1)[-1], "name": f[1], "policy": f[2],
                          "url_on": f[3], "duration_policy": f[6], "duration_on": f[7]})
    children = []
    for m in re.finditer(r"new ChildListClass\(([^()]*)\)", js):
        f = _args(m.group(1))
        if len(f) >= 4:
            children.append({"domain": f[0], "mac": R.norm_mac(f[1]), "desc": f[2], "template": f[3]})
    urls = []
    for m in re.finditer(r"new UrlFilterUrlAddress\(([^()]*)\)", js):
        f = _args(m.group(1))
        if len(f) >= 2:
            urls.append({"domain": f[0], "url": f[1]})
    return {"templates": templates, "children": children, "urls": urls}


def template_urls(info, tpl):
    pre = tpl["domain"] + ".UrlFilter."
    return [u for u in info["urls"] if u["domain"].startswith(pre)]


def sites_from(urls):
    """Router URL entries -> one sorted row per site (an entry typed as www.x.com shows as x.com)."""
    return sorted({entry_host(u["url"]) for u in urls})


def binding_problem(info, tpl):
    """None when the Sanad template is (or can be) applied to all devices, else an ERRORS key."""
    kids = info["children"]
    if not kids:
        return None
    alld = [c for c in kids if c["mac"] == ALL_DEVICES]
    if not alld:
        return "per_device"
    if tpl is None or alld[0]["template"] != tpl["id"]:
        return "other_template"
    return None


# ---------------------------------------------------------------- notes (when each site was added)
def load_notes():
    try:
        return json.loads(NOTES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_notes(notes):
    tmp = NOTES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(notes, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, NOTES_FILE)


def _note(hosts, added):
    notes = load_notes()
    for host in hosts:
        if added:
            notes.setdefault(host, {"added": int(time.time())})
        else:
            notes.pop(host, None)
    _save_notes(notes)


# ---------------------------------------------------------------- the filter
class SiteFilter:
    def __init__(self, rt=None):
        self.rt = rt or R.router

    def _info(self):
        return parse_info(self.rt._protected(INFO_PAGE, "TemplatesListArray"))

    def _token(self, tpl_id="1"):
        return R._token(self.rt._protected(f"{URL_PAGE}?TemplateId={tpl_id}&FlagStatus=EditTemplate", "hwonttoken"))

    def _post(self, path, data):
        self.rt._req("POST", path, data)
        time.sleep(0.5)

    @staticmethod
    def _ours(info):
        return next((t for t in info["templates"] if t["name"] == TEMPLATE), None)

    def state(self):
        with self.rt.lock:
            info = self._info()
        tpl = self._ours(info)
        urls = template_urls(info, tpl) if tpl else []
        notes = load_notes()
        problem = binding_problem(info, tpl)
        active = bool(tpl and tpl["url_on"] == "1" and tpl["policy"] == "0" and not problem
                      and any(c["mac"] == ALL_DEVICES for c in info["children"]))
        rows, groups = [], {}
        for h in sites_from(urls):
            svc = service_of(h)
            if svc:
                groups.setdefault(svc["name"], (svc, []))[1].append(h)
            else:
                rows.append({"host": h, "name": display(h), "added": (notes.get(h) or {}).get("added")})
        for name, (svc, present) in groups.items():    # one row per app; "missing" = app names not blocked yet
            added = [notes[h]["added"] for h in present if (notes.get(h) or {}).get("added")]
            rows.append({"host": present[0], "name": name, "app": True, "hosts": [display(h) for h in present],
                         "missing": len([h for h in svc["hosts"] if h not in present]), "note": svc.get("note", ""),
                         "added": min(added) if added else None})
        rows.sort(key=lambda r: r["name"].lower())
        return {"logged_in": True, "active": active, "problem": ERRORS[problem] if problem else "",
                "sites": rows, "used": len(urls), "max": MAX_SITES}

    def _ensure_ready(self, info):
        """Create / fix the Sanad template and its all-devices binding. Never enables the filter
        unless the template is in blacklist mode (whitelist + an empty list = no internet)."""
        tpl = self._ours(info)
        problem = binding_problem(info, tpl)
        if problem:
            raise R.RouterError(problem)
        if tpl is None:
            if len(info["templates"]) >= MAX_TEMPLATES:
                raise R.RouterError("templates")
            self._post(f"/add.cgi?x_SAVE_A={TPL_OBJ}{NOFILE}", {
                "x_SAVE_A.Name": TEMPLATE, "x_SAVE_A.StartDate": "", "x_SAVE_A.EndDate": "",
                "x.X_HW_Token": self._token()})
            info = self._info()
            tpl = self._ours(info)
            if tpl is None:
                raise R.RouterError("verify")
            log.info("sites: router template %s created (%s)", TEMPLATE, tpl["domain"])
        tok = None
        if tpl["policy"] != "0":
            tok = tok or self._token(tpl["id"])
            self._post(f"/set.cgi?x={tpl['domain']}{NOFILE}", {"x.UrlFilterPolicy": "0", "x.X_HW_Token": tok})
            info = self._info()
            tpl = self._ours(info)
            if tpl is None or tpl["policy"] != "0":
                raise R.RouterError("whitelist")
        if tpl["url_on"] != "1":
            tok = tok or self._token(tpl["id"])
            self._post(f"/set.cgi?x={tpl['domain']}{NOFILE}", {"x.UrlFilterRight": "1", "x.X_HW_Token": tok})
        if not any(c["mac"] == ALL_DEVICES for c in info["children"]):
            tok = tok or self._token(tpl["id"])
            self._post(f"/add.cgi?x={MAC_OBJ}{NOFILE}", {
                "x.MACAddress": ALL_DEVICES, "x.Description": TEMPLATE, "x.TemplateInst": tpl["id"],
                "x.X_HW_Token": tok})
        if tok:
            info = self._info()
            tpl = self._ours(info)
            if not tpl or tpl["url_on"] != "1" or binding_problem(info, tpl) or \
                    not any(c["mac"] == ALL_DEVICES for c in info["children"]):
                raise R.RouterError("verify")
            log.info("sites: router filter on for all devices (template %s)", tpl["id"])
        return info, tpl

    def block(self, host):
        """One entry per name: the router's match is 'name contains entry', so it covers www. and
        every other subdomain too. A known app's other names go in with it (group_hosts).
        Returns how many entries were added (0 = all already on the list)."""
        targets = group_hosts(host)
        with self.rt.lock:
            info = self._info()
            tpl = self._ours(info)
            urls = template_urls(info, tpl) if tpl else []
            have = {entry_host(u["url"]) for u in urls}
            missing = [h for h in targets if h not in have]
            if missing and len(urls) + len(missing) > MAX_SITES:
                raise R.RouterError("full")
            info, tpl = self._ensure_ready(info)
            for h in missing:
                self._post(f"/add.cgi?x={tpl['domain']}.UrlFilter{NOFILE}",
                           {"x.UrlAddress": h, "x.X_HW_Token": self._token(tpl["id"])})
            if missing:
                have = {entry_host(u["url"]) for u in template_urls(self._info(), tpl)}
                lost = [h for h in missing if h not in have]
                log.info("sites: block %s: added %d%s", host, len(missing) - len(lost),
                         f", router didn't save {', '.join(lost)}" if lost else "")
                if lost:
                    _note([h for h in missing if h not in lost], True)
                    raise R.RouterError("verify")
        _note(targets, True)
        return len(missing)

    def unblock(self, host):
        """Removes the site, or for a known app every name of its group (also ones typed by hand)."""
        svc = service_of(host)
        mine = (lambda h: service_of(h) is svc) if svc else (lambda h: h == host)
        gone = []
        with self.rt.lock:
            info = self._info()
            tpl = self._ours(info)
            ent = [u for u in template_urls(info, tpl) if mine(entry_host(u["url"]))] if tpl else []
            if ent:
                tok = self._token(tpl["id"])
                self._post("/del.cgi?" + NOFILE, [(u["domain"], "") for u in ent] + [("x.X_HW_Token", tok)])
                left = [u for u in template_urls(self._info(), tpl) if mine(entry_host(u["url"]))]
                log.info("sites: unblock %s: removed %d, %d left", host, len(ent) - len(left), len(left))
                if left:
                    raise R.RouterError("verify")
                gone = [entry_host(u["url"]) for u in ent]
        _note(set(gone) | {host}, False)


sites = SiteFilter()
