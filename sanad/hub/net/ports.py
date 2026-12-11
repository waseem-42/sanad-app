"""Open ports on the router for game servers (admin → Network → Open ports).

The home router (found by lan.gateway()) needs UPnP on and a public WAN address (no carrier NAT); then a UPnP
AddPortMapping is all a game server needs: no router login. Rules live in sanad/data/ports.json; `ensure()` re-adds any rule the
router lost (router reboot) and follows the PC's LAN address if DHCP changes it.

Windows Firewall rules ("Sanad port <id> TCP|UDP") need admin rights, so they are
added/removed by one elevated netsh script (one UAC prompt on the PC).
All calls are blocking; run them with asyncio.to_thread.
"""
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from xml.sax.saxutils import escape

from net import lan
from config import CREATE_NO_WINDOW, LOG_DIR, PORTS_FILE

log = logging.getLogger("ports")

RULES_FILE = PORTS_FILE
MAX_RANGE = 50                  # ports per rule (each port is one router entry per protocol)
FW_PREFIX = "Sanad port "

PRESETS = [   # name, protocol, "first-last" (shown in /admin)
    ("Minecraft Java", "TCP", "25565"),
    ("Minecraft Bedrock", "UDP", "19132"),
    ("Terraria", "TCP", "7777"),
    ("Valheim", "UDP", "2456-2458"),
    ("Palworld", "UDP", "8211"),
    ("Counter-Strike 2", "BOTH", "27015"),
    ("Rust", "UDP", "28015"),
    ("ARK: Survival Evolved", "UDP", "7777-7778"),
    ("Project Zomboid", "UDP", "16261-16262"),
    ("7 Days to Die", "BOTH", "26900-26903"),
    ("Satisfactory", "BOTH", "7777"),
    ("Factorio", "UDP", "34197"),
    ("Enshrouded", "UDP", "15636-15637"),
    ("Garry's Mod / Source", "BOTH", "27015"),
]


class PortError(Exception):
    pass


UPNP_ERRORS = {
    "718": "That outside port is already forwarded to another device.",
    "714": "No such forward on the router.",
    "725": "The router only accepts permanent forwards here.",
    "606": "The router refused the change (UPnP not authorized).",
}


# ---------------------------------------------------------------- UPnP client
class IGD:
    """Minimal UPnP Internet Gateway Device client (WANIPConnection)."""

    def __init__(self):
        self.control = None             # (url, service type)
        self.lock = threading.Lock()

    def _discover(self):
        msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
               "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
        locs = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2.5)
            try:
                s.bind((lan_ip(), 0))
            except OSError:
                pass
            for _ in range(2):
                s.sendto(msg, ("239.255.255.250", 1900))
            end = time.time() + 2.5
            while time.time() < end:
                try:
                    d, _ = s.recvfrom(4096)
                except (socket.timeout, OSError):
                    break
                m = re.search(r"(?im)^location:\s*(\S+)", d.decode("latin-1"))
                if m and m.group(1) not in locs:
                    locs.append(m.group(1))
        locs.sort(key=lambda u: lan.gateway() not in u)
        for loc in locs:
            try:
                x = urllib.request.urlopen(loc, timeout=5).read().decode("utf-8", "replace")
            except Exception:
                continue
            base = re.match(r"https?://[^/]+", loc).group(0)
            for st, cu in re.findall(r"<serviceType>\s*(urn:[^<]*:service:WAN(?:IP|PPP)Connection:\d)\s*</serviceType>"
                                     r".*?<controlURL>\s*([^<]*?)\s*</controlURL>", x, re.S):
                self.control = (cu if cu.startswith("http") else base + ("" if cu.startswith("/") else "/") + cu, st)
                log.info("UPnP gateway: %s (%s)", self.control[0], st.rsplit(":", 2)[-2])
                return
        raise PortError("The router's UPnP didn't answer. Turn on UPnP in the router (Forward Rules → UPnP).")

    def call(self, action, args=(), retry=True):
        with self.lock:
            if not self.control:
                self._discover()
            url, st = self.control
        inner = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args)
        body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{st}">{inner}</u:{action}></s:Body></s:Envelope>').encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{st}#{action}"'})
        try:
            txt = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            code = re.search(r"<errorCode>\s*(\d+)\s*</errorCode>", txt)
            if code:
                raise PortError("upnp:" + code.group(1))
            raise PortError(f"Router answered HTTP {e.code}.")
        except (urllib.error.URLError, OSError) as e:
            with self.lock:
                self.control = None     # address may have changed; rediscover once
            if retry:
                return self.call(action, args, retry=False)
            raise PortError("Can't reach the router's UPnP: " + str(getattr(e, "reason", e)))
        return dict(re.findall(r"<(New\w+)>([^<]*)</New\w+>", txt))

    def external_ip(self):
        return self.call("GetExternalIPAddress").get("NewExternalIPAddress", "")

    def add(self, port, proto, client, desc, internal=None):
        self.call("AddPortMapping", [("NewRemoteHost", ""), ("NewExternalPort", port), ("NewProtocol", proto),
                                     ("NewInternalPort", internal or port), ("NewInternalClient", client), ("NewEnabled", 1),
                                     ("NewPortMappingDescription", desc[:60]), ("NewLeaseDuration", 0)])

    def delete(self, port, proto):
        try:
            self.call("DeletePortMapping", [("NewRemoteHost", ""), ("NewExternalPort", port), ("NewProtocol", proto)])
        except PortError as e:
            if str(e) != "upnp:714":
                raise

    def mappings(self):
        out = []
        for i in range(200):
            try:
                d = self.call("GetGenericPortMappingEntry", [("NewPortMappingIndex", i)])
            except PortError as e:
                if str(e).startswith("upnp:"):    # 713 = past the end (some routers say 402/501)
                    break
                raise
            if not d:
                break
            out.append({"port": int(d.get("NewExternalPort") or 0), "proto": d.get("NewProtocol", ""),
                        "client": d.get("NewInternalClient", ""), "internal": int(d.get("NewInternalPort") or 0),
                        "desc": d.get("NewPortMappingDescription", ""), "enabled": d.get("NewEnabled", "1") == "1"})
        return out


