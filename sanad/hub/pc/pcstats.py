"""PC load for the phone panel: CPU, RAM, GPU (nvidia-smi). Cheap enough to sample every few seconds."""
import logging
import shutil
import subprocess
import threading
import time

import psutil

from config import CREATE_NO_WINDOW

log = logging.getLogger("pcstats")

_SMI = shutil.which("nvidia-smi")
_gpu_name = ""


def _gpu() -> dict:
    global _gpu_name
    if not _SMI:
        return {}
    try:
        out = subprocess.run(
            [_SMI, "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW).stdout.strip().splitlines()
        name, util, temp, used, total = [x.strip() for x in out[0].split(",")]
        _gpu_name = name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
        return {"gpu": int(float(util)), "gpu_temp": int(float(temp)),
                "vram_used": round(float(used) / 1024, 1), "vram_total": round(float(total) / 1024, 1),
                "gpu_name": _gpu_name}
    except Exception as e:
        log.debug("nvidia-smi failed: %s", e)
        return {}


def sample() -> dict:
    vm = psutil.virtual_memory()
    return {
        "type": "pc", "ts": time.time(),
        "cpu": round(psutil.cpu_percent(interval=None)),
        "ram": round(vm.percent), "ram_used": round(vm.used / 2**30, 1), "ram_total": round(vm.total / 2**30, 1),
        **_gpu(),
    }


psutil.cpu_percent(interval=None)   # first call primes the counter

_lock = threading.Lock()
_dashboard = {}


def dashboard() -> dict:
    """One Windows sample for all open System pages; keep process counters warm between polls."""
    global _dashboard
    with _lock:
        if time.time() - _dashboard.get("ts", 0) < 1.5:
            return _dashboard
        # cpu_times_percent measures a real interval even when a different worker handles each request.
        processes_now = [process for process in psutil.process_iter() if process.pid]
        if not _dashboard:
            for process in processes_now:
                try:
                    process.cpu_percent()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        cpu = 100 - psutil.cpu_times_percent(interval=0.25).idle
        metrics = {**sample(), "cpu": round(cpu), "cores": psutil.cpu_count(logical=False),
                   "threads": psutil.cpu_count(), "boot_time": psutil.boot_time()}
        disks = []
        for partition in psutil.disk_partitions(all=False):
            try:
                used = psutil.disk_usage(partition.mountpoint)
            except OSError:
                continue
            disks.append({"path": partition.mountpoint, "format": partition.fstype, "used": used.used,
                          "free": used.free, "total": used.total, "percent": used.percent})
        processes = []
        for process in processes_now:
            try:
                # Other hub loops also enumerate processes with their own info fields.
                with process.oneshot():
                    name, rss = process.name(), process.memory_info().rss
                processes.append({"pid": process.pid, "name": name, "memory": rss,
                                  "cpu": round(process.cpu_percent() / (metrics["threads"] or 1), 1)})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        sensors = getattr(psutil, "sensors_temperatures", lambda: {})()
        cpu_readings = [entry.current for key, entries in sensors.items()
                        if key in {"coretemp", "k10temp", "zenpower", "cpu_thermal"} for entry in entries
                        if entry.current is not None]
        _dashboard = {**metrics, "cpu_temp": max(cpu_readings, default=None), "disks": disks,
                      "processes": sorted(processes, key=lambda p: (p["cpu"], p["memory"]), reverse=True)[:10]}
        return _dashboard


_phone = {"ts": 0.0, "disks": []}


def phone_disks(max_age: float = 60) -> list[dict]:
    """The phone's own storage and its microSD, read over USB (adb `stat -f`), for /admin -> PC -> System -> Drives
    and Jarvis's "how much free space" (2026-12-04, user: "put how much free space I have, you can get it by the USB").
    Cached a minute: the card refreshes every 2.5 s. [] when no phone is plugged in."""
    if time.time() - _phone["ts"] < max_age:
        return _phone["disks"]
    out = []
    try:
        from phone import device
        from drive import phonestore
        if phonestore.available():
            name = device.current().get("name") or "Phone"
            card = phonestore.card()
            for label, path in [("Phone storage", "/sdcard")] + ([("Phone SD card", card)] if card else []):
                try:
                    a, s, b = phonestore.sh(f"stat -f -c '%a %S %b' {phonestore.q(path)}", 8).split()
                except Exception:
                    continue
                free, total = int(a) * int(s), int(b) * int(s)
                if total:
                    out.append({"path": label, "format": name, "used": total - free, "free": free, "total": total,
                                "percent": round((total - free) * 100 / total, 1), "phone": True})
    except Exception:
        out = []
    _phone.update(ts=time.time(), disks=out)
    return out
