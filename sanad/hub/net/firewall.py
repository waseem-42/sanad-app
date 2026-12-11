"""Windows Firewall: can the user's other devices (a laptop, Sanad Pocket, a phone over Tailscale) reach the hub?
(2026-12-11, user: a laptop that controls the PC from outside the home, set up by a brand-new user.)

The hub listens on 0.0.0.0:8765 (server.LanOnly + SameOriginOnly decide who gets in), but Windows decides first:
the first time the hub listens, Windows asks "Allow access?" once. Cancel, or a network set to Public, and every
other device is refused with no message on either side. The desk phone never notices (adb reverse is local).

status() reads the rules (no admin, ~0.3 s, cached). allow() asks Windows once (UAC) to let this program and TCP 8765
in on Private and Domain networks and removes the Block rules a Cancel left behind. Never on Public networks: with
no /admin password, a café Wi-Fi must not reach the hub. Tailscale's adapter is Private, so away-from-home works.
Real side effects go through _ps (tests replace it: conftest.no_real_pc)."""
import base64
import ctypes
import json
import logging
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

from config import CREATE_NO_WINDOW, PORT

log = logging.getLogger("firewall")
GROUP = "Sanad"
PRIVATE, PUBLIC = 2, 4                 # NET_FW_PROFILE2_* bits (Domain = 1)
_cache: dict = {"at": 0.0, "value": None}
CACHE_S = 20


def program() -> str:
    """The exe that owns the hub's socket: .venv\\Scripts\\Sanad.exe when installed (make_exe.py), the interpreter
    otherwise. The real image, not sys.executable (a venv's python.exe can be a launcher for another process)."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
        if k32.QueryFullProcessImageNameW(k32.GetCurrentProcess(), 0, buf, ctypes.byref(size)):
            return buf.value
    except (AttributeError, OSError):
        pass
    return sys.executable


def _ps(script: str, timeout: float = 15) -> tuple[int, str]:
    """Run a PowerShell script (encoded, so no quoting trouble). Replaced in tests."""
    exe = Path(subprocess.os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        r = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                           capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("firewall: powershell failed: %s", e)
        return 1, ""


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


READ = r"""
$ErrorActionPreference = 'SilentlyContinue'
$fw = New-Object -ComObject HNetCfg.FwPolicy2
$allow = 0; $block = 0
foreach ($r in $fw.Rules) {
  if ($r.Direction -ne 1 -or -not $r.Enabled) { continue }
  $app = [string]$r.ApplicationName
  $mine = $app -and ($app -ieq PROGRAM)
  $port = (-not $app) -and ($r.Protocol -eq 6 -or $r.Protocol -eq 256) -and (([string]$r.LocalPorts -split ',') -contains 'PORT')
  if (-not ($mine -or $port)) { continue }
  $p = $r.Profiles; if ($p -lt 0 -or $p -gt 7) { $p = 7 }
  if ($r.Action -eq 1) { $allow = $allow -bor $p } else { if ($mine) { $block = $block -bor $p } }
}
$nets = @(Get-NetConnectionProfile | ForEach-Object { @{ name = [string]$_.InterfaceAlias; cat = [string]$_.NetworkCategory } })
@{ on_private = [bool]$fw.FirewallEnabled(2); on_public = [bool]$fw.FirewallEnabled(4); allow = $allow; block = $block;
   nets = $nets } | ConvertTo-Json -Compress -Depth 4
"""


def read() -> dict | None:
    """The raw facts, or None when they can't be read (not Windows, PowerShell broken)."""
    code, out = _ps(READ.replace("PROGRAM", _q(program())).replace("PORT", str(PORT)))
    try:
        return json.loads(out) if code == 0 and out.strip() else None
    except ValueError:
        return None


def judge(raw: dict | None) -> dict:
    """{"state": "ok" | "blocked" | "missing" | "unknown", "public_lan": [adapter names]}. Pure (tests feed it)."""
    if not raw:
        return {"state": "unknown", "public_lan": []}
    allow, block = int(raw.get("allow") or 0), int(raw.get("block") or 0)

    def ok(bit, on):
        return not on or (allow & bit and not block & bit)
    state = ("ok" if ok(PRIVATE, raw.get("on_private", True)) else
             "blocked" if block & PRIVATE else "missing")
    nets = raw.get("nets") or []
    if isinstance(nets, dict):                       # ConvertTo-Json gives one object, not a list, for one adapter
        nets = [nets]
    public = [] if ok(PUBLIC, raw.get("on_public", True)) else [
        n.get("name", "") for n in nets if str(n.get("cat")) == "Public" and "tailscale" not in n.get("name", "").lower()]
    return {"state": state, "public_lan": public}


def status(fresh: bool = False) -> dict:
    """judge(read()), cached CACHE_S seconds (Setup polls every 4 s). Blocking: call from a thread."""
    if fresh or _cache["value"] is None or time.monotonic() - _cache["at"] > CACHE_S:
        _cache["value"], _cache["at"] = judge(read()), time.monotonic()
    return _cache["value"]


def allow() -> str:
    """Ask Windows (one UAC prompt on the PC) to let the hub in on Private and Domain networks."""
    prog = _q(program())
    inner = (f"Get-NetFirewallApplicationFilter -Program {prog} | Get-NetFirewallRule | "
             "Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' } | Remove-NetFirewallRule; "
             f"Remove-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue; "
             f"New-NetFirewallRule -DisplayName 'Sanad' -Group '{GROUP}' -Direction Inbound -Action Allow "
             f"-Program {prog} -Profile Private,Domain | Out-Null; "
             f"New-NetFirewallRule -DisplayName 'Sanad (port {PORT})' -Group '{GROUP}' -Direction Inbound -Action Allow "
             f"-Protocol TCP -LocalPort {PORT} -Profile Private,Domain | Out-Null")
    enc = base64.b64encode(inner.encode("utf-16-le")).decode()
    outer = ("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList "
             f"'-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{enc}'; exit $p.ExitCode }} catch {{ exit 5 }}")
    code, _ = _ps(outer, timeout=180)
    _cache["value"] = None
    log.info("firewall: allow -> exit %s", code)
    if code == 5:
        raise ValueError("Windows didn't allow it (the prompt was closed or said No). Press the button again and "
                         "choose Yes on the PC.")
    if code != 0:
        raise ValueError("Couldn't change Windows Firewall (see the hub log). Windows Security → Firewall → Allow an "
                         "app → tick Sanad for Private networks.")
    return "Done: your laptop and phones can reach Sanad on Private networks and Tailscale."