igd = IGD()
_ip_cache = {"ip": "", "t": 0.0}


def lan_ip():
    """This PC's address on the router's network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((lan.gateway(), 80))
            return s.getsockname()[0]
        except OSError:
            return ""


def public_ip(max_age=60):
    if _ip_cache["ip"] and time.time() - _ip_cache["t"] < max_age:
        return _ip_cache["ip"]
    ip = igd.external_ip()
    _ip_cache.update(ip=ip, t=time.time())
    return ip


def error_text(e):
    s = str(e)
    if s.startswith("upnp:"):
        return UPNP_ERRORS.get(s[5:], "The router refused it (UPnP error %s)." % s[5:])
    return s


# ---------------------------------------------------------------- rules
_lock = threading.RLock()


def load_rules():
    try:
        return json.loads(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_rules(rules):
    tmp = RULES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rules, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, RULES_FILE)


def parse_ports(text):
    m = re.fullmatch(r"\s*(\d{1,5})\s*(?:[-–:]\s*(\d{1,5}))?\s*", str(text or ""))
    if not m:
        raise PortError("Port must be a number like 25565 or a range like 2456-2458.")
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    if a > b:
        a, b = b, a
    if not (1 <= a <= 65535 and 1 <= b <= 65535):
        raise PortError("Ports go from 1 to 65535.")
    if b - a + 1 > MAX_RANGE:
        raise PortError(f"At most {MAX_RANGE} ports in one rule.")
    return a, b


def _protos(p):
    return ["TCP", "UDP"] if p == "BOTH" else [p]


def _entries(rule):
    return [(port, proto) for proto in _protos(rule["proto"]) for port in range(rule["start"], rule["end"] + 1)]


def _desc(rule):
    return "Sanad " + re.sub(r"[^A-Za-z0-9 _.:-]", "", rule["name"])[:40]


def _target(rule):
    return rule.get("target") or lan_ip()


def parse_target(text):
    target = (text or "").strip()
    if not target:
        return ""
    if not lan.is_home_device(target):
        raise PortError(f"Enter a device address like {lan.prefix()}20, or leave it blank for this PC.")
    return target


def add_rule(name, proto, ports, target=""):
    proto = (proto or "TCP").upper()
    if proto not in ("TCP", "UDP", "BOTH"):
        raise PortError("Protocol must be TCP, UDP or both.")
    a, b = parse_ports(ports)
    name = (name or "").strip()[:40] or f"Port {a}"
    target = parse_target(target)
    with _lock:
        rules = load_rules()
        new = {"id": secrets.token_hex(3), "name": name, "proto": proto, "start": a, "end": b,
               "target": target, "enabled": True, "created": int(time.time())}
        mine = {e for r in rules for e in _entries(r)}
        clash = [e for e in _entries(new) if e in mine]
        if clash:
            raise PortError(f"Port {clash[0][0]} {clash[0][1]} is already in another Sanad rule.")
        client = _target(new)
        done = []
        try:
            for port, pr in _entries(new):
                igd.add(port, pr, client, _desc(new))
                done.append((port, pr))
        except PortError:
            for port, pr in done:           # all or nothing
                try:
                    igd.delete(port, pr)
                except PortError:
                    pass
            raise
        rules.append(new)
        save_rules(rules)
        log.info("port rule added: %s %s %d-%d -> %s", name, proto, a, b, client)
        return new


def remove_rule(rid):
    with _lock:
        rules = load_rules()
        rule = next((r for r in rules if r["id"] == rid), None)
        if not rule:
            raise PortError("No such rule.")
        if rule.get("enabled", True):
            for port, pr in _entries(rule):
                igd.delete(port, pr)
        save_rules([r for r in rules if r["id"] != rid])
        log.info("port rule removed: %s", rule["name"])
        return rule


def set_enabled(rid, on):
    with _lock:
        rules = load_rules()
        rule = next((r for r in rules if r["id"] == rid), None)
        if not rule:
            raise PortError("No such rule.")
        client = _target(rule)
        for port, pr in _entries(rule):
            if on:
                igd.add(port, pr, client, _desc(rule))
            else:
                igd.delete(port, pr)
        rule["enabled"] = bool(on)
        save_rules(rules)
        log.info("port rule %s: %s", "on" if on else "off", rule["name"])
        return rule


def _routes_to(mapping, client, port):
    return mapping["client"] == client and mapping["internal"] == port


def ensure():
    """Re-add enabled rules the router lost (reboot) or that point at an old PC address."""
    fixed = 0
    with _lock:
        rules = [r for r in load_rules() if r.get("enabled", True)]
        if not rules:
            return 0
        have = {(m["port"], m["proto"]): m for m in igd.mappings()}
        for r in rules:
            client = _target(r)
            for port, pr in _entries(r):
                m = have.get((port, pr))
                if m and _routes_to(m, client, port) and m["enabled"]:
                    continue
                if m and m["desc"] != _desc(r):
                    continue            # someone else took it; don't fight
                try:
                    igd.add(port, pr, client, _desc(r))
                    fixed += 1
                except PortError as e:
                    log.warning("port re-add %s %d/%s: %s", r["name"], port, pr, error_text(e))
    if fixed:
        log.info("port rules: re-added %d router entries", fixed)
    return fixed


# ---------------------------------------------------------------- PC side: listening + firewall
def listening():
    """{(port, proto): (process name, exe path lowercased)} for sockets listening on this PC."""
    import psutil
    out = {}
    procs = {}
    for c in psutil.net_connections("inet"):
        if not c.laddr:
            continue
        if c.type == socket.SOCK_STREAM and c.status != psutil.CONN_LISTEN:
            continue
        if c.laddr.ip in ("127.0.0.1", "::1"):
            continue
        proto = "TCP" if c.type == socket.SOCK_STREAM else "UDP"
        if c.pid not in procs:
            try:
                pr = psutil.Process(c.pid)
                procs[c.pid] = (pr.name(), (pr.exe() or "").lower())
            except Exception:
                procs[c.pid] = ("?", "")
        out[(c.laddr.port, proto)] = procs[c.pid]
    return out


_fw_cache = {"rules": [], "profiles": set(), "default_block": True, "t": 0.0}


def _fw_load(max_age=20):
    """Parse every inbound Windows Firewall rule (netsh, ~0.4 s, no admin needed)."""
    if time.time() - _fw_cache["t"] < max_age:
        return _fw_cache
    run = lambda *a: subprocess.run(["netsh", "advfirewall", *a], capture_output=True, timeout=20,
                                    creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace").stdout or ""
    try:
        out = run("firewall", "show", "rule", "name=all", "dir=in", "verbose")
        cur = run("show", "currentprofile")
    except Exception as e:
        log.warning("firewall list: %r", e)
        return _fw_cache
    rules = []
    for block in re.split(r"(?m)^Rule Name:", out)[1:]:
        lines = block.splitlines()
        r = {"name": lines[0].strip()}
        for ln in lines[1:]:
            k, sep, v = ln.partition(":")
            if sep and k.strip() and not k.startswith("-"):
                r[k.strip().lower()] = v.strip()
        rules.append(r)
    profiles = {m.lower() for m in re.findall(r"(?m)^(Domain|Private|Public) Profile Settings", cur)}
    _fw_cache.update(rules=rules, profiles=profiles or {"public"},
                     default_block="BlockInbound" in cur, t=time.time())
    return _fw_cache


def _port_in(spec, port):
    spec = (spec or "Any").strip()
    if spec.lower() == "any":
        return True
    for part in spec.split(","):
        part = part.strip()
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if m and int(m.group(1)) <= port <= int(m.group(2) or m.group(1)):
            return True
    return False


def _applies(r, port, proto, exe, profiles):
    if r.get("enabled", "").lower() != "yes" or r.get("direction", "In").lower() != "in":
        return False
    prof = r.get("profiles", "").lower()
    if prof and "any" not in prof and not any(p in prof for p in profiles):
        return False
    rp = r.get("protocol", "Any").upper()
    if rp not in ("ANY", proto):
        return False
    if not _port_in(r.get("localport"), port):
        return False
    if "program" not in r:          # app-package rules (Store apps): netsh doesn't show their scope
        return False
    if r.get("service", "Any").lower() not in ("any", ""):
        return False
    if r.get("remoteip", "Any").lower() != "any":   # LocalSubnet / fixed IPs don't cover the internet
        return False
    prog = r.get("program", "Any").lower()
    if prog not in ("any", ""):
        if not exe or os.path.normcase(os.path.expandvars(prog)) != os.path.normcase(exe):
            return False
    return True


def firewall_verdict(port, proto, exe=""):
    """'allowed' | 'blocked:<rule name>' | 'missing' for an inbound connection to port/proto (served by exe)."""
    fw = _fw_load()
    allowed = False
    for r in fw["rules"]:
        if not _applies(r, port, proto, exe, fw["profiles"]):
            continue
        if r.get("action", "").lower() == "block":
            return "blocked:" + r["name"]
        if r.get("action", "").lower() == "allow":
            allowed = True
    return "allowed" if allowed or not fw["default_block"] else "missing"


def firewall_rules(max_age=20):
    """Names of the Sanad inbound rules in Windows Firewall."""
    return {r["name"] for r in _fw_load(max_age)["rules"] if r["name"].startswith("Sanad ")}


def block_rule_fixes(entries, listen):
    """netsh commands that delete program Block rules (made when someone pressed Cancel on the
    Windows prompt) for the programs serving these ports; block rules beat any allow rule."""
    fw = _fw_load(0)
    cmds = []
    for port, pr in entries:
        exe = listen.get((port, pr), ("", ""))[1]
        if not exe:
            continue
        for r in fw["rules"]:
            if r.get("action", "").lower() == "block" and _applies(r, port, pr, exe, fw["profiles"]) \
                    and r.get("program", "Any").lower() not in ("any", ""):
                c = f'advfirewall firewall delete rule name="{r["name"]}" dir=in program="{r["program"]}"'
                if c not in cmds:
                    cmds.append(c)
    return cmds


def fw_name(key, proto):
    return f"{FW_PREFIX}{key} {proto}"


def run_elevated_netsh(commands, timeout=180):
    """Run netsh commands as admin in one go: one UAC prompt on the PC. Returns True if it ran."""
    script = LOG_DIR / "sanad_firewall.cmd"
    script.write_text("@echo off\r\n" + "\r\n".join("netsh " + c + " >nul" for c in commands) + "\r\n", encoding="ascii")
    ps = ("$p = Start-Process -FilePath cmd.exe -ArgumentList '/c \"\"%s\"\"' -Verb RunAs -WindowStyle Hidden -Wait -PassThru; "
          "exit $p.ExitCode" % str(script).replace("'", "''"))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise PortError("Windows didn't get an answer to the admin prompt.")
    finally:
        _fw_cache["t"] = 0.0
    if r.returncode != 0:
        if "canceled by the user" in (r.stderr or "") or "cancelled" in (r.stderr or "").lower():
            raise PortError("The Windows admin prompt was declined.")
        log.info("elevated netsh rc=%s err=%s", r.returncode, (r.stderr or "").strip()[:300])
    return True


def fw_add_commands(key, proto, start, end, label):
    ports = str(start) if start == end else f"{start}-{end}"
    cmds = []
    for pr in _protos(proto):
        n = fw_name(key, pr)
        cmds.append(f'advfirewall firewall delete rule name="{n}"')
        cmds.append(f'advfirewall firewall add rule name="{n}" dir=in action=allow protocol={pr} localport={ports} '
                    f'profile=any description="Sanad: {re.sub(r"[^A-Za-z0-9 _.:-]", "", label)[:60]}"')
    return cmds


def fw_delete_commands(key, proto):
    return [f'advfirewall firewall delete rule name="{fw_name(key, pr)}"' for pr in _protos(proto)]


def firewall_allow(rid):
    rule = next((r for r in load_rules() if r["id"] == rid), None)
    if not rule:
        raise PortError("No such rule.")
    if rule.get("target") and rule["target"] != lan_ip():
        raise PortError("Windows Firewall can only be changed for a rule that points to this PC.")
    ents = _entries(rule)
    fixes = block_rule_fixes(ents, listening())
    run_elevated_netsh(fixes + fw_add_commands(rid, rule["proto"], rule["start"], rule["end"], rule["name"]))
    ok = all(fw_name(rid, pr) in firewall_rules(0) for pr in _protos(rule["proto"]))
    if not ok:
        raise PortError("The firewall rule wasn't added (admin prompt declined?).")
    log.info("firewall allowed: %s (%d block rules removed)", rule["name"], len(fixes))


def rule_firewall(rule, listen):
    """'allowed' | 'blocked:<rule>' | 'missing' for a rule served from this PC."""
    worst = "allowed"
    for port, pr in _entries(rule):
        v = firewall_verdict(port, pr, listen.get((port, pr), ("", ""))[1])
        if v.startswith("blocked"):
            return v
        if v == "missing":
            worst = v
    return worst


def firewall_remove(rid, proto):
    names = firewall_rules(0)
    if any(fw_name(rid, pr) in names for pr in _protos(proto)):
        run_elevated_netsh(fw_delete_commands(rid, proto))


def reach_test(ip, port, timeout=3.0):
    """TCP connect to the public address (router loopback). True / False."""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- state for /admin
def state():
    res = {"pc_ip": lan_ip(), "presets": PRESETS, "max_range": MAX_RANGE}
    try:
        res["public_ip"] = public_ip()
        maps = igd.mappings()
        res["upnp"] = True
    except PortError as e:
        res.update(public_ip="", upnp=False, upnp_error=error_text(e))
        maps = []
    have = {(m["port"], m["proto"]): m for m in maps}
    listen = listening()
    rules = []
    mine = set()
    for r in load_rules():
        ents = _entries(r)
        mine.update(ents)
        client = _target(r)
        mapped = 0
        taken = []
        for port, proto in ents:
            mapping = have.get((port, proto))
            if mapping is None:
                continue
            if not _routes_to(mapping, client, port):
                taken.append(f"{port}/{proto} → {mapping['client']}:{mapping['internal']}")
            elif mapping["enabled"]:
                mapped += 1
        on_pc = not r.get("target") or r.get("target") == res["pc_ip"]
        procs = sorted({listen[e][0] for e in ents if e in listen}) if on_pc else []
        fwv = rule_firewall(r, listen) if on_pc else "allowed"
        rules.append({**r, "client": client, "on_pc": on_pc,
                      "mapped": mapped, "entries": len(ents), "taken": taken,
                      "listening": procs,
                      "firewall": fwv == "allowed",
                      "fw_blocked": fwv[8:] if fwv.startswith("blocked:") else ""})
    res["rules"] = rules
    res["others"] = [m for m in maps if (m["port"], m["proto"]) not in mine]
    return res
