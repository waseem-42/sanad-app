"""Install (or update) the phone watchdog as a Magisk boot script and start it now.
Run:     python sanad/phone/install_watchdog.py
Remove:  python sanad/phone/install_watchdog.py --remove
"""
import os
import subprocess
import sys
from pathlib import Path

ADB = Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
SRC = Path(__file__).with_name("sanad-watch.sh")
DST = "/data/adb/service.d/sanad-watch.sh"


def adb(*args: str) -> str:
    r = subprocess.run([str(ADB), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
    return (r.stdout + r.stderr).strip()


def su(cmd: str) -> str:
    return adb("shell", "su -c '" + cmd.replace("'", "'\\''") + "'")


OLD = "/data/adb/service.d/deck-watch.sh"   # name before the rename
stop = f"[ -f /dev/.deck-watch.pid ] && kill $(cat /dev/.deck-watch.pid) 2>/dev/null; rm -f /dev/.deck-watch.pid {OLD}; [ -f /dev/.sanad-watch.pid ] && kill $(cat /dev/.sanad-watch.pid) 2>/dev/null; rm -f /dev/.sanad-watch.pid"
if "--remove" in sys.argv:
    print(su(f"{stop}; rm -f {DST}") or "removed")
    sys.exit()

tmp = "/data/local/tmp/sanad-watch.sh"
data = SRC.read_bytes().replace(b"\r\n", b"\n")      # sh chokes on CRLF
staged = SRC.with_suffix(".lf")
staged.write_bytes(data)
print(adb("push", str(staged), tmp))
staged.unlink()
print(su(f"{stop}; mkdir -p /data/adb/service.d && cp {tmp} {DST} && chmod 755 {DST} && rm {tmp}"))
print(su(f"nohup sh {DST} >/dev/null 2>&1 &") or "started")
print(su("cat /dev/.sanad-watch.pid; ls -l " + DST))
