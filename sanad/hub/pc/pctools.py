"""/admin → PC → System as a tool page (2026-12-07, user: "I don't find any use for it"; picked: PC feels slow /
game lags + housekeeping, act on processes, free up space, alerts on the phone panel).

  apps()            processes grouped by app ("Chrome 2.1 GB" instead of 40 chrome.exe rows), protected ones marked
  end_app / lower_app / normal_app   End task, Below-normal priority (heavy background app while gaming), back to normal
  why_slow()        rule-based answer from the live numbers (no AI model: free while a game holds the GPU)
  junk() / clean()  Windows temp + Recycle Bin + Sanad's own junk: sizes first, delete only when asked
  big_files()       the biggest folders / files under a folder or drive (shows only; never deletes)
  Alerts            check() is called by loops.pc_alert_loop: hot CPU/GPU, RAM full for minutes, a drive almost full
                    -> {"type": "pc_alert"} on the phone panel (settings.pc_alerts)

The real kills / priority changes / deletes go through actions.py (end_processes, set_priority, delete_paths,
empty_recycle_bin), faked in tests/conftest.py and eval_jarvis.sandbox(). Jarvis: tool `pc_health` (skills.py);
his End task / Clean need a Yes on the phone or by voice (server.UI.request_pc_fix).
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path

import psutil

from pc import actions
from pc import pcstats
from config import JARVIS_CWD, LOG_DIR

log = logging.getLogger("pctools")

# Never ended or slowed from Sanad: Windows itself, the shell, security, drivers' helpers, and Sanad/its brain.
PROTECTED = {
    "system", "system idle process", "idle", "registry", "memory compression", "secure system", "smss", "csrss",
    "wininit", "winlogon", "services", "lsass", "lsaiso", "svchost", "dwm", "explorer", "fontdrvhost", "sihost",
    "ctfmon", "runtimebroker", "searchhost", "searchindexer", "startmenuexperiencehost", "shellexperiencehost",
    "textinputhost", "applicationframehost", "lockapp", "conhost", "spoolsv", "audiodg", "msmpeng", "nissrv",
    "securityhealthservice", "securityhealthsystray", "smartscreen", "wudfhost", "dllhost", "taskhostw", "wmiprvse",
    "sgrmbroker", "mpdefendercoreservice", "nvcontainer", "nvdisplay.container", "atiesrxx", "atieclxx",
    "sanad", "sanad-hub", "python", "pythonw", "uv", "lm studio", "bionic", "llama-server", "lms",   # Jarvis's brain
    "tailscaled", "tailscale-ipn", "adb",
}


def _key(name: str) -> str:
    return re.sub(r"\.exe$", "", (name or "").strip().lower())


def _own_pids() -> set[int]:
    """The hub and the processes that started it (uv, Sanad.exe): never end ourselves."""
    out = set()
    try:
        p = psutil.Process()
        while p and len(out) < 6:
            out.add(p.pid)
            p = p.parent()
    except psutil.Error:
        pass
    return out


def _protected(key: str, pids: list[int]) -> bool:
    return key in PROTECTED or bool(set(pids) & _own_pids())


# ---------------------------------------------------------------- processes grouped by app
_apps_cache: dict = {"ts": 0.0, "apps": []}
_cpu_primed: set[int] = set()


def apps(max_age: float = 2.0) -> list[dict]:
    """Every process grouped by its exe name: {name, key, count, pids, cpu, memory, protected, low}. Sorted by CPU,
    then RAM. cpu is a share of the whole PC (0-100). Cached 2 s (the page polls every 2.5 s)."""
    if time.time() - _apps_cache["ts"] < max_age:
        return _apps_cache["apps"]
    threads = psutil.cpu_count() or 1
    groups: dict[str, dict] = {}
    for p in psutil.process_iter():
        if not p.pid:
            continue
        try:
            with p.oneshot():
                name, rss = p.name(), p.memory_info().rss
                cpu = p.cpu_percent()
                try:
                    low = p.nice() in (psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.IDLE_PRIORITY_CLASS)
                except psutil.AccessDenied:
                    low = False
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        k = _key(name)
        g = groups.setdefault(k, {"name": re.sub(r"\.exe$", "", name, flags=re.I), "key": k, "count": 0,
                                  "pids": [], "cpu": 0.0, "memory": 0, "low": False})
        g["count"] += 1
        g["pids"].append(p.pid)
        g["cpu"] += cpu / threads
        g["memory"] += rss
        g["low"] = g["low"] or low
    out = []
    for g in groups.values():
        g["cpu"] = round(g["cpu"], 1)
        g["protected"] = _protected(g["key"], g["pids"])
        out.append(g)
    out.sort(key=lambda g: (g["cpu"], g["memory"]), reverse=True)
    _apps_cache.update(ts=time.time(), apps=out)
    return out


def find_app(name: str) -> dict | None:
    """The app group a spoken / typed name means ("chrome", "Google Chrome", "discord.exe")."""
    q = _key(re.sub(r"^(the|my)\s+", "", (name or "").lower().strip().rstrip(".!?")))
    q = re.sub(r"\s+(app|application|program|process|processes)$", "", q)
    if not q:
        return None
    groups = apps(0)
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    for test in (lambda g: g["key"] == q, lambda g: squash(g["key"]) == squash(q),
                 lambda g: squash(q) in squash(g["key"]) or (len(g["key"]) > 3 and squash(g["key"]) in squash(q))):
        hits = [g for g in groups if test(g)]
        if hits:
            return max(hits, key=lambda g: g["memory"])
    return None


def _label(g: dict) -> str:
    return g["name"] + (f" ({g['count']} processes)" if g["count"] > 1 else "")


def end_app(name: str) -> str:
    g = find_app(name)
    if not g:
        return f"{name} isn't running."
    if g["protected"]:
        return f"{g['name']} is part of Windows or Sanad, so I won't end it."
    ended, failed = actions.end_processes(g["pids"])
    _apps_cache["ts"] = 0
    log.info("end_app %r -> %s ended=%d failed=%d", name, g["key"], ended, failed)
    if not ended:
        return f"Windows didn't let me end {g['name']}."
    return f"Ended {_label(g)}." + (f" {failed} didn't close." if failed else "")


def lower_app(name: str, low: bool = True) -> str:
    g = find_app(name)
    if not g:
        return f"{name} isn't running."
    if g["protected"]:
        return f"{g['name']} is part of Windows or Sanad, so I'll leave its priority alone."
    n = actions.set_priority(g["pids"], low)
    _apps_cache["ts"] = 0
    log.info("priority %r low=%s -> %d of %d", g["key"], low, n, len(g["pids"]))
    if not n:
        return f"Windows didn't let me change {g['name']}'s priority."
    return (f"{g['name']} now runs at low priority: it gets the CPU after your game and other apps."
            if low else f"{g['name']} is back to normal priority.")


def done(text: str) -> bool:
    """Did end_app / lower_app do it (for the page's green / red toast)?"""
    return text.startswith("Ended ") or " now runs at low priority" in text or " is back to normal priority" in text


# ---------------------------------------------------------------- "why is my PC slow?"
def size_text(n: float) -> str:
    return f"{n / 2**30:.1f} GB" if n >= 2**30 else f"{max(1, round(n / 2**20))} MB"


def diagnose() -> dict:
    """What's slowing the PC, from the live numbers only (no AI). {"text", "findings": [{level, text, app?, fix?}]}
    fix: "end" | "lower" | "clean" | "big" (the page shows a button for it)."""
    d = pcstats.dashboard()
    groups = [g for g in apps() if g["key"] not in ("system idle process", "idle")]
    findings = []
    by_cpu = sorted(groups, key=lambda g: g["cpu"], reverse=True)
    by_ram = sorted(groups, key=lambda g: g["memory"], reverse=True)
    cpu, ram = d.get("cpu") or 0, d.get("ram") or 0
    if cpu >= 70 and by_cpu and by_cpu[0]["cpu"] >= 15:
        g = by_cpu[0]
        findings.append({"level": "bad" if cpu >= 90 else "warn", "app": g["key"], "name": g["name"],
                         "fix": None if g["protected"] else "lower",
                         "text": f"CPU is at {cpu}%; {g['name']} uses {g['cpu']:g}% of it."})
    elif cpu >= 85:
        findings.append({"level": "warn", "text": f"CPU is at {cpu}%, spread over many processes."})
    if ram >= 85 and by_ram:
        g = by_ram[0]
        findings.append({"level": "bad" if ram >= 95 else "warn", "app": g["key"], "name": g["name"],
                         "fix": None if g["protected"] else "end",
                         "text": f"RAM is {ram}% full; {_label(g)} holds {size_text(g['memory'])}."})
    temps = [("GPU", d.get("gpu_temp")), ("CPU", d.get("cpu_temp"))]
    for what, t in temps:
        if isinstance(t, (int, float)) and t >= 85:
            findings.append({"level": "bad" if t >= 90 else "warn",
                             "text": f"The {what} is hot ({t:g}°C): it may slow itself down. Check the fans and dust."})
    if (d.get("gpu") or 0) >= 95 and d.get("vram_total"):
        findings.append({"level": "warn", "text": f"The GPU is fully busy ({d['gpu']}%, "
                                                  f"{d.get('vram_used')} of {d['vram_total']} GB video memory)."})
    for disk in d.get("disks", []):
        if disk.get("free", disk["total"] - disk["used"]) < 10 * 2**30 and disk["total"] > 20 * 2**30:
            findings.append({"level": "bad" if disk["percent"] >= 97 else "warn", "fix": "clean",
                             "drive": disk["path"],
                             "text": f"Drive {disk['path']} has only {size_text(disk['total'] - disk['used'])} free."})
    if not findings:
        top = by_cpu[0] if by_cpu and by_cpu[0]["cpu"] >= 5 else (by_ram[0] if by_ram else None)
        extra = f" The busiest app is {top['name']} ({top['cpu']:g}% CPU, {size_text(top['memory'])} RAM)." if top else ""
        text = f"Nothing looks wrong right now: CPU {cpu}%, RAM {ram}%" + (
            f", GPU {d['gpu']}%" if d.get("gpu") is not None else "") + "." + extra
        return {"text": text, "findings": []}
    return {"text": " ".join(f["text"] for f in findings), "findings": findings}


def busy_text() -> str:
    """Jarvis: "what's using my PC" (top apps by CPU, then RAM)."""
    gs = [g for g in apps() if g["key"] not in ("system idle process", "idle")]
    cpu = [g for g in gs if g["cpu"] >= 1][:4]
    ram = sorted(gs, key=lambda g: g["memory"], reverse=True)[:3]
    parts = []
    if cpu:
        parts.append("Most CPU: " + ", ".join(f"{g['name']} {g['cpu']:g}%" for g in cpu) + ".")
    parts.append("Most RAM: " + ", ".join(f"{g['name']} {size_text(g['memory'])}" for g in ram) + ".")
    return " ".join(parts)


# ---------------------------------------------------------------- free up space
OLD_TEMP_S = 24 * 3600     # temp files younger than a day may still be in use by a running installer / app


def _temp_dirs() -> list[Path]:
    out = []
    for d in {os.environ.get("TEMP"), os.environ.get("TMP"), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")}:
        if d and os.path.isdir(d):
            out.append(Path(d))
    return out


def _sanad_junk() -> list[Path]:
    """Sanad's own leftovers that are safe to delete: rotated hub logs, mic/camera dumps, ffmpeg logs, Drive caches,
    screen shots left by a crash, test temp folders. Never settings, keys, the Brain, Drive files or hub.log itself."""
    out: list[Path] = []
    pats = ["hub.log.*", "console.log.*", "*.wav", "*.webm", "ffmpeg*.log", "ask-claude-*.md", "exe_test.txt"]
    for pat in pats:
        out += [p for p in LOG_DIR.glob(pat) if p.is_file()]
    for d in (LOG_DIR / "drive_thumbs", LOG_DIR / "drive_zip", JARVIS_CWD / "pytest-tmp", JARVIS_CWD / "screen"):
        if d.is_dir():
            out += list(d.iterdir())
    return out


def _size(p: Path) -> int:
    try:
        if p.is_symlink():
            return 0
        if p.is_file():
            return p.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(p):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def _old_temp() -> list[Path]:
    now = time.time()
    out = []
    for d in _temp_dirs():
        try:
            for p in d.iterdir():
                try:
                    if now - p.stat().st_mtime > OLD_TEMP_S:
                        out.append(p)
                except OSError:
                    continue
        except OSError:
            continue
    return out


def recycle_bin() -> tuple[int, int]:
    """(bytes, items) in all Recycle Bins."""
    import ctypes

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
    info = SHQUERYRBINFO(ctypes.sizeof(SHQUERYRBINFO), 0, 0)
    try:
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
    except Exception:
        return 0, 0
    return int(info.i64Size), int(info.i64NumItems)


JUNK = {"temp": "Windows temp files (older than a day)", "recycle": "Recycle Bin", "sanad": "Sanad's own junk"}


_junk_lock = threading.Lock()
_junk_cache: dict = {"ts": 0.0, "value": None}
JUNK_CACHE_S = 60


def junk(max_age: float = JUNK_CACHE_S) -> dict:
    """Sizes before anything is deleted: {"items": [{id, label, bytes, count}], "total"}.
    Measuring ~10 GB of temp files takes ~20 s, so one scan at a time and the result is shared for a minute: on
    2026-12-07 sixty overlapping /junk calls filled the hub's worker threads and /admin hung for minutes."""
    with _junk_lock:
        if _junk_cache["value"] is not None and time.time() - _junk_cache["ts"] < max_age:
            return _junk_cache["value"]
        value = _measure_junk()
        _junk_cache.update(ts=time.time(), value=value)
        return value


def _measure_junk() -> dict:
    temp = _old_temp()
    sanad = _sanad_junk()
    rb_bytes, rb_items = recycle_bin()
    items = [{"id": "temp", "label": JUNK["temp"], "bytes": sum(_size(p) for p in temp), "count": len(temp)},
             {"id": "recycle", "label": JUNK["recycle"], "bytes": rb_bytes, "count": rb_items},
             {"id": "sanad", "label": JUNK["sanad"], "bytes": sum(_size(p) for p in sanad), "count": len(sanad)}]
    return {"items": items, "total": sum(i["bytes"] for i in items)}


def junk_text() -> str:
    j = junk()
    if not j["total"]:
        return "There's nothing to clean: temp, Recycle Bin and Sanad's junk are empty."
    parts = [f"{i['label']} {size_text(i['bytes'])}" for i in j["items"] if i["bytes"]]
    return f"I can free {size_text(j['total'])}: " + ", ".join(parts) + "."


def clean(what: str = "all") -> str:
    """Delete one junk group (temp | recycle | sanad) or all three. Locked files are skipped."""
    kinds = list(JUNK) if what == "all" else [what]
    if any(k not in JUNK for k in kinds):
        return "Clean what? temp, recycle, sanad or all."
    freed = skipped = 0
    for k in kinds:
        if k == "recycle":
            b, _n = recycle_bin()
            if b and actions.empty_recycle_bin():
                freed += b
            continue
        paths = [str(p) for p in (_old_temp() if k == "temp" else _sanad_junk())]
        if paths:
            f, s = actions.delete_paths(paths)
            freed += f
            skipped += s
    _junk_cache["value"] = None                  # the next junk() measures again
    log.info("clean %s: freed %d bytes, skipped %d", what, freed, skipped)
    if not freed and not skipped:
        return "Nothing to clean."
    return f"Freed {size_text(freed)}." + (f" {skipped} files were in use and were left." if skipped else "")


# ---------------------------------------------------------------- big files finder
BIG_BUDGET_S = 20.0
_big_lock = threading.Lock()


def big_files(root: str, limit: int = 25, budget: float = BIG_BUDGET_S) -> dict:
    """The biggest folders (directly inside root, with their total size) and files (anywhere under root).
    Stops after `budget` seconds on a huge drive: "partial": True. Never follows junctions / symlinks.
    One scan at a time (a second one waits or is told to), so clicks can't pile up scans in the hub's threads."""
    if not _big_lock.acquire(timeout=budget + 5):
        return {"ok": False, "text": "Another big-files scan is still running. Try again in a moment."}
    try:
        return _big_files(root, limit, budget)
    finally:
        _big_lock.release()


def _big_files(root: str, limit: int, budget: float) -> dict:
    base = os.path.abspath(os.path.expandvars(os.path.expanduser(root or "")))
    if not root or not os.path.isdir(base):
        return {"ok": False, "text": f"{root or 'That folder'} isn't a folder on this PC."}
    end = time.time() + budget
    files: list[tuple[int, str]] = []
    folders: dict[str, int] = {}
    partial = False
    keep = max(limit * 4, 100)

    def walk(path: str) -> int:
        nonlocal partial
        total = 0
        stack = [path]
        while stack:
            if time.time() > end:
                partial = True
                break
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for e in it:
                        try:
                            if e.is_symlink() or (e.is_dir(follow_symlinks=False) and _is_junction(e.path)):
                                continue
                            if e.is_dir(follow_symlinks=False):
                                stack.append(e.path)
                            elif e.is_file(follow_symlinks=False):
                                s = e.stat(follow_symlinks=False).st_size
                                total += s
                                files.append((s, e.path))
                                if len(files) > keep * 2:
                                    files.sort(reverse=True)
                                    del files[keep:]
                        except OSError:
                            continue
            except OSError:
                continue
        return total

    try:
        entries = list(os.scandir(base))
    except OSError as e:
        return {"ok": False, "text": f"Can't read {base}: {e.strerror or e}"}
    for e in entries:
        try:
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                if _is_junction(e.path):
                    continue
                folders[e.path] = walk(e.path)
            elif e.is_file(follow_symlinks=False):
                files.append((e.stat(follow_symlinks=False).st_size, e.path))
        except OSError:
            continue
        if time.time() > end:
            partial = True
            break
    files.sort(reverse=True)
    return {"ok": True, "root": base, "partial": partial,
            "folders": [{"path": p, "bytes": b} for p, b in sorted(folders.items(), key=lambda x: -x[1])[:limit]],
            "files": [{"path": p, "bytes": b} for b, p in files[:limit]]}


def _is_junction(path: str) -> bool:
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)     # FILE_ATTRIBUTE_REPARSE_POINT
    except (OSError, AttributeError):
        return False


def big_text(root: str) -> str:
    r = big_files(root, limit=5, budget=12)
    if not r.get("ok"):
        return r["text"]
    if not r["files"]:
        return f"{r['root']} is empty."
    f = ", ".join(f"{os.path.basename(x['path'])} {size_text(x['bytes'])}" for x in r["files"][:3])
    d = ", ".join(f"{os.path.basename(x['path'])} {size_text(x['bytes'])}" for x in r["folders"][:3] if x["bytes"])
    return (f"Biggest files in {r['root']}: {f}." + (f" Biggest folders: {d}." if d else "")
            + (" (I stopped early: it's a big drive.)" if r["partial"] else "")
            + " The full list is in admin, PC, System.")


# ---------------------------------------------------------------- alerts on the phone panel
ALERT_DEFAULTS = {"enabled": True, "temp_c": 85, "ram_percent": 90, "ram_minutes": 2, "disk_free_gb": 10}
REPEAT_S = 30 * 60          # the same alert again only after it cleared, or 30 min later if it never cleared


class Alerts:
    def __init__(self):
        self.ram_since: float | None = None
        self.active: dict[str, float] = {}       # key -> last sent

    def check(self, s: dict, disks: list[dict] | None, cfg: dict, now: float | None = None) -> list[dict]:
        """New alerts from a pcstats sample (+ disks when read). [{key, level, title, text}]."""
        now = time.time() if now is None else now
        c = {**ALERT_DEFAULTS, **(cfg or {})}
        if not c.get("enabled"):
            self.active.clear()
            return []
        firing: dict[str, tuple[str, str]] = {}
        limit = float(c["temp_c"])
        for what, t in (("GPU", s.get("gpu_temp")), ("CPU", s.get("cpu_temp"))):
            if isinstance(t, (int, float)) and t >= limit:
                firing["temp_" + what.lower()] = (f"{what} is hot", f"{what} {t:g}°C (limit {limit:g}°C).")
        ram = s.get("ram")
        if isinstance(ram, (int, float)) and ram >= float(c["ram_percent"]):
            if self.ram_since is None:
                self.ram_since = now
            if now - self.ram_since >= float(c["ram_minutes"]) * 60:
                firing["ram"] = ("RAM is full", f"RAM {ram:g}% ({s.get('ram_used')} of {s.get('ram_total')} GB) "
                                                f"for {float(c['ram_minutes']):g} min.")
        else:
            self.ram_since = None
        if disks is None:          # not read this round: keep the disk alerts as they were
            for k in [k for k in self.active if k.startswith("disk:")]:
                firing[k] = ("", "")
        else:
            for d in disks:
                free = d.get("free", d["total"] - d["used"])
                if free < float(c["disk_free_gb"]) * 2**30 and d["total"] > 2 * float(c["disk_free_gb"]) * 2**30:
                    firing["disk:" + d["path"]] = ("Drive almost full", f"{d['path']} has {size_text(free)} free.")
        out = []
        for k, (title, text) in firing.items():
            last = self.active.get(k)
            if title and (last is None or now - last >= REPEAT_S):
                self.active[k] = now
                out.append({"key": k, "level": "bad" if k.startswith(("temp", "disk")) else "warn",
                            "title": title, "text": text})
        for k in [k for k in self.active if k not in firing]:
            del self.active[k]                  # cleared: next time it fires, say it at once
        return out


alerts = Alerts()
